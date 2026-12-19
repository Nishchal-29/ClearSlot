import asyncio
from datetime import timedelta
from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock

import httpx
from fastapi.testclient import TestClient

from backend.app import build_services, create_app
from backend.config import load_settings
from backend.schemas import Forecast, ForecastView, Station, utc
from backend.spatial.config import SpatialSettings
from backend.spatial.geo import bounding_boxes, haversine
from backend.spatial.interpolation import Signal, estimate
from backend.spatial.regional_fallback import RegionalProvider, RegionalUnavailable, TTLCache, align
from backend.spatial.schemas import LocationBatch, LocationRequest
from pydantic import SecretStr
from test_online import Clock, mock_response
from backend.spatial.service import SpatialService

ISSUE = utc("2026-12-15T08:30:00Z")
NOW = ISSUE+timedelta(minutes=5)
BASE = {"location_id":"venue","location_name":"Practice ground","latitude":28.6,"longitude":77.2}


def station(number, distance_degrees, sensor=None):
    return Station(station_id=f"openaq:{number}",name=f"Station {number}",latitude=28.6+distance_degrees,
                   longitude=77.2,sensors={"pm25": sensor or number})


def station_forecast(value, origin=ISSUE, age=1, median=60):
    return Forecast(station_id=value.station_id,mode="live",model_version="test",artifact_sha256="test",
        forecast_issue_at=origin,generated_at=NOW,status="ok",
        data_quality={"last_pm25_at":NOW-timedelta(hours=age),"geographical_applicability":"in_domain"},
        forecasts=[dict(valid_at=origin+timedelta(hours=h),horizon_hours=h,
                        q10=median+h-10,q50=median+h,q90=median+h+10) for h in range(1,7)])


def services(stations, forecasts):
    return SimpleNamespace(
        clock=lambda:NOW,
        config=load_settings(),
        close=AsyncMock(),
        repo=SimpleNamespace(stations=Mock(return_value=stations)),
        model=SimpleNamespace(applicable=lambda lat,lon:("in_domain",0) if lat>23 else ("outside_coverage",500)),
        provider=SimpleNamespace(configured=False),
        forecast_station=AsyncMock(side_effect=lambda key,issue:SimpleNamespace(forecast=forecasts[key])),
    )


class GeometryAndWeights(unittest.TestCase):
    def test_haversine_and_antimeridian(self):
        self.assertAlmostEqual(haversine(0,0,1,0),111.195,places=2)
        self.assertAlmostEqual(haversine(0,179.9,0,-179.9),22.239,places=2)
        self.assertEqual(len(bounding_boxes(0,179.9,50)),2)

    def test_weights_bounds_and_maximum(self):
        cfg = SpatialSettings()
        signals = [Signal(str(i),i,1,0,40,60+i,80) for i in range(9)]
        mean,lo,hi,spread,score,weighted = estimate(signals,cfg)
        self.assertEqual(len(weighted),5)
        self.assertAlmostEqual(sum(x[2] for x in weighted),1)
        self.assertAlmostEqual(weighted[1][1]/weighted[0][1],.818730753)
        self.assertLessEqual(lo,mean)
        self.assertGreaterEqual(hi,mean)
        self.assertGreater(spread,0)
        self.assertIsNone(estimate([Signal("far",45,1,0,40,60,80)],cfg))
        _,lo,hi,spread,_,_ = estimate([Signal("near",2,1,0,40,60,80)],cfg)
        self.assertEqual((lo,hi,spread),(38,82,0))


class SpatialTests(unittest.IsolatedAsyncioTestCase):
    async def test_modes_explicit_target_inclusive_range_and_mixed(self):
        a = station(1,.004)
        svc = services([a],{a.station_id:station_forecast(a)})
        target = ISSUE+timedelta(hours=7)
        before = int(target.timestamp())//3600*3600
        provider = SimpleNamespace(fetch=AsyncMock(return_value=({before:30,before+3600:34},
            {"grid_latitude":28.6,"grid_longitude":77.2,"retrieved_at":NOW})))
        runner = SpatialService(svc,SpatialSettings(),provider)
        request = LocationRequest(**(BASE|{"target_time":target,"forecast_mode":"local_ml_only"}))
        result = (await runner.batch([request]))[0]
        self.assertEqual(result.status,"unsupported_horizon")
        self.assertEqual(result.forecasts[0].reason,"unsupported_forecast_horizon")
        provider.fetch.assert_not_awaited()
        regional = request.model_copy(update={"forecast_mode":"regional_only"})
        result = (await runner.batch([regional]))[0]
        self.assertEqual(result.forecasts[0].pm25,32)
        svc.forecast_station.assert_not_awaited()
        span = LocationRequest(**(BASE|{"start_time":target-timedelta(hours=1),"end_time":target}))
        result = (await runner.batch([span]))[0]
        self.assertEqual(result.source,"mixed")
        self.assertEqual([row.horizon_hours for row in result.forecasts],[6,7])
        self.assertEqual(result.forecasts[1].fallback_reason,"unsupported_forecast_horizon")
        self.assertEqual(result.forecasts[0].contributing_stations[0].horizon_hours,6)

    async def test_genuine_bootstrap_waits_for_next_issue_and_deduplicates(self):
        base_issue = utc("2026-11-24T10:30:00Z")
        clock = Clock(base_issue+timedelta(minutes=10))
        with TemporaryDirectory() as directory:
            cfg = load_settings().model_copy(update={"sqlite_path":Path(directory)/"test.db",
                "api_key":SecretStr("test-fixture")})
            service = build_services(cfg,clock=clock,transport=httpx.MockTransport(mock_response))
            async def no_pace():
                pass
            service.provider.pace = no_pace
            station_fixture = await service.register_location(235)
            service.provider.spatial_locations = AsyncMock(return_value=[])
            regional = SimpleNamespace(fetch=AsyncMock(side_effect=AssertionError("local mode accessed provider")))
            runner = SpatialService(service,SpatialSettings(),regional)
            request = LocationRequest(location_id="test",latitude=station_fixture.latitude,
                                      longitude=station_fixture.longitude,forecast_mode="local_ml_only")
            try:
                first,second = await runner.batch([request,request])
                self.assertEqual(first.status,"pending")
                self.assertEqual(first.observation_acquisition,second.observation_acquisition)
                self.assertEqual(first.observation_acquisition[station_fixture.station_id],"history_stored")
                self.assertIsNone(service.repo.latest(station_fixture.station_id,"pm25",55,as_of=base_issue))
                self.assertIsNotNone(service.repo.latest(station_fixture.station_id,"pm25",55,as_of=clock()))
                repeat = (await runner.batch([request]))[0]
                self.assertEqual(repeat.status,"pending")
                clock.time = base_issue+timedelta(hours=1,minutes=5)
                after = (await runner.batch([request]))[0]
                self.assertEqual(after.source,"local_ml_estimate")
                self.assertEqual(len(after.forecasts),6)
                self.assertFalse(after.forecasts[0].contributing_stations[0].cache_hit)
                again = (await runner.batch([request]))[0]
                self.assertTrue(again.forecasts[0].contributing_stations[0].cache_hit)
            finally:
                await service.close()

    async def test_batch_station_reuse_range_duplicate_and_stale(self):
        a,b,c,d = station(1,.004),station(2,.007,sensor=1),station(3,.01),station(4,.51)
        svc = services([a,b,c,d],{a.station_id:station_forecast(a),b.station_id:station_forecast(b),
                                 c.station_id:station_forecast(c,age=7)})
        provider = SimpleNamespace(fetch=AsyncMock(side_effect=RegionalUnavailable))
        ready, repeat, remote = await SpatialService(svc,SpatialSettings(),provider).batch([
            LocationRequest(**BASE),LocationRequest(**(BASE|{"location_id":"next"})),
            LocationRequest(**(BASE|{"latitude":12.9})),
        ])
        self.assertEqual(ready.source,"local_ml_estimate")
        self.assertEqual(len(ready.forecasts),6)
        self.assertEqual(ready.forecasts,repeat.forecasts)
        self.assertEqual({r.reason for r in ready.rejected_stations},
                         {"duplicate_sensor_or_location","stale_observations"})
        self.assertEqual(svc.forecast_station.await_count,3)
        self.assertEqual(remote.status,"insufficient_evidence")

    async def test_older_origin_matches_target_not_horizon(self):
        a = station(1,.004)
        svc = services([a],{a.station_id:station_forecast(a,ISSUE-timedelta(hours=1),age=2)})
        provider = SimpleNamespace(fetch=AsyncMock(side_effect=RegionalUnavailable))
        output = (await SpatialService(svc,SpatialSettings(),provider).batch([LocationRequest(**BASE)]))[0]
        self.assertEqual(output.forecasts[0].pm25,62)
        self.assertEqual(output.forecasts[0].valid_at,ISSUE+timedelta(hours=1))
        self.assertIsNone(output.forecasts[-1].pm25)
        self.assertEqual(output.status,"partial")

    async def test_reserve_replaces_stale_nearer_candidates_for_all_leads(self):
        nearby = [station(number, number * .001) for number in range(1, 11)]
        donor = station(11, .011)
        sensors = {item.station_id: station_forecast(item, age=7) for item in nearby}
        sensors[donor.station_id] = station_forecast(donor)
        provider = SimpleNamespace(fetch=AsyncMock(side_effect=RegionalUnavailable))
        runner = SpatialService(services([*nearby, donor], sensors), SpatialSettings(), provider)
        result = (await runner.batch([LocationRequest(**(BASE | {"forecast_mode": "local_ml_only"}))]))[0]
        self.assertEqual(result.source, "local_ml_estimate")
        self.assertEqual([point.horizon_hours for point in result.forecasts], list(range(1, 7)))
        self.assertEqual([item.station_id for item in result.contributing_stations], [donor.station_id])
        provider.fetch.assert_not_awaited()

    async def test_regional_validation_retry_alignment_and_no_bounds(self):
        target = ISSUE+timedelta(hours=1)
        before = int(target.timestamp())//3600*3600
        requests = []
        def reply(req):
            requests.append(req)
            if len(requests)==1:
                raise httpx.ReadTimeout("fixture",request=req)
            return httpx.Response(200,json={"latitude":12.8,"longitude":77.3,"utc_offset_seconds":0,
                  "hourly_units":{"pm2_5":"μg/m³"},"hourly":{"time":[before,before+3600],"pm2_5":[20,34]}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            provider = RegionalProvider(client,lambda:NOW,10,TTLCache())
            svc = services([],{})
            req = LocationRequest(**(BASE|{"latitude":12.9,"horizon_hours":1}))
            a,b = await SpatialService(svc,SpatialSettings(),provider).batch([req,req])
            self.assertEqual(a.model_dump(exclude={"processing_ms"}),b.model_dump(exclude={"processing_ms"}))
            self.assertEqual(len(requests),2)
            self.assertEqual(a.source,"regional_api_fallback")
            self.assertEqual(a.forecasts[0].pm25,27)
            self.assertIsNone(a.forecasts[0].lower_bound)
            self.assertEqual(a.regional.resolution_km,45)
            self.assertIsNone(align({before:20},target))


class LocationAPI(unittest.TestCase):
    def test_temporal_schema_and_shared_batch(self):
        target = (ISSUE+timedelta(hours=2)).isoformat()
        for invalid in ({"target_time":target,"horizon_hours":1},{"target_time":"2026-12-15T16:00:00"},
                        {"target_time":"2026-12-15T16:15:00+05:30"},{"start_time":target}):
            with self.assertRaises(ValueError):
                LocationRequest(**(BASE|invalid))
        past = LocationRequest(**(BASE|{"target_time":ISSUE.isoformat()}))
        with self.assertRaises(ValueError):
            past.targets(NOW,12,6)
        batch = LocationBatch(locations=[BASE,BASE|{"horizon_hours":1,"forecast_mode":"auto"}],
                              target_time=target,forecast_mode="local_ml_only")
        first,second = batch.resolved()
        self.assertEqual(first.target_time,utc(target))
        self.assertEqual(first.forecast_mode,"local_ml_only")
        self.assertEqual(second.horizon_hours,1)
        self.assertEqual(second.forecast_mode,"auto")

    def test_swagger_routes_and_validation(self):
        item = station(1,.004)
        svc = services([item],{item.station_id:station_forecast(item)})
        with TestClient(create_app(svc.config,service_factory=lambda settings:svc)) as client:
            response = client.post("/api/v1/locations/forecast",json=BASE)
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json()["source"],"local_ml_estimate")
            request = {"locations":[BASE,BASE|{"location_id":"second"}]}
            self.assertEqual(len(client.post("/api/v1/locations/forecast/batch",json=request).json()),2)
            self.assertEqual(client.post("/api/v1/locations/forecast",json=BASE|{"longitude":181}).status_code,422)
            paths = client.get("/openapi.json").json()["paths"]
            self.assertIn("/api/v1/stations/{station_id}/forecast",paths)
            self.assertIn("/api/v1/analytics/spatial",paths)
