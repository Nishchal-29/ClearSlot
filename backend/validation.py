"""Execute real observation replay, optional authenticated checks, and benchmark exports."""

from collections import Counter
from datetime import timedelta
import asyncio
from datetime import date, datetime, timezone
import json
from pathlib import Path
from time import perf_counter

import httpx
import pandas as pd

from ML.config import save_json
from ML.data import write_bytes
from ML.openaq import clean_archive_rows

from .app import build_services, create_app
from .jobs import forecast_many, run_forecast_job, run_ingestion_job
from .model import ModelService
from .provider import Location, ProviderError, select_sensors, unit_factor
from .schemas import Observation, Station, hour, now_utc, utc

ARCHIVE_IDS = (235, 5551, 17, 8319, 6952, 412)
REPORTS = Path("reports")
ARCHIVE_CACHE = Path("data/raw/openaq")
ARCHIVE_START = date(2026, 12, 7)
ARCHIVE_END = date(2026, 12, 11)
CATALOGUE = Path("data/metadata/openaq_location_catalogue.json")
PROCESSED = Path("data/processed/north-india-2025-2026.parquet")
HISTORICAL_ISSUE = utc("2026-11-07T18:00:00+05:30")


def elapsed(start):
    return round((perf_counter() - start) * 1000, 2)


async def download_replay_archive(ids=ARCHIVE_IDS):
    """Cache public daily files for the documented validation cohort."""
    slots = asyncio.Semaphore(4)
    async with httpx.AsyncClient(timeout=15) as client:
        async def fetch(location, day):
            name = f"location-{location}-{day:%Y%m%d}.csv.gz"
            path = ARCHIVE_CACHE / name
            if path.exists():
                return {"file": name, "status": "cached"}
            uri = (f"https://openaq-data-archive.s3.amazonaws.com/records/csv.gz/locationid={location}"
                   f"/year={day:%Y}/month={day:%m}/{name}")
            async with slots:
                start = perf_counter()
                try:
                    result = await client.get(uri)
                except httpx.TransportError as error:
                    return {"file": name, "status": type(error).__name__, "elapsed_ms": elapsed(start)}
            if result.is_success:
                write_bytes(path, result.content)
            return {"file": name, "status": result.status_code, "elapsed_ms": elapsed(start)}

        dates = pd.date_range(ARCHIVE_START, ARCHIVE_END, freq="D").date
        return await asyncio.gather(*(fetch(location, day) for location in ids for day in dates))


def archive_hourly(raw: pd.DataFrame, location_id: int, pollutant: str):
    """Replay only complete 15-minute groups or a consistently hourly archive stream."""
    raw = raw.loc[raw.location_id.eq(location_id) & raw.parameter.eq(pollutant)].copy()
    if raw.empty:
        return pd.Series(dtype=float), None
    raw["timestamp"] = pd.to_datetime(raw.datetime, utc=True, format="mixed")
    candidates = []
    for sensor_id, rows in raw.groupby("sensors_id"):
        rows = rows.sort_values("timestamp").drop_duplicates("timestamp")
        seconds = rows.timestamp.diff().dt.total_seconds().dropna()
        if seconds.empty:
            continue
        cadence = seconds.mode().iloc[0]
        if cadence == 3600:
            values = clean_archive_rows(rows, location_id)[pollutant].dropna()
        elif cadence == 900:
            converted = pd.to_numeric(rows.value, errors="coerce") * rows.units.map(unit_factor)
            values = pd.Series(converted.to_numpy(), index=pd.DatetimeIndex(rows.timestamp))
            values = values[values.between(0, float("inf"), inclusive="left")]
            values = values.loc[(values.index.minute % 15 == 0) & (values.index.second == 0)]
            # Indian local hours occur at :30 UTC. Bin end timestamps on that grid.
            groups = values.resample("h", label="right", closed="right", offset="30min")
            values = groups.mean().where(groups.count().eq(4)).dropna()
        else:
            continue
        candidates.append((len(values), int(sensor_id), values))
    if not candidates:
        return pd.Series(dtype=float), None
    _, sensor, series = max(candidates, key=lambda row: (row[0], row[1]))
    return series, sensor


async def seed_archive(services, ids=ARCHIVE_IDS):
    if not CATALOGUE.is_file():
        return [], None, []
    lookup = {row["id"]: row for row in json.loads(CATALOGUE.read_text(encoding="utf-8"))["results"]}
    keys, candidates, audit = [], [], []
    for location_id in ids:
        files = sorted(ARCHIVE_CACHE.glob(f"location-{location_id}-202612*.csv.gz"))
        entry = lookup.get(location_id)
        if not entry:
            continue
        location = Location.model_validate(entry)
        if not files:
            if location.coordinates and services.model.applicable(
                location.coordinates.latitude, location.coordinates.longitude,
            )[0] == "outside_coverage":
                services.repo.put_station(Station(
                    station_id=f"openaq:{location_id}", provider="openaq_archive", provider_location_id=location_id,
                    name=location.name or f"OpenAQ {location_id}", latitude=location.coordinates.latitude,
                    longitude=location.coordinates.longitude, sensors=select_sensors(location.sensors),
                ))
                keys.append(f"openaq:{location_id}")
                audit.append({"station_id": f"openaq:{location_id}", "files": [], "observations": 0,
                              "status": "outside_region_metadata_only"})
            continue
        raw = pd.concat([pd.read_csv(path) for path in files], ignore_index=True)
        try:
            readings = {kind: archive_hourly(raw, location_id, kind) for kind in ("pm25", "pm10")}
        except (TypeError, ValueError, KeyError):
            continue
        series, sensor = readings["pm25"]
        if series.empty or not location.coordinates:
            continue
        match, confidence = services.reconcile(location)
        station = Station(
            station_id=f"openaq:{location_id}", provider="openaq_archive", provider_location_id=location_id,
            name=location.name or f"OpenAQ {location_id}", latitude=location.coordinates.latitude,
            longitude=location.coordinates.longitude, city=location.locality,
            country=(location.country or {}).get("code"), training_station_id=match, match_confidence=confidence,
            sensors={kind: int(sensor_id) for kind, (_, sensor_id) in readings.items() if sensor_id is not None},
        )
        services.repo.put_station(station)
        # The latest input file time is a conservative archive assembly availability timestamp.
        first = min(services.clock(), max(datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
                                         for path in files))
        now = services.clock()
        rows = [
            Observation(station_id=station.station_id, sensor_id=int(sensor_id), pollutant=kind, value=value,
                        period_start_at=end.to_pydatetime() - timedelta(hours=1), observed_at=end.to_pydatetime(),
                        first_seen_at=max(first, end.to_pydatetime()), ingested_at=now, source="OpenAQ public archive")
            for kind, (values, sensor_id) in readings.items() if sensor_id is not None
            for end, value in values.items() if end.to_pydatetime() <= now
        ]
        counts = services.repo.add_observations(rows)
        keys.append(station.station_id)
        if station.training_station_id:
            candidates.append(series.index[-1].to_pydatetime())
        audit.append({"station_id": station.station_id, "files": [path.name for path in files],
                      "observations": len(rows), "latest_pm25_at": series.index[-1].isoformat(), **counts})
    return keys, min(candidates) if candidates else None, audit


def seed_processed(services, *, issue=HISTORICAL_ISSUE):
    low = issue - timedelta(hours=71)
    table = pd.read_parquet(PROCESSED, filters=[("timestamp", ">=", low), ("timestamp", "<=", issue)])
    current = services.clock()
    stations, observations = [], []
    for station_id, rows in table.groupby("station_id"):
        meta = rows.iloc[0]
        station = Station(station_id=f"historical:{station_id}", provider="historical",
                          name=station_id, latitude=meta.latitude, longitude=meta.longitude,
                          sensors={"pm25": 1, "pm10": 2}, training_station_id=station_id,
                          match_confidence="training_dataset_identity")
        stations.append(station.station_id)
        services.repo.put_station(station)
        for kind in station.sensors:
            for raw in rows.loc[rows[kind].notna()].itertuples(index=False):
                end = raw.timestamp.to_pydatetime()
                observations.append(Observation(
                    station_id=station.station_id, sensor_id=station.sensors[kind], pollutant=kind,
                    value=getattr(raw, kind), period_start_at=end - timedelta(hours=1), observed_at=end,
                    first_seen_at=current, ingested_at=current,
                    source=getattr(raw, f"{kind}_source", "Historical training data"),
                ))
    services.repo.add_observations(observations)
    return stations


def seed_scenarios(services, keys, issue):
    """Mask archived measurements while keeping their timestamp and provenance."""
    good = next((services.repo.station(key) for key in keys
                 if services.generate(key, issue, "historical_replay")[0].status == "ok"), None)
    if good is None:
        return []
    history = services.repo.history(good.station_id, issue - timedelta(hours=71), issue)
    cases = []
    for label, delay, window in (("delay_3h", 3, 72), ("stale_9h", 9, 72), ("short_history", 0, 8)):
        station = good.model_copy(update={"station_id": f"scenario:{label}", "name": f"Simulated {label}"})
        services.repo.put_station(station)
        rows = [row.model_copy(update={"station_id": station.station_id})
                for row in history if issue - timedelta(hours=window - 1) <= row.observed_at
                <= issue - timedelta(hours=delay)]
        services.repo.add_observations(rows)
        cases.append(station.station_id)
    return cases


async def live_validation(settings, locations):
    services = build_services(settings)
    try:
        if not services.provider.configured:
            return {"mode": "live", "status": "openaq_key_missing", "provider": services.provider.metrics(),
                    "successful_live_forecasts": 0}
        selection = locations or ARCHIVE_IDS
        discovery = {}
        try:
            nearby = await services.discover(28.64, 77.25, 20, 5)
            discovery = {"nearby_station_ids": [x.station_id for x in nearby]}
        except ProviderError as error:
            discovery = {"error": error.code}
        failures, ingested = [], []
        for identifier in selection:
            try:
                ingested.append(await services.onboard(identifier))
            except (ProviderError, ValueError) as error:
                failures.append({"location_id": identifier, "error": str(error)})
        ids = [r["station_id"] for r in ingested]
        forecasts = await run_forecast_job(services, ids)
        return {"mode": "live", "status": "executed", "discovery": discovery, "ingestion": ingested,
                "failures": failures, "forecasts": forecasts, "provider": services.provider.metrics(),
                "successful_live_forecasts": forecasts["successes"]}
    finally:
        await services.close()


async def validate(settings, *, live=False, locations=None, download_archive=False):
    if live:
        result = await live_validation(settings, locations)
        save_json(REPORTS / "online_live_validation.json", result)
        return result
    started = perf_counter()
    downloads = await download_replay_archive(locations or ARCHIVE_IDS) if download_archive else []
    settings = settings.model_copy(update={"sqlite_path": settings.sqlite_path.with_name("validation.db"),
                                            "environment": "local"})
    model = ModelService(settings)
    api = create_app(settings, service_factory=lambda config: build_services(config, model=model))
    assets = settings.assets_path / "online_inference"
    async with api.router.lifespan_context(api):
        services = api.state.services
        if services is None:
            raise RuntimeError("Validation service initialization failed")
        hit = perf_counter()
        keys, issue, ingestion = await seed_archive(services, locations or ARCHIVE_IDS)
        historical = seed_processed(services)
        seed_ms = elapsed(hit)
        dataset = "Recent OpenAQ public archive" if issue and keys else "Frozen Phase 1 historical dataset"
        if not issue or not keys:
            keys, issue = historical[:5], HISTORICAL_ISSUE
        scenarios = seed_scenarios(services, keys, issue)
        benchmark = []
        for size in (1, 5, 10, 50):
            selected = historical[:size]
            if not selected:
                continue
            # Vary the issue time by size so each benchmark begins with cache misses in a fresh DB.
            origin = HISTORICAL_ISSUE - timedelta(hours=len(benchmark))
            warm_started = perf_counter()
            first = await forecast_many(services, selected, issue=origin, mode="historical_replay", latest=False)
            first_ms = elapsed(warm_started)
            warm_started = perf_counter()
            second = await forecast_many(services, selected, issue=origin, mode="historical_replay", latest=False)
            benchmark.append({"stations": len(selected), "first_ms": first_ms, "repeated_ms": elapsed(warm_started),
                              "first_cache_hits": sum(row.cache_hit for row in first),
                              "repeated_cache_hits": sum(row.cache_hit for row in second),
                              "successful_forecasts": sum(row.forecast.status == "ok" for row in first)})
        selected = keys + scenarios
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url="http://validation") as client:
            hit = perf_counter()
            reply = await client.post("/api/v1/forecasts/replay",
                                      json={"station_ids": selected, "issue_at": issue.isoformat()})
            reply.raise_for_status()
            api_ms = elapsed(hit)
            records = reply.json()
            hit = perf_counter()
            history = await client.get(f"/api/v1/stations/{keys[0]}/observations", params={
                "end_at": issue.isoformat(), "lookback_hours": 72,
            })
            history.raise_for_status()
            history_ms = elapsed(hit)
            ready = (await client.get("/ready")).json()
        for record in records:
            result = record["forecast"]
            if result["status"] == "ok":
                assert len(result["forecasts"]) == 6
                assert all(0 <= f["q10"] <= f["q50"] <= f["q90"] for f in result["forecasts"])
        metadata = [services.station_view(services.repo.station(key)).model_dump(mode="json") for key in selected]
        observations = [item.model_dump(mode="json") for key in selected for item in
                        services.repo.history(key, issue - timedelta(hours=71), issue)]
        statuses = dict(Counter(row["forecast"]["status"] for row in records))
        try:
            from psutil import Process
            memory = Process().memory_info().rss / 1024**2
        except ImportError:
            memory = None
        metrics = {
            "mode": "historical_replay", "dataset": dataset, "issue_at": issue.isoformat(),
            "model_version": model.version, "artifact_sha256": model.digest, "artifact_bytes": settings.model_path.stat().st_size,
            "feature_schema_sha256": model.feature_schema_sha256, "artifact_schema_version": model.bundle["version"],
            "feature_count": len(model.bundle["features"]), "model_dependency_versions": model.versions,
            "artifact_load_ms": round(model.initialization_ms, 2), "history_and_registry_seed_ms": seed_ms,
            "api_replay_ms": api_ms, "api_observation_history_ms": history_ms,
            "resident_memory_mib": memory, "benchmark": benchmark, "input_rows": len(observations),
            "replay_status_counts": statuses, "ingestion": ingestion, "ready": ready,
            "public_archive_downloads": downloads,
            "provider_requests": services.provider.metrics(),
            "live_status": "credential_configured" if services.provider.configured else "openaq_key_missing",
            "total_validation_ms": elapsed(started), "real_station_count": len(keys),
        }
        save_json(REPORTS / "online_inference_metrics.json", metrics)
        save_json(assets / "forecasts.json", records)
        save_json(assets / "observations.json", observations)
        save_json(assets / "data_quality.json", {"stations": metadata, "counts": statuses})
        save_json(assets / "stations.geojson", {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [row["longitude"], row["latitude"]]},
             "properties": {k: v for k, v in row.items() if k not in ("longitude", "latitude")}}
            for row in metadata
        ]})
        write_report(metrics, records)
        return {"mode": metrics["mode"], "dataset": dataset, "statuses": statuses, "live": metrics["live_status"],
                "report": (REPORTS / "online_inference_report.md").as_posix()}


def write_report(metrics, forecasts):
    lines = [
        "# Online inference validation",
        "",
        f"Model `{metrics['model_version']}`, artifact schema {metrics['artifact_schema_version']}. "
        f"SHA-256 `{metrics['artifact_sha256']}`.",
        "",
        f"Actual replay used {metrics['dataset']} at {metrics['issue_at']}. "
        f"The API returned {metrics['replay_status_counts']} across real stations and labelled simulated scenarios. "
        f"The validation exported {metrics['input_rows']:,} input rows.",
        "",
        "## Implementation",
        "",
        "- The flattened `clear_air` package supplies unchanged feature engineering and quantile inference. "
        "A model service verifies the frozen checksum, version, feature order and dependency compatibility.",
        "- `backend/provider.py` implements OpenAQ discovery, sensor selection, retry and rate controls, and hourly normalization. "
        "The registry uses provider-qualified IDs with conservative name and coordinate matching to training metadata.",
        "- `backend/storage.py` stores independent pollutant availability and immutable revisions in SQLite WAL mode. "
        "`backend/services.py` applies the cutoff before joining inputs and caches forecasts by artifact, issue and mode.",
        "- `backend/app.py` exposes health, registry, history, forecast, replay and analytics routes. "
        "`backend/jobs.py` exposes the scheduled service operations for the CLI and cloud handlers.",
        "",
        "## Replay outcomes",
        "",
        "| Station | Identified in training | Applicability | Status | Leads |",
        "| --- | --- | --- | --- | ---: |",
    ]
    for reply in forecasts:
        row = reply["forecast"]
        lines.append(f"| {row['station_id']} | {row['seen_during_training']} | "
                     f"{row['data_quality']['geographical_applicability']} | {row['status']} | {len(row['forecasts'])} |")
    lines.extend([
        "", "## Local timings", "",
        f"Cold artifact load took {metrics['artifact_load_ms']:.2f} ms. SQLite and ASGI observation history took "
        f"{metrics['api_observation_history_ms']:.2f} ms. The replay API batch took {metrics['api_replay_ms']:.2f} ms.",
        f"Full validation elapsed {metrics['total_validation_ms']:.2f} ms. "
        f"Process RSS at measurement was {metrics['resident_memory_mib']} MiB.",
        "",
        "| Stations | First call (ms) | Repeat (ms) | First hits | Repeat hits | Valid forecasts |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for row in metrics["benchmark"]:
        lines.append(f"| {row['stations']} | {row['first_ms']:.2f} | {row['repeated_ms']:.2f} | "
                     f"{row['first_cache_hits']} | {row['repeated_cache_hits']} | {row['successful_forecasts']} |")
    lines.extend([
        "",
        "The benchmark uses stored historical input. Replay revalidates its input fingerprint even on a hit. "
        "Warm live cache lookups can skip fetching and comparing input rows.",
        "",
        "## Availability and remaining verification",
        "",
        f"Authenticated OpenAQ validation status for this run was `{metrics['live_status']}`. "
        "Run `python -m backend validate --live` with an OpenAQ key and repeat after the next Indian local "
        "hour boundary for newly ingested observations. The replay uses observation time and latest stored "
        "values. Public archive inputs use complete quarter-hour groups or exactly aligned hourly records. "
        "Archived station acceptance verifies serving behavior. Geographic accuracy requires a separate evaluation.",
        "",
        "See the project README for setup, API contracts and tests. The Phase 3 integration notes describe "
        "the repository and handler contracts for subsequent cloud deployment.",
    ])
    if checks := metrics.get("verification"):
        lines.extend([
            "", "## Verification", "",
            f"- {checks['automated_tests']} automated tests passed, including the nine pre-existing ML tests. "
            "The archived regression returned the exact saved V2 quantiles.",
            "- The clean backend environment loaded the frozen bundle and served seen and unseen replay forecasts "
            "over Uvicorn loopback without notebook packages.",
            f"- The online notebook saved {checks['notebook_outputs']} outputs across "
            f"{checks['notebook_code_cells']} executed code cells. The previous nine notebooks remain available.",
            f"- An unauthenticated request to the live OpenAQ v3 endpoint returned HTTP {checks['unauthenticated_http_status']}.",
        ])
    (REPORTS / "online_inference_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
