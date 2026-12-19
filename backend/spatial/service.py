"""Request-scoped station selection and location forecasts."""

import asyncio
from collections import Counter
from datetime import timedelta
import logging
from time import perf_counter

from backend.config import log
from backend.provider import ProviderError, select_sensors
from backend.schemas import IST, hour, utc
from .acquisition import acquire_history
from .geo import bounding_boxes, haversine
from .interpolation import Signal, category, estimate, evidence_features
from .regional_fallback import RegionalUnavailable, TTLCache, align
from .schemas import Contribution, LocationForecast, LocationPoint, Rejection

DISCOVERY = TTLCache()
LOGGER = logging.getLogger(__name__)


async def balanced(tasks, budget):
    """Collect completed lookups and label slow ones without blocking other results."""
    jobs = {asyncio.create_task(coro): key for key, coro in tasks.items()}
    if not jobs:
        return {}
    try:
        done, _ = await asyncio.wait(jobs, timeout=budget)
        return {jobs[task]: task.result() for task in done}
    finally:
        for task in jobs:
            if not task.done():
                task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)


class SpatialService:
    def __init__(self, services, settings, regional, repository_errors=()):
        self.services, self.settings, self.regional = services, settings, regional
        self.recoverable = (ProviderError, ValueError, OSError, *repository_errors)

    async def discover(self, coordinates, registry):
        lat, lon = coordinates
        cfg = self.settings
        candidates = {station.station_id: station for station in registry
                      if haversine(lat, lon, station.latitude, station.longitude) <= cfg.search_radius_km}
        if not self.services.provider.configured:
            return candidates, None
        key = (lat, lon, cfg.search_radius_km)
        found = DISCOVERY.get(key)
        try:
            if found is None:
                found = await self.services.provider.spatial_locations(bounding_boxes(lat, lon, cfg.search_radius_km))
                DISCOVERY.put(key, found, cfg.discovery_ttl_seconds)
            ordered = sorted(
                (haversine(lat, lon, item.coordinates.latitude, item.coordinates.longitude), item.id, item)
                for item in found if item.coordinates and not item.isMobile
            )
            for distance, _, item in ordered:
                station_id = f"openaq:{item.id}"
                if distance > cfg.search_radius_km:
                    break
                if station_id in candidates or len(candidates) >= cfg.candidate_limit or not select_sensors(item.sensors).get("pm25"):
                    continue
                station = await self.services.register(item)
                if station is not None:
                    candidates[station_id] = station
        except self.recoverable:
            return candidates, "open_aq_discovery_unavailable"
        return candidates, None

    async def station_forecast(self, station, issue):
        try:
            return await self.services.forecast_station(station.station_id, issue=issue)
        except self.recoverable:
            return None

    async def regional_forecast(self, coordinates, issue, end):
        try:
            return await self.regional.fetch(*coordinates, issue, end)
        except RegionalUnavailable:
            return None

    async def refresh(self, station_id, now):
        try:
            return await acquire_history(self.services, station_id, self.settings, now)
        except self.recoverable:
            return "provider_unavailable"

    async def batch(self, requests, *, now=None):
        cfg = self.settings
        started = perf_counter()
        if len(requests)>cfg.batch_size:
            raise ValueError("Location request exceeds the configured batch limit")
        now = utc(self.services.clock() if now is None else now)
        issue = hour(now)
        local_end = issue + timedelta(hours=cfg.max_forecast_horizon_hours)
        regional_end = issue + timedelta(hours=cfg.regional_horizon_hours)
        targets = [r.targets(now,cfg.maximum_target_count,cfg.max_forecast_horizon_hours) for r in requests]
        coordinates = list(dict.fromkeys((r.latitude,r.longitude) for r in requests))
        wants_local = {(r.latitude,r.longitude) for r,times in zip(requests,targets)
                       if r.forecast_mode!="regional_only" and times[0]<=local_end}
        domain = {key:self.services.model.applicable(*key)[0] for key in wants_local}
        eligible = [key for key in coordinates if key in domain and domain[key] != "outside_coverage"]
        registry = []
        registry_failed = False
        if eligible:
            try:
                registry = await asyncio.wait_for(asyncio.to_thread(self.services.repo.stations), timeout=2)
            except (*self.recoverable, TimeoutError):
                registry_failed = True
        registry_local = {
            key: {s.station_id:s for s in registry if haversine(*key,s.latitude,s.longitude) <= cfg.search_radius_km}
            for key in eligible
        }
        discoveries = await balanced({key:self.discover(key, registry) for key in eligible}, cfg.discovery_seconds)
        candidates, candidate_counts, notices, rejections = {}, {}, {}, {}
        for key in coordinates:
            reason = ("open_aq_discovery_timed_out" if key in eligible
                      else "unsupported_model_region" if key in domain else None)
            current, notice = discoveries.get(key, (registry_local.get(key,{}), reason))
            candidate_counts[key] = len(current)
            notices[key] = [v for v in (notice,"station_registry_unavailable" if registry_failed else None) if v]
            candidates[key], rejections[key] = {}, []
            for distance, station_id, station in sorted(
                (haversine(*key,s.latitude,s.longitude), s.station_id, s) for s in current.values()
            ):
                reason = None
                if station.status != "active" or "pm25" not in station.sensors:
                    reason = "station_inactive_or_missing_pm25"
                elif self.services.model.applicable(station.latitude, station.longitude)[0] == "outside_coverage":
                    reason = "station_outside_model_coverage"
                elif len(candidates[key])>=cfg.candidate_limit + cfg.max_contributing_stations:
                    reason = "candidate_limit"
                if reason:
                    rejections[key].append(Rejection(station_id=station_id,reason=reason,distance_km=distance))
                else:
                    candidates[key][station.sensors["pm25"],station_id] = (station,distance)
        stations = {station.station_id:station for group in candidates.values() for station,distance in group.values()}
        slots = asyncio.Semaphore(5)
        async def get(station):
            async with slots:
                return await self.station_forecast(station, issue)
        primary = {station.station_id for group in candidates.values()
                   for station, _ in list(group.values())[:cfg.candidate_limit]}
        has_reserves = len(stations) > len(primary)
        forecast_started = perf_counter()
        forecasts = await balanced({key:get(stations[key]) for key in stations if key in primary},
                                   cfg.forecast_seconds * .65 if has_reserves else cfg.forecast_seconds)
        reserve = set()
        for group in candidates.values():
            pool = list(group.values())
            if len(pool) <= cfg.candidate_limit:
                continue
            sensors, positions = set(), set()
            for station, _ in pool[:cfg.candidate_limit]:
                view = forecasts.get(station.station_id)
                if view is None or self.rejection(view.forecast, now, issue) or view.forecast.forecast_issue_at != issue:
                    continue
                sensor = station.sensors["pm25"]
                position = round(station.latitude, 4), round(station.longitude, 4)
                if sensor not in sensors and position not in positions:
                    sensors.add(sensor)
                    positions.add(position)
            if len(sensors) < cfg.max_contributing_stations:
                reserve.update(station.station_id for station, _ in pool[cfg.candidate_limit:]
                               if station.station_id not in primary)
        remaining = cfg.forecast_seconds - (perf_counter() - forecast_started)
        if reserve and remaining > 0:
            forecasts.update(await balanced({key:get(stations[key]) for key in stations if key in reserve}, remaining))
        refresh_candidates = {}
        prepared = {}
        for key in coordinates:
            rows = []
            seen_sensors = set()
            seen_locations = set()
            checked = []
            for (sensor, station_id),(station,distance) in candidates[key].items():
                if station_id not in primary and station_id not in reserve:
                    rejections[key].append(Rejection(station_id=station_id, reason="candidate_limit", distance_km=distance))
                    continue
                view = forecasts.get(station_id)
                forecast = view.forecast if view else None
                reason = self.rejection(forecast, now, issue)
                checked.append((reason, sensor, station, distance, forecast, view))
            # Prefer the freshest usable identity for overlapping sensors or coordinates.
            checked.sort(key=lambda row: (
                row[0] is not None,
                -(row[4].forecast_issue_at.timestamp()) if row[0] is None else 0,
                -(row[4].data_quality.last_pm25_at.timestamp()) if row[0] is None else 0,
                row[3], row[2].station_id,
            ))
            for reason, sensor, station, distance, forecast, view in checked:
                station_id = station.station_id
                position = round(station.latitude,4),round(station.longitude,4)
                if not reason and (sensor in seen_sensors or position in seen_locations):
                    reason = "duplicate_sensor_or_location"
                if reason:
                    rejections[key].append(Rejection(station_id=station_id,reason=reason,distance_km=distance))
                    if (reason in {"stale", "stale_observations", "insufficient_data"}
                        and self.services.provider.configured and hasattr(self.services, "ingest_station")):
                        refresh_candidates[station_id] = min(distance,refresh_candidates.get(station_id,distance))
                    continue
                seen_sensors.add(sensor)
                seen_locations.add(position)
                rows.append((station,distance,forecast,getattr(view,"cache_hit",False)))
            prepared[key] = rows
        refresh_ids = sorted(refresh_candidates,key=lambda key:(refresh_candidates[key],key))[:cfg.bootstrap_limit]
        acquisition = await balanced({key:self.refresh(key,now) for key in refresh_ids},cfg.bootstrap_seconds)
        for key in refresh_ids:
            acquisition.setdefault(key,"refresh_timed_out")
        refreshed = [sid for sid, status in acquisition.items() if status == "history_stored"]
        if refreshed:
            recomputed = await balanced({sid: get(stations[sid]) for sid in refreshed}, cfg.forecast_seconds)
            for key in coordinates:
                used_sensors = {station.sensors["pm25"] for station, _, _, _ in prepared[key]}
                used_positions = {(round(station.latitude, 4), round(station.longitude, 4))
                                  for station, _, _, _ in prepared[key]}
                for (sensor, station_id), (station, distance) in candidates[key].items():
                    if station_id not in recomputed:
                        continue
                    view = recomputed[station_id]
                    forecast = view.forecast if view else None
                    if self.rejection(forecast, now, issue) is not None:
                        continue
                    position = round(station.latitude, 4), round(station.longitude, 4)
                    if sensor in used_sensors or position in used_positions:
                        continue
                    used_sensors.add(sensor)
                    used_positions.add(position)
                    rejections[key] = [r for r in rejections[key] if r.station_id != station_id]
                    prepared[key].append((station, distance, forecast, getattr(view, "cache_hit", False)))
        points_by_request = []
        missing = {}
        for r,times in zip(requests,targets):
            key = r.latitude,r.longitude
            entries = prepared[key] if r.forecast_mode!="regional_only" else []
            during = {row.station_id:acquisition[row.station_id] for row in rejections[key] if row.station_id in acquisition}
            default_reason = ("unsupported_model_region" if domain.get(key)=="outside_coverage"
                else "no_nearby_stations" if not candidates[key] and not rejections[key]
                else "forecast_pending" if any(value in {"queued","history_stored"} for value in during.values())
                     or any(row.reason=="awaiting_issue_time" for row in rejections[key])
                else "insufficient_observation_history")
            points = self.local_points(times,issue,now,entries,default_reason)
            points_by_request.append((points,during))
            if r.forecast_mode!="local_ml_only":
                needed = [p.valid_at for p in points if p.pm25 is None and p.valid_at<=regional_end]
                if needed:
                    missing[key] = max(needed[-1],missing.get(key,needed[-1]))
        regional = await balanced({key:self.regional_forecast(key,issue,end) for key,end in missing.items()},
                                  cfg.regional_seconds)
        result = []
        for r,(points,during) in zip(requests,points_by_request):
            key = r.latitude,r.longitude
            regional_only = r.forecast_mode=="regional_only"
            result.append(self.finish(r,issue,now,points,regional.get(key),
                [] if regional_only else rejections[key], [] if regional_only else notices[key],
                0 if regional_only else candidate_counts[key],
                0 if regional_only else len(prepared[key]), during if not regional_only else {},
                (perf_counter()-started)*1000,regional_end))
        log(LOGGER, "spatial_forecast_coverage", locations=len(result),
            sources=dict(Counter(point.source for row in result for point in row.forecasts)),
            fallback_reasons=dict(Counter(point.fallback_reason for row in result for point in row.forecasts
                                          if point.fallback_reason)),
            station_rejections=dict(Counter(item.reason for rows in rejections.values() for item in rows)))
        return result

    def rejection(self, forecast, now, issue):
        if forecast is None:
            return "forecast_unavailable_or_timed_out"
        if forecast.status != "ok":
            return forecast.status
        cfg = self.settings
        origin = utc(forecast.forecast_issue_at)
        observed = forecast.data_quality.last_pm25_at
        area = forecast.data_quality.geographical_applicability
        if (forecast.mode != "live" or forecast.source != "local_ml"
            or origin>issue or origin!=hour(origin)
            or utc(forecast.generated_at)>now+timedelta(seconds=cfg.discovery_seconds+cfg.forecast_seconds+2)):
            return "invalid_forecast_provenance"
        if (issue-origin).total_seconds()/3600>cfg.max_forecast_age_hours:
            return "expired_forecast_origin"
        if area not in ("in_domain","near_coverage"):
            return "station_outside_model_coverage"
        if observed is None or utc(observed)>origin:
            return "missing_or_invalid_observation_time"
        if (now-utc(observed)).total_seconds()/3600>cfg.max_observation_age_hours:
            return "stale_observations"
        return None

    def local_points(self, targets, issue, now, entries, default_reason):
        cfg = self.settings
        result = []
        by_id = {station.station_id:(station,forecast,cached) for station,_,forecast,cached in entries}
        by_origin = {}
        for target in targets:
            lead = int((target-issue).total_seconds()/3600)
            by_origin.clear()
            for station,distance,forecast,_ in entries:
                match = next((p for p in forecast.forecasts if p.valid_at==target and target>now),None)
                if match:
                    quality = forecast.data_quality
                    by_origin.setdefault(forecast.forecast_issue_at,[]).append(
                        Signal(station.station_id,distance,(issue-quality.last_pm25_at).total_seconds()/3600,
                               (issue-forecast.forecast_issue_at).total_seconds()/3600,
                               match.q10,match.q50,match.q90,quality.geographical_applicability))
            options = [signals for _,signals in sorted(by_origin.items(),reverse=True)]
            if len(options)>1:
                options.append([signal for group in options for signal in group])
            reason = ("unsupported_forecast_horizon" if lead>cfg.max_forecast_horizon_hours else
                      "insufficient_spatial_evidence" if options else
                      "no_compatible_forecast" if entries else default_reason)
            point = LocationPoint(horizon_hours=lead,valid_at=target,valid_at_ist=target.astimezone(IST),
                                  source="insufficient_evidence",reason=reason)
            for signals in options:
                combined = estimate(signals,cfg)
                if combined is None or combined[4]<cfg.low_threshold:
                    continue
                mean,lower,upper,disagreement,score,weighted = combined
                contributions = []
                for signal,raw,weight in weighted:
                    station,forecast,cached = by_id[signal.key]
                    contributions.append(Contribution(
                        station_id=signal.key,station_name=station.name,distance_km=signal.distance,
                        observation_age_hours=signal.age,observed_at=forecast.data_quality.last_pm25_at,
                        forecast_issue_at=forecast.forecast_issue_at,geographical_applicability=signal.applicability,
                        seen_during_training=forecast.seen_during_training,raw_weight=raw,normalized_weight=weight,
                        horizon_hours=int((target-forecast.forecast_issue_at).total_seconds()/3600),cache_hit=cached))
                padding = cfg.interval_padding.get(lead,0)
                point = LocationPoint(horizon_hours=lead,valid_at=target,valid_at_ist=target.astimezone(IST),
                                      source="local_ml_estimate",
                                      pm25=mean,lower_bound=max(0,lower-padding),upper_bound=upper+padding,evidence_score=score,
                                      reliability=category(score,cfg),disagreement=disagreement,
                                      contributing_stations=contributions,contributing_station_count=len(contributions),
                                      evidence_features=evidence_features(contributions,disagreement,lead),
                                      uncertainty_calibration=cfg.calibration_version if padding or lead in cfg.interval_padding else "heuristic-v1",
                                      forecast_issue_at=max(c.forecast_issue_at for c in contributions),
                                      model_version=by_id[contributions[0].station_id][1].model_version)
                break
            result.append(point)
        return result

    def finish(self, request, issue, now, points, regional, rejected, warnings, candidate_count,
               eligible_count, acquisition, elapsed, regional_end):
        warnings = list(warnings)
        local = [p for p in points if p.source=="local_ml_estimate"]
        missing = len(local)!=len(points)
        source = "local_ml_estimate" if local else "insufficient_evidence"
        representative = min(local,key=lambda p:p.evidence_score) if local else None
        regional_used = False
        if local:
            warnings.append("Spatial estimates use nearby station forecasts. Bounds are heuristic ranges.")
        if missing and request.forecast_mode!="local_ml_only":
            warnings.append("Local station evidence was insufficient for at least one requested hour.")
            if regional:
                grid,metadata = regional
                for p in points:
                    if p.pm25 is None and p.valid_at<=regional_end and (value:=align(grid,p.valid_at)) is not None:
                        p.fallback_reason = "requested_regional" if request.forecast_mode=="regional_only" else p.reason
                        p.reason = None
                        p.pm25,p.source = value,"regional_api_fallback"
                        regional_used = True
            if regional_used:
                warnings.append("CAMS Global represents regional conditions. Nearby venues can share one grid cell.")
                source = "mixed" if local else "regional_api_fallback"
            elif not regional:
                warnings.append("Regional provider unavailable or timed out.")
            else:
                warnings.append("Regional provider supplied no usable target timestamps.")
            for point in points:
                if point.pm25 is None and point.valid_at<=regional_end:
                    point.fallback_reason = point.reason if request.forecast_mode!="regional_only" else "requested_regional"
                    point.reason = "regional_data_missing" if regional else "provider_unavailable"
        count = sum(p.pm25 is not None for p in points)
        reasons = {p.reason for p in points}
        status = ("success" if count==len(points) else "partial" if count else
                  "unsupported_horizon" if reasons=={"unsupported_forecast_horizon"} else
                  "pending" if "forecast_pending" in reasons else "insufficient_evidence")
        request_fields = request.model_dump()
        if not any((request.horizon_hours,request.target_time,request.start_time)):
            request_fields["horizon_hours"] = len(points)
        return LocationForecast(**request_fields,source=source,
            status=status,requested_at=now,processing_ms=elapsed,
            forecast_issue_at=issue,generated_at=max(now,utc(self.services.clock())),
            evidence_score=representative.evidence_score if representative else 0,
            reliability=representative.reliability if representative else "insufficient_evidence",
            forecasts=points,contributing_stations=representative.contributing_stations if representative else [],
            rejected_stations=rejected,regional=metadata if regional_used else None,warnings=warnings,
            candidate_station_count=candidate_count,eligible_station_count=eligible_count,
            observation_acquisition=acquisition,model_version=representative.model_version if representative else None,
            spatial_method=self.settings.spatial_method if representative else None)
