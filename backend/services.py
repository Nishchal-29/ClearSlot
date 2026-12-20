"""Shared discovery, ingestion, and forecast execution for jobs and HTTP."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
import csv
from datetime import timedelta
from hashlib import sha256
import logging
from math import isfinite
from threading import Lock
from time import perf_counter

from ML.dataset import distances_km
from ML.openaq import name_key

from .config import Settings, log
from .model import ModelService
from .provider import Location, OpenAQ, ProviderError, normalize, select_sensors
from .schemas import Forecast, ForecastView, Station, StationView, hour, now_utc, utc
from .storage import Repository

LOGGER = logging.getLogger(__name__)


class Services:
    def __init__(self, config: Settings, repo: Repository, model: ModelService, provider: OpenAQ, *, clock=now_utc):
        self.config, self.repo, self.model, self.provider, self.clock = config, repo, model, provider, clock
        self.pool = ThreadPoolExecutor(max_workers=config.inference_workers, thread_name_prefix="inference")
        self.forecast_slots = asyncio.Semaphore(config.inference_workers * 2)
        self.locks = [Lock() for _ in range(64)]
        self.crosswalk = []
        if config.training_stations and config.training_stations.is_file():
            with config.training_stations.open(encoding="utf-8-sig", newline="") as file:
                self.crosswalk = [row for row in csv.DictReader(file)
                                  if row["station_id"] in model.bundle["stations"] and row["source"] == "cpcb_caaqm"]

    async def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)
        await self.provider.aclose()

    def reconcile(self, location: Location) -> tuple[str | None, str]:
        is_cpcb = str((location.provider or {}).get("name", "")).strip().casefold() == "cpcb"
        if not is_cpcb or not location.coordinates or not location.name:
            return None, "unmatched"
        key = name_key(location.name)
        matches = [
            row["station_id"] for row in self.crosswalk
            if key and key == name_key(row["station_name"]) and float(distances_km(
                location.coordinates.latitude, location.coordinates.longitude,
                float(row["latitude"]), float(row["longitude"]),
            )) <= 0.8
        ]
        if len(matches) == 1:
            return matches[0], "unique_cpcb_name_and_coordinates"
        return None, "ambiguous" if matches else "unmatched"

    async def register(self, location: Location, *, refresh_sensors=False) -> Station | None:
        if location.isMobile or location.coordinates is None:
            return None
        sensors = location.sensors
        recent = None
        if refresh_sensors or "pm25" not in select_sensors(sensors):
            sensors = await self.provider.sensors(location.id)
        if refresh_sensors and len(sensors) > 1:
            try:
                recent = await self.provider.latest(location.id)
            except ProviderError as error:
                log(LOGGER, "location_latest_unavailable", location_id=location.id, error=error.code)
        selected = select_sensors(sensors, recent)
        if "pm25" not in selected:
            return None
        match, confidence = self.reconcile(location)
        station = Station(
            station_id=f"openaq:{location.id}", provider_location_id=location.id,
            name=location.name or f"OpenAQ {location.id}", latitude=location.coordinates.latitude,
            longitude=location.coordinates.longitude, city=location.locality,
            country=(location.country or {}).get("code"), timezone=location.timezone or "Asia/Kolkata",
            sensors=selected, training_station_id=match, match_confidence=confidence,
        )
        await asyncio.to_thread(self.repo.put_station, station)
        return station

    def station_view(self, station: Station, *, distance=None) -> StationView:
        current = self.clock()
        readings = {kind: self.repo.latest(station.station_id, kind, sensor, as_of=current, end=current)
                    for kind, sensor in station.sensors.items()}
        last = {kind: record.observed_at for kind, record in readings.items() if record is not None}
        age = (current - last["pm25"]).total_seconds() / 3600 if "pm25" in last else None
        area, nearest = self.model.applicable(station.latitude, station.longitude)
        return StationView(**station.model_dump(), distance_km=distance, nearest_training_station_km=nearest,
                           geographical_applicability=area, observation_age_hours=age, latest_observations=last,
                           seen_during_training=station.training_station_id in self.model.bundle["stations"])

    async def discover(self, latitude, longitude, radius_km, limit) -> list[StationView]:
        if (not all(map(isfinite, (latitude, longitude, radius_km))) or not -90 <= latitude <= 90
                or not -180 <= longitude <= 180 or not 0 < radius_km <= 25
                or not 1 <= limit <= self.config.max_batch):
            raise ValueError("Invalid coordinates, limit, or radius (maximum 25 km)")
        try:
            async with asyncio.timeout(self.config.provider_deadline_seconds):
                locations = await self.provider.nearby(latitude, longitude, radius_km)
                ranked = sorted(
                    (float(distances_km(latitude, longitude, item.coordinates.latitude,
                                        item.coordinates.longitude)), item.id, item)
                    for item in {location.id: location for location in locations}.values()
                    if item.coordinates and not item.isMobile
                )
                found = []
                for distance, _, location in ranked:
                    if distance > radius_km or len(found) == limit:
                        break
                    station = await self.register(location)
                    if station:
                        found.append(await asyncio.to_thread(self.station_view, station, distance=round(distance, 3)))
                return found
        except TimeoutError:
            raise ProviderError("discovery_deadline_exceeded") from None

    async def register_location(self, location_id: int) -> Station:
        try:
            async with asyncio.timeout(self.config.provider_deadline_seconds):
                station = await self.register(await self.provider.location(location_id), refresh_sensors=True)
        except TimeoutError:
            raise ProviderError("onboarding_deadline_exceeded") from None
        if station is None:
            raise ValueError("The location has no supported stationary PM2.5 sensor")
        return station

    async def onboard(self, location_id: int) -> dict:
        station = await self.register_location(location_id)
        return await self.ingest_station(station.station_id)

    async def ingest_station(self, station_id: str, *, now=None, backfill=False) -> dict:
        started = perf_counter()
        counts = dict(inserted=0, duplicates=0, revisions=0)
        result = {"station_id": station_id, "status": "unknown_station", **counts}
        station = await asyncio.to_thread(self.repo.station, station_id)
        if station is None:
            return result
        if station.provider != "openaq":
            return result | {"status": "invalid_input", "error": "station_has_no_live_provider"}
        end = utc(now or self.clock())
        log(LOGGER, "station_ingestion_attempt", station_id=station_id, backfill=backfill,
            attempted_at=utc(self.clock()).isoformat())
        earliest = end - timedelta(hours=self.config.bootstrap_hours)
        errors, notes = {}, {}

        async def fetch(kind, sensor):
            last = None if backfill else await asyncio.to_thread(self.repo.latest, station_id, kind, sensor)
            start = max(earliest, last.observed_at - timedelta(hours=self.config.overlap_hours)) if last else earliest
            try:
                async with asyncio.timeout(self.config.provider_deadline_seconds):
                    fetch_hours = (self.provider.fresh_pm25_hours if kind == "pm25" and self.config.environment == "aws"
                                   else self.provider.hours)
                    fetched = await fetch_hours(sensor, min(start, end), end)
            except (ProviderError, TimeoutError) as error:
                return kind, {}, {}, getattr(error, "code", "ingestion_deadline_exceeded")
            ingested = utc(self.clock())
            info = {"received": len(fetched), "invalid": 0, "off_model_grid": 0}
            unique: dict = {}
            for raw, first_seen in fetched:
                try:
                    observation = normalize(raw, station, sensor, kind, first_seen, ingested)
                    if observation.observed_at > end or observation.observed_at < earliest:
                        continue
                except (KeyError, TypeError, ValueError, OverflowError):
                    info["invalid"] += 1
                    continue
                info["off_model_grid"] += int("off_model_grid" in observation.quality_flags)
                existing = unique.get(observation.observed_at)
                if existing is None or observation.first_seen_at > existing.first_seen_at:
                    unique[observation.observed_at] = observation
            # Store each pollutant as soon as its response completes. A slow auxiliary sensor
            # cannot postpone availability of the independently retrieved PM2.5 data.
            stored = await asyncio.to_thread(self.repo.add_observations, list(unique.values())) if unique else {}
            info["accepted"] = len(unique)
            log(LOGGER, "sensor_ingest", station_id=station_id, sensor_id=sensor, **info)
            return kind, info, stored, None

        outcomes = await asyncio.gather(*(fetch(kind, sensor) for kind, sensor in station.sensors.items()))
        ingested = utc(self.clock())
        for kind, info, stored, error in outcomes:
            if error:
                errors[kind] = error
            else:
                notes[kind] = info
                for name in counts:
                    counts[name] += stored.get(name, 0)
        if "pm25" not in errors:
            await asyncio.to_thread(self.repo.mark_fetch, station_id, ingested)
        latest = await asyncio.to_thread(self.repo.latest, station_id, "pm25", station.sensors["pm25"],
                                         as_of=ingested, end=end)
        result = {
            **result, **counts, "status": ("provider_unavailable" if "pm25" in errors
                                          else "partial" if errors else "ok"),
            "sensors": notes, "errors": errors, "latest_pm25_at": latest.observed_at.isoformat() if latest else None,
            "observation_age_hours": (end - latest.observed_at).total_seconds() / 3600 if latest else None,
            "elapsed_ms": round((perf_counter() - started) * 1000, 2),
        }
        log(LOGGER, "station_ingestion", **result)
        return result

    def history_context(self, station: Station, issue, mode):
        cutoff = issue if mode == "live" else None
        start = issue - timedelta(hours=max(self.model.lookback - 1, self.config.bootstrap_hours - 1))
        observations = self.repo.history(station.station_id, start, issue, as_of=cutoff)
        usable = [row for row in observations
                  if row.sensor_id == station.sensors.get(row.pollutant) and row.observed_at == hour(row.observed_at)
                  and "provider_flag" not in row.quality_flags]
        rows = {}
        model_id = station.training_station_id or station.station_id
        for row in usable:
            slot = rows.setdefault(row.observed_at, dict(station_id=model_id, timestamp=row.observed_at.isoformat(),
                                                         latitude=station.latitude, longitude=station.longitude,
                                                         pm25=None, pm10=None))
            slot[row.pollutant] = row.value
            if mode == "live":
                slot["available_at"] = max(slot.get("available_at", ""), row.available_at.isoformat())
        fingerprint = sha256("\n".join(row.model_dump_json() for row in usable).encode()).hexdigest()
        return list(rows.values()), usable, fingerprint

    def generate(self, station_id, issue, mode="live") -> tuple[Forecast, bool]:
        """Freeze live predictions by artifact, station and issue time."""
        issue = utc(issue)
        if issue != hour(issue) or (mode == "live" and issue > hour(self.clock())):
            raise ValueError("Use an elapsed Indian local clock hour for live inference")
        with self.locks[hash(station_id) % len(self.locks)]:
            cached = self.repo.forecast(station_id, self.model.version, self.model.digest, issue, mode)
            if cached is not None and mode == "live":
                return cached, True
            station = self.repo.station(station_id)
            base = dict(model_version=self.model.version, artifact_sha256=self.model.digest, station_id=station_id,
                        forecast_issue_at=issue, generated_at=self.clock(), mode=mode)
            if station is None:
                return Forecast(**base, status="unknown_station", warnings=["Station is absent from the registry"]), False
            area, nearest = self.model.applicable(station.latitude, station.longitude)
            quality = dict(geographical_applicability=area, nearest_training_station_km=nearest)
            base.update(station_name=station.name, latitude=station.latitude, longitude=station.longitude,
                        seen_during_training=station.training_station_id in self.model.bundle["stations"])
            if area == "outside_coverage":
                return Forecast(**base, data_quality=quality, status="unsupported_region",
                                warnings=["Station exceeds the frozen model applicability threshold"]), False
            history, records, fingerprint = self.history_context(station, issue, mode)
            if cached and cached.input_fingerprint == fingerprint:
                return cached, True
            base["input_fingerprint"] = fingerprint
            last = max((r.observed_at for r in records if r.pollutant == "pm25"), default=None)
            if last is None:
                old = self.repo.latest(station_id, "pm25", station.sensors["pm25"],
                                       as_of=issue if mode == "live" else None, end=issue)
                if old and old.observed_at == hour(old.observed_at) and old.observed_at < issue - timedelta(
                    hours=self.model.rules["max_age_hours"],
                ):
                    quality.update(last_pm25_at=old.observed_at,
                                   observation_age_hours=(issue - old.observed_at).total_seconds() / 3600,
                                   latest_ingestion_at=old.ingested_at)
                    return Forecast(**base, status="stale", data_quality=quality), False
                arrived = self.repo.latest(station_id, "pm25", station.sensors["pm25"], end=self.clock())
                awaiting = mode == "live" and arrived is not None and arrived.available_at > issue
                reason = "Measurements arrived after this issue cutoff" if awaiting else "No usable hourly PM2.5 history"
                return Forecast(**base, status="awaiting_issue_time" if awaiting else "insufficient_data",
                                data_quality=quality, warnings=[reason]), False
            started = perf_counter()
            try:
                output = self.model.predict(history, issue, live=mode == "live")
                data_quality = output["data_quality"] | {
                    "latest_ingestion_at": max(row.ingested_at for row in records),
                }
                warnings = list(output["warnings"])
                if mode == "historical_replay":
                    warnings.append("Replay uses observed times and the latest stored revisions")
                forecast = Forecast(**base, data_quality=data_quality, status=output["status"],
                                    forecasts=output["forecasts"], warnings=warnings)
            except (ValueError, TypeError, KeyError, RuntimeError) as error:
                log(LOGGER, "prediction_error", station_id=station_id, error=type(error).__name__)
                forecast = Forecast(**base, status="prediction_failed", data_quality=quality,
                                    warnings=["Frozen model returned an invalid or failed prediction"])
            if forecast.status == "ok":
                forecast = self.repo.put_forecast(forecast)
            log(LOGGER, "station_forecast", station_id=station_id, model_version=self.model.version,
                issue_at=issue, mode=mode, status=forecast.status, elapsed_ms=(perf_counter() - started) * 1000,
                observation_age_hours=forecast.data_quality.observation_age_hours)
            return forecast, False

    async def forecast_station(self, station_id, *, issue=None, mode="live", latest=True) -> ForecastView:
        current = utc(self.clock())
        target = utc(issue) if issue is not None else hour(current)
        loop = asyncio.get_running_loop()
        async with self.forecast_slots:
            forecast, cached = await loop.run_in_executor(
                self.pool, copy_context().run, self.generate, station_id, target, mode,
            )
        if latest and mode == "live" and forecast.status not in ("ok", "unknown_station", "unsupported_region"):
            previous = await asyncio.to_thread(self.repo.latest_forecast, station_id, self.model.version,
                                               self.model.digest, target, current - timedelta(hours=6))
            if previous:
                forecast = previous.model_copy(update={
                    "warnings": [*previous.warnings, f"Latest issue status: {forecast.status}"],
                })
                cached = True
        active = [point for point in forecast.forecasts if point.valid_at > current] if mode == "live" else forecast.forecasts
        log(LOGGER, "forecast_cache", station_id=station_id, hit=cached, mode=mode, issue_at=forecast.forecast_issue_at)
        return ForecastView(forecast=forecast, requested_at=current,
                            forecast_age_hours=(current - forecast.forecast_issue_at).total_seconds() / 3600,
                            cache_hit=cached, active_forecasts=active)
