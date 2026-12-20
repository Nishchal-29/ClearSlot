import asyncio
from datetime import timedelta
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
import pandas as pd
from fastapi.testclient import TestClient
from pydantic import SecretStr

from backend.app import build_services, create_app
from backend.config import load_settings
from backend.jobs import run_forecast_job, run_ingestion_job
from backend.model import ModelService
from backend.provider import Location, OpenAQ, ProviderError, normalize, unit_factor
from backend.schemas import Forecast, Observation, Station, hour, utc
from backend.storage import SQLite


ISSUE = utc("2026-11-24T10:30:00Z")
STATION = "openaq:235"


async def no_wait():
    return None


def interval(end, value, pollutant="pm25"):
    return {"value": value, "parameter": {"name": pollutant, "units": "µg/m³"},
            "period": {"datetimeFrom": {"utc": (end - timedelta(hours=1)).isoformat()},
                       "datetimeTo": {"utc": end.isoformat()}}}


class Clock:
    def __init__(self, time):
        self.time = time

    def __call__(self):
        return self.time


def mock_response(request):
    location = {
        "id": 235, "name": "Anand Vihar, New Delhi - DPCC", "locality": "Delhi",
        "coordinates": {"latitude": 28.647622, "longitude": 77.315809},
        "provider": {"name": "CPCB"}, "country": {"code": "IN"}, "timezone": "Asia/Kolkata",
        "sensors": [{"id": 55, "parameter": {"name": "pm25", "units": "ug/m3"}},
                    {"id": 56, "parameter": {"name": "pm10", "units": "ug/m3"}}],
    }
    path = request.url.path
    assert request.headers["X-API-Key"] == "test-fixture"
    if path in ("/v3/locations", "/v3/locations/235"):
        results = [location]
    elif path.endswith("/sensors"):
        results = location["sensors"]
    elif path.endswith("/latest"):
        results = [{"sensorsId": 55, "datetime": {"utc": ISSUE.isoformat()}}]
    elif path.startswith("/v3/sensors/"):
        pollutant = "pm25" if "/55/" in path else "pm10"
        end = utc(request.url.params["datetime_to"])
        start = utc(request.url.params["datetime_from"])
        results = [interval(hour(end) - timedelta(hours=i), 60 + i, pollutant)
                   for i in range(45) if hour(end) - timedelta(hours=i) >= start]
    else:
        return httpx.Response(404)
    return httpx.Response(200, json={"meta": {"found": len(results)}, "results": results})


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = SQLite(Path(self.temp.name) / "test.db")

    def record(self, value, at, *, kind="pm25", sensor=55):
        return Observation(station_id=STATION, sensor_id=sensor, pollutant=kind, value=value,
                           observed_at=ISSUE - timedelta(hours=1), period_start_at=ISSUE - timedelta(hours=2),
                           first_seen_at=at, ingested_at=at)

    def test_storage_first_seen_repeated_poll_and_immutable_as_of_revision(self):
        early = ISSUE - timedelta(minutes=12)
        late = ISSUE + timedelta(minutes=12)
        self.assertEqual(self.repo.add_observations([self.record(10, early)])["inserted"], 1)
        self.assertEqual(self.repo.add_observations([self.record(10, late)])["duplicates"], 1)
        self.assertEqual(self.repo.add_observations([self.record(20, late)])["revisions"], 1)
        current = self.repo.latest(STATION, "pm25", 55)
        self.assertEqual((current.value, current.revision, current.first_seen_at, current.available_at),
                         (20, 2, early, late))
        previous = self.repo.history(STATION, ISSUE - timedelta(hours=3), ISSUE, as_of=ISSUE)
        self.assertEqual((previous[0].value, previous[0].revision, previous[0].first_seen_at), (10, 1, early))

    def test_late_pm10_does_not_change_pm25_availability(self):
        self.repo.add_observations([self.record(55, ISSUE), self.record(101, ISSUE + timedelta(minutes=1),
                                                                    kind="pm10", sensor=56)])
        live = self.repo.history(STATION, ISSUE - timedelta(hours=3), ISSUE, as_of=ISSUE)
        replay = self.repo.history(STATION, ISSUE - timedelta(hours=3), ISSUE)
        self.assertEqual([r.pollutant for r in live], ["pm25"])
        self.assertEqual({r.pollutant for r in replay}, {"pm25", "pm10"})

    def test_units_timezones_and_off_grid_quality_flag(self):
        self.assertEqual(unit_factor("mg/m³"), 1000)
        with self.assertRaises(ValueError):
            unit_factor("ppm")
        station = Station(station_id=STATION, name="Test", latitude=28.6, longitude=77.2, sensors={"pm25": 55})
        earlier = utc("2026-11-24T15:30:00+05:30")
        observation = normalize(interval(earlier, 42), station, 55, "pm25", ISSUE, ISSUE)
        self.assertEqual(observation.observed_at, earlier)
        self.assertEqual(observation.quality_flags, ["off_model_grid"])
        self.assertEqual(observation.unit, "ug/m3")
        self.assertIsNone(observation.provider_published_at)

    def test_forecast_digest_mode_and_shape_validation(self):
        base = dict(model_version="v2", artifact_sha256="abc", station_id=STATION, forecast_issue_at=ISSUE,
                    generated_at=ISSUE, mode="live", status="insufficient_data")
        with self.assertRaises(ValueError):
            Forecast(**(base | {"status": "ok"}))
        self.repo.put_forecast(Forecast(**base))
        self.assertIsNotNone(self.repo.forecast(STATION, "v2", "abc", ISSUE, "live"))
        self.assertIsNone(self.repo.forecast(STATION, "v2", "def", ISSUE, "live"))
        self.assertIsNone(self.repo.forecast(STATION, "v2", "abc", ISSUE, "historical_replay"))

    def test_project_dotenv_loads_config_and_preserves_process_overrides(self):
        config = Path("configs/online_inference.yaml").resolve()
        folder = Path(self.temp.name)
        (folder / ".env").write_text(
            f'OPENAQ_API_KEY="local-test-key"\nCLEAR_AIR_ONLINE_CONFIG="{config.as_posix()}"\n',
            encoding="utf-8-sig",
        )
        with patch("backend.config.Path.cwd", return_value=folder), patch.dict(os.environ, {}, clear=True):
            self.assertEqual(load_settings().api_key, SecretStr("local-test-key"))
        with patch("backend.config.Path.cwd", return_value=folder), patch.dict(
            os.environ, {"OPENAQ_API_KEY": "process-test-key"}, clear=True,
        ):
            self.assertEqual(load_settings().api_key, SecretStr("process-test-key"))


class FreshHourlyTests(unittest.IsolatedAsyncioTestCase):
    async def test_recent_pm25_accepts_complete_aligned_hours_and_preserves_receipt_time(self):
        complete_end = ISSUE - timedelta(hours=2)
        complete = interval(complete_end, 124) | {
            "coverage": {"expectedCount": 4, "observedCount": 4, "percentCoverage": 100},
            "summary": {"avg": 123.75},
        }
        partial = interval(ISSUE - timedelta(hours=1), 201) | {
            "coverage": {"expectedCount": 4, "observedCount": 2, "percentCoverage": 50},
        }
        off_grid = interval(ISSUE - timedelta(minutes=15), 320) | {"coverage": complete["coverage"]}
        flagged = interval(ISSUE, 500) | {"coverage": complete["coverage"], "flagInfo": {"hasFlags": True}}
        retrieved = ISSUE + timedelta(minutes=5)

        def respond(request):
            self.assertTrue(request.url.path.endswith("/measurements/hourly"))
            return httpx.Response(200, json={"results": [complete, partial, off_grid, flagged]})

        config = load_settings().model_copy(update={"api_key": SecretStr("test-fixture")})
        provider = OpenAQ(config, transport=httpx.MockTransport(respond), clock=lambda: retrieved)
        self.addAsyncCleanup(provider.aclose)
        rows = await provider.fresh_pm25_hours(55, ISSUE - timedelta(hours=7), ISSUE)
        self.assertEqual(len(rows), 1)
        station = Station(station_id=STATION, name="Test", latitude=28.6, longitude=77.2, sensors={"pm25": 55})
        raw, received = rows[0]
        observation = normalize(raw, station, 55, "pm25", received, retrieved)
        self.assertEqual((observation.value, observation.observed_at, observation.available_at),
                         (123.75, complete_end, retrieved))

    async def test_recent_pm25_loads_older_hours_from_precomputed_feed(self):
        cutoff = ISSUE - timedelta(hours=11)
        calls = []

        def respond(request):
            calls.append((request.url.path, utc(request.url.params["datetime_to"])))
            record = (interval(cutoff, 100) | {
                "coverage": {"expectedCount": 1, "observedCount": 1, "percentCoverage": 100},
            } if request.url.path.endswith("/measurements/hourly") else interval(cutoff - timedelta(hours=1), 95))
            return httpx.Response(200, json={"results": [record]})

        config = load_settings().model_copy(update={"api_key": SecretStr("test-fixture")})
        provider = OpenAQ(config, transport=httpx.MockTransport(respond), clock=lambda: ISSUE)
        provider.pace = no_wait
        self.addAsyncCleanup(provider.aclose)
        rows = await provider.fresh_pm25_hours(55, ISSUE - timedelta(hours=30), ISSUE)
        self.assertEqual([row["value"] for row, _ in rows], [95, 100])
        self.assertEqual(calls, [("/v3/sensors/55/measurements/hourly", ISSUE),
                                 ("/v3/sensors/55/hours", cutoff - timedelta(hours=1))])


class Integration(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = ModelService(load_settings())

    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cfg = load_settings().model_copy(update={"sqlite_path": Path(folder.name) / "test.db",
                                                      "api_key": SecretStr("test-fixture"), "provider_retries": 0})
        self.clock = Clock(ISSUE + timedelta(minutes=12))
        self.service = build_services(self.cfg, model=self.model, clock=self.clock,
                                      transport=httpx.MockTransport(mock_response))
        self.service.provider.pace = no_wait
        self.addAsyncCleanup(self.service.close)

    async def test_history_backfill_recovers_a_gap_without_changing_duplicate_arrival(self):
        station = await self.service.register_location(235)
        sensor = station.sensors["pm25"]
        await self.service.ingest_station(STATION)
        original = self.service.repo.latest(STATION, "pm25", sensor)
        gap = ISSUE - timedelta(hours=12)
        with self.service.repo.connection(write=True) as connection:
            connection.execute("DELETE FROM observations WHERE station_id=? AND observed_at=?",
                               (STATION, gap.isoformat(timespec="microseconds")))
        self.assertEqual(self.service.repo.history(STATION, gap, gap), [])
        self.clock.time += timedelta(minutes=10)
        await self.service.ingest_station(STATION)
        self.assertEqual(self.service.repo.history(STATION, gap, gap), [])
        await self.service.ingest_station(STATION, backfill=True)
        restored = self.service.repo.history(STATION, gap, gap)
        self.assertTrue(restored)
        self.assertTrue(all(row.observed_at == gap and row.available_at == self.clock.time for row in restored))
        self.assertEqual(self.service.repo.latest(STATION, "pm25", sensor), original)

    async def test_discovery_bootstrap_cache_live_and_replay(self):
        found = await self.service.discover(28.65, 77.32, 15, 5)
        self.assertEqual(found[0].station_id, STATION)
        self.assertEqual(found[0].training_station_id, "site_301")
        self.assertIn("pm10", found[0].sensors)
        result = await self.service.onboard(235)
        self.assertGreaterEqual(result["inserted"], 50)
        second = await run_ingestion_job(self.service, [STATION])
        self.assertEqual(second["results"][0]["inserted"], 0)
        self.assertGreater(second["results"][0]["duplicates"], 0)
        early = await self.service.forecast_station(STATION)
        self.assertEqual(early.forecast.status, "awaiting_issue_time")
        self.assertEqual(early.forecast.forecasts, [])
        replay = await self.service.forecast_station(STATION, issue=ISSUE, mode="historical_replay")
        self.assertEqual(replay.forecast.status, "ok")
        self.assertEqual(replay.forecast.mode, "historical_replay")
        self.clock.time += timedelta(hours=1)
        first, duplicate = await asyncio.gather(self.service.forecast_station(STATION),
                                                self.service.forecast_station(STATION))
        self.assertEqual(first.forecast.status, "ok")
        self.assertEqual(len(first.active_forecasts), 6)
        self.assertEqual({first.cache_hit, duplicate.cache_hit}, {False, True})
        self.assertEqual(first.forecast, duplicate.forecast)
        job = await run_forecast_job(self.service, [STATION], issue_at=first.forecast.forecast_issue_at)
        self.assertEqual(job["cache_hits"], 1)
        self.clock.time += timedelta(hours=2)
        earlier = await self.service.forecast_station(STATION, issue=first.forecast.forecast_issue_at)
        self.assertEqual([f.horizon_hours for f in earlier.active_forecasts], [3, 4, 5, 6])

    async def test_frozen_live_version_survives_revision_and_late_auxiliary(self):
        await self.service.onboard(235)
        self.clock.time += timedelta(hours=1)
        active_issue = hour(self.clock())
        first = await self.service.forecast_station(STATION, issue=active_issue)
        self.assertEqual(first.forecast.status, "ok")
        station = self.service.repo.station(STATION)
        late = self.clock()
        changed = normalize(interval(ISSUE, 999), station, 55, "pm25", late, late)
        self.service.repo.add_observations([changed])
        replay = await self.service.forecast_station(STATION, issue=active_issue, mode="historical_replay")
        original = await self.service.forecast_station(STATION, issue=active_issue)
        self.assertEqual(original.forecast, first.forecast)
        self.assertNotEqual(replay.forecast.input_fingerprint, first.forecast.input_fingerprint)
        self.assertNotEqual(replay.forecast.forecasts, first.forecast.forecasts)

    async def test_optional_provider_failure_preserves_pm25(self):
        def partial(request):
            return httpx.Response(503) if "/56/hours" in request.url.path else mock_response(request)

        self.service.provider.client._transport = httpx.MockTransport(partial)
        result = await self.service.onboard(235)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["sensors"]["pm25"]["accepted"], 45)
        self.assertIsNone(self.service.repo.latest(STATION, "pm10", 56))

    async def test_slow_pm10_does_not_hold_back_pm25_persistence(self):
        await self.service.discover(28.65, 77.32, 15, 5)
        auxiliary_started, release = asyncio.Event(), asyncio.Event()

        async def delayed(request):
            if "/56/hours" in request.url.path:
                auxiliary_started.set()
                await release.wait()
            return mock_response(request)

        self.service.provider.client._transport = httpx.MockTransport(delayed)
        polling = asyncio.create_task(self.service.ingest_station(STATION))
        try:
            await asyncio.wait_for(auxiliary_started.wait(), 3)
            async with asyncio.timeout(3):
                while self.service.repo.latest(STATION, "pm25", 55) is None:
                    await asyncio.sleep(0.01)
            early = self.service.repo.latest(STATION, "pm25", 55)
            self.assertIsNone(self.service.repo.latest(STATION, "pm10", 56))
            self.clock.time += timedelta(minutes=20)
        finally:
            release.set()
            await polling
        late = self.service.repo.latest(STATION, "pm10", 56)
        self.assertLess(early.available_at, late.available_at)

    async def test_provider_pagination_retry_and_schema_failures(self):
        count = 0

        def transport(request):
            nonlocal count
            count += 1
            if count == 1:
                return httpx.Response(429, headers={"Retry-After": "0"})
            if count == 4:
                return httpx.Response(200, json={"unexpected": []})
            return httpx.Response(200, json={"meta": {"found": 2}, "results": [{"id": count}]})

        client = OpenAQ(self.cfg.model_copy(update={"provider_retries": 1}),
                        transport=httpx.MockTransport(transport))
        client.pace = no_wait
        self.addAsyncCleanup(client.aclose)
        data = [page async for page, _ in client.pages("/v3/locations", {}, page_size=1)]
        self.assertEqual(len(data), 2)
        with self.assertRaisesRegex(ProviderError, "invalid_provider_response"):
            await client.page("/v3/locations", {})
        with self.assertRaises(ValueError):
            await self.service.discover(91, 77, 30, 10)
        ambiguous = Location.model_validate(mock_response(httpx.Request(
            "GET", "https://api.openaq.org/v3/locations/235", headers={"X-API-Key": "test-fixture"},
        )).json()["results"][0])
        self.service.crosswalk *= 2
        self.assertEqual(self.service.reconcile(ambiguous), (None, "ambiguous"))

    async def test_timeout_is_classified(self):
        def time_out(request):
            raise httpx.ReadTimeout("fixture", request=request)
        client = OpenAQ(self.cfg, transport=httpx.MockTransport(time_out))
        client.pace = no_wait
        self.addAsyncCleanup(client.aclose)
        with self.assertRaisesRegex(ProviderError, "provider_timeout"):
            await client.location(235)
        self.assertEqual(client.metrics()["failed_requests"], 1)

    async def test_reference_forecast_matches_frozen_v2_example_exactly(self):
        directory = self.cfg.model_path.parent
        examples = json.loads((directory / "example_forecasts.json").read_text(encoding="utf-8"))
        example = examples["fresh_station_example"]
        reference = example["stations"][0]
        data = pd.read_csv("demo_assets/forecasts/replay_observations.csv")
        issue = utc(example["forecast_issue_at"])
        data["timestamp"] = pd.to_datetime(data.timestamp, utc=True)
        lookup = pd.read_parquet("data/processed/north-india-2025-2026.parquet",
                                 columns=["station_id", "timestamp", "pm10"],
                                 filters=[("station_id", "==", reference["station_id"]),
                                          ("timestamp", ">=", issue - timedelta(hours=35)),
                                          ("timestamp", "<=", issue)])
        context = data.loc[data.station_id.eq(reference["station_id"]) & data.timestamp.le(issue)].merge(
            lookup, on=["station_id", "timestamp"], how="left",
        )
        payload = context.assign(latitude=reference["latitude"], longitude=reference["longitude"]).to_dict("records")
        actual = self.model.predict(payload, issue, live=False)
        self.assertEqual(actual["forecasts"], reference["forecasts"])

    async def test_geography_and_missing_auxiliary(self):
        for location_id, latitude in [(1001, 28.647622), (1002, 12.97)]:
            key = f"openaq:{location_id}"
            self.service.repo.put_station(Station(station_id=key, name=key, latitude=latitude,
                                                  longitude=77.315809, sensors={"pm25": 55}))
            station = self.service.repo.station(key)
            observed = [normalize(interval(ISSUE - timedelta(hours=n), 50+n), station, 55, "pm25",
                                  self.clock(), self.clock()) for n in range(30)]
            self.service.repo.add_observations(observed)
        unseen = await self.service.forecast_station("openaq:1001", issue=ISSUE, mode="historical_replay")
        far = await self.service.forecast_station("openaq:1002", issue=ISSUE, mode="historical_replay")
        self.assertFalse(unseen.forecast.seen_during_training)
        self.assertEqual(len(unseen.active_forecasts), 6)
        self.assertEqual(far.forecast.status, "unsupported_region")


class ApiTests(unittest.TestCase):
    def test_ready_contract_and_partial_batch(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg = load_settings().model_copy(update={"sqlite_path": Path(folder) / "api.db",
                                                     "api_key": SecretStr("")})
            app = create_app(cfg)
            with TestClient(app) as client:
                ready = client.get("/ready")
                self.assertEqual(ready.status_code, 200)
                self.assertEqual(ready.json()["horizons"], list(range(1, 7)))
                self.assertTrue(ready.headers["X-Request-ID"])
                rows = client.post("/api/v1/forecasts/batch", json={"station_ids": [STATION, "openaq:999"]})
                self.assertEqual(rows.status_code, 200)
                self.assertEqual([row["forecast"]["status"] for row in rows.json()], ["unknown_station"] * 2)
                self.assertEqual(client.get("/api/v1/stations/nearby?latitude=28&longitude=77").status_code, 503)
                self.assertEqual(client.get("/api/v1/analytics/charts/not_a_chart").status_code, 404)
                self.assertEqual(client.post("/api/v1/forecasts/batch", content=b"x"*17000).status_code, 413)
                self.assertEqual(client.get("/docs").status_code, 200)

    def test_integrity_failure_leaves_health_available(self):
        cfg = load_settings().model_copy(update={"artifact_sha256": "0" * 64})
        with TestClient(create_app(cfg)) as client:
            self.assertEqual(client.get("/health").json()["model_loaded"], False)
            self.assertEqual(client.get("/ready").status_code, 503)


if __name__ == "__main__":
    unittest.main()
