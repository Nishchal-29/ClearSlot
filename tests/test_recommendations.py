"""Regression coverage for window optimization and the spatial API integration."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.recommendations.ranking import LOCAL, MIXED, REGIONAL, order
from backend.recommendations.schemas import RecommendationRequest
from backend.recommendations.service import recommend
from backend.recommendations.windows import candidate_grids, integrate
from backend.schemas import IST
from backend.spatial.config import SpatialSettings
from backend.spatial.schemas import LocationForecast, LocationPoint, RegionalMetadata
from test_spatial import ISSUE, NOW, services, station, station_forecast

HOUR = timedelta(hours=1)
VENUES = [{"location_id": key, "latitude": lat, "longitude": lon} for key, lat, lon in
          (("a", 28.601, 77.2), ("b", 28.602, 77.2), ("c", 12.976, 77.599))]


def request(**updates):
    return dict(activity_type="cricket", duration_minutes=120, earliest_start=ISSUE + HOUR,
                latest_end=ISSUE + 4 * HOUR, locations=VENUES[:2]) | updates


def body(data):
    return RecommendationRequest.model_validate(data).model_dump(mode="json")


def point(lead, value, source=LOCAL, width=20, reason=None):
    return LocationPoint(horizon_hours=lead, valid_at=ISSUE + lead * HOUR, source=source,
                         pm25=value, lower_bound=max(0, value-width) if value is not None and source == LOCAL else None,
                         upper_bound=value+width if value is not None and source == LOCAL else None,
                         model_version="test-v2" if source == LOCAL else None, reason=reason,
                         evidence_score=.4 if source == LOCAL else 0)


def forecast(venue, points, *, grid=(29, 77)):
    return LocationForecast(**venue, source=points[0].source, status="success", forecast_issue_at=ISSUE,
        requested_at=NOW, generated_at=NOW, evidence_score=.4, reliability="moderate",
        forecasts=points, contributing_stations=[], rejected_stations=[], warnings=[],
        regional=RegionalMetadata(grid_latitude=grid[0], grid_longitude=grid[1], retrieved_at=NOW)
        if any(p.source == REGIONAL for p in points) else None)


def line(venue, values, source=LOCAL, width=20, **kw):
    return forecast(venue, [point(i, value, source, width) for i, value in enumerate(values, 1)], **kw)


async def run(*forecasts, **updates):
    batch = AsyncMock(return_value=forecasts)
    payload = RecommendationRequest.model_validate(request(**updates))
    response = await recommend(payload, SimpleNamespace(services=SimpleNamespace(clock=lambda: NOW),
                                                        settings=SpatialSettings(), batch=batch))
    return response, batch


class OptimizationTests(unittest.IsolatedAsyncioTestCase):
    def test_temporal_grid_one_two_three_hours_and_exact_fit(self):
        grid = [ISSUE + i * HOUR for i in range(1, 5)]
        for duration, expected in ((1, 3), (2, 2), (3, 1), (4, 0)):
            with self.subTest(duration=duration):
                windows = list(candidate_grids(grid, duration))
                self.assertEqual(len(windows), expected)
                self.assertTrue(all(w[-1] - w[0] == duration * HOUR and w[-1] <= grid[-1] for w in windows))
        self.assertEqual(integrate([60, 120, 80]), 190)

    async def test_model_ranking_integral_comparison_and_input_timezone(self):
        start = (ISSUE + HOUR).astimezone(IST)
        result, batch = await run(line(VENUES[0], [60,120,80,75]), line(VENUES[1], [90,55,60,95]),
                                  earliest_start=start, original_plan={"location_id":"a","start_time":start}, top_k=2)
        picked = result.recommendation
        self.assertEqual((result.status, result.evaluated_window_count, result.eligible_window_count), ("success",4,4))
        self.assertEqual((picked.location_id,picked.start_time,picked.mean_pm25,picked.peak_pm25), ("b",ISSUE+HOUR,65,90))
        self.assertEqual((picked.cumulative_exposure, picked.start_time_ist.utcoffset()), (130,timedelta(hours=5,minutes=30)))
        self.assertEqual(len(result.alternatives), 2)
        self.assertAlmostEqual(result.original_plan_comparison.predicted_reduction_percent, 30/95*100)
        self.assertTrue(result.uncertainty_overlap)
        self.assertEqual(result.comparison_strength,"overlapping_bounds")
        self.assertEqual(batch.call_args.kwargs["now"], NOW)
        batch.assert_awaited_once()
        self.assertTrue(all(len(row.targets(NOW,12,6)) == 4 for row in batch.call_args.args[0]))

    async def test_no_feasible_window_skips_forecasting(self):
        result, batch = await run(duration_minutes=240)
        self.assertEqual(result.status, "no_feasible_window")
        batch.assert_not_awaited()

    async def test_missing_and_unsupported_rejections_report_interval_completeness(self):
        missing = point(4,None,"insufficient_evidence",reason="unsupported_forecast_horizon")
        result,_ = await run(forecast(VENUES[0], [point(1,40),point(2,50),point(3,60),missing]),locations=VENUES[:1])
        self.assertEqual(result.status,"partial_success")
        self.assertEqual(result.rejected_windows[0].forecast_completeness,.5)
        self.assertEqual(result.rejected_windows[0].details,["unsupported_forecast_horizon"])
        self.assertEqual(result.rejected_windows[0].missing_targets,[ISSUE+4*HOUR])

    async def test_conservative_minimizes_upper_bound_and_can_be_worse_than_original(self):
        result,_ = await run(line(VENUES[0],[30]*4,width=100),line(VENUES[1],[50]*4,width=10),
                             ranking_strategy="conservative",original_plan={"location_id":"a","start_time":ISSUE+HOUR})
        self.assertEqual(result.ranking_metric,"upper_bound")
        self.assertEqual(result.recommendation.location_id,"b")
        self.assertEqual(result.recommendation.ranking_score,60)
        self.assertEqual(result.original_plan_comparison.absolute_reduction,-20)
        self.assertLess(result.original_plan_comparison.predicted_reduction_percent,0)

    async def test_zero_original_omits_percentage_and_missing_original_omits_reduction(self):
        plan = {"location_id":"a","start_time":ISSUE+HOUR}
        result,_ = await run(line(VENUES[0],[0]*4),line(VENUES[1],[50]*4),original_plan=plan)
        self.assertEqual(result.original_plan_comparison.absolute_reduction,0)
        self.assertIsNone(result.original_plan_comparison.predicted_reduction_percent)
        result,_ = await run(forecast(VENUES[0],[point(3,40),point(4,50)]),line(VENUES[1],[50]*4),original_plan=plan)
        self.assertEqual(result.original_plan_comparison.status,"original_unavailable")

    async def test_peak_tie_and_determinism(self):
        result,_ = await run(line(VENUES[1],[20,60,20,60]),line(VENUES[0],[40]*4))
        self.assertEqual(result.recommendation.location_id,"a")
        self.assertEqual(result.recommendation.start_time,ISSUE+HOUR)
        self.assertEqual(result.alternatives[0].location_id,"a")
        self.assertLess(order(result.recommendation,"mean_pm25"),order(result.alternatives[-1],"mean_pm25"))

    async def test_distinct_regional_grids_compared_without_bounds(self):
        result,_ = await run(line(VENUES[0],[50]*4,REGIONAL),line(VENUES[1],[30]*4,REGIONAL,grid=(30,78)))
        self.assertEqual(result.recommendation.location_id,"b")
        self.assertEqual(result.comparison_scope,"comparable_regional_forecasts")
        self.assertIsNone(result.recommendation.upper_bound)
        self.assertIsNone(result.recommendation.min_evidence_score)
        self.assertIsNone(result.uncertainty_overlap)

    async def test_shared_grid_returns_equivalent_venues_even_if_snapshots_differ(self):
        result,_ = await run(line(VENUES[1],[30]*4,REGIONAL),line(VENUES[0],[35]*4,REGIONAL),
                             original_plan={"location_id":"b","start_time":ISSUE+HOUR})
        self.assertEqual(result.recommendation.equivalent_location_ids,["a","b"])
        self.assertEqual(result.comparison_strength,"equivalent_grid")
        self.assertEqual(len(result.alternatives),1)
        self.assertEqual(result.original_plan_comparison.reason,"same_regional_grid_and_window")

    async def test_incompatible_sources_and_mixed_windows_receive_separate_rankings(self):
        mixed = forecast(VENUES[0],[point(1,60),point(2,45),point(3,40),point(4,32,REGIONAL)])
        result,_ = await run(mixed,line(VENUES[1],[20]*4,REGIONAL),
                             original_plan={"location_id":"a","start_time":ISSUE+HOUR})
        self.assertEqual(result.status,"comparison_limited")
        self.assertIsNone(result.recommendation)
        self.assertEqual({g.forecast_source for g in result.rankings},{LOCAL,MIXED,REGIONAL})
        by_source = {g.forecast_source:g for g in result.rankings}
        self.assertIsNone(by_source[MIXED].recommendation.lower_bound)
        self.assertIsNone(by_source[REGIONAL].original_plan_comparison.absolute_reduction)
        self.assertEqual(by_source[LOCAL].original_plan_comparison.status,"comparable")

    async def test_conservative_rejects_regional_instead_of_fabricating_bounds(self):
        result,_ = await run(line(VENUES[0],[55]*4,REGIONAL),locations=VENUES[:1],ranking_strategy="conservative")
        self.assertEqual(result.unavailable_reason,"conservative_bounds_unavailable")
        self.assertEqual([row.reason for row in result.rejected_windows],["source_incompatible"]*2)
        self.assertIsNone(result.ranking_metric)


class RecommendationApiTests(unittest.TestCase):
    def setUp(self):
        donor = station(1,0)
        self.service = services([donor],{donor.station_id:station_forecast(donor)})
        app = create_app(self.service.config,service_factory=lambda _:self.service)
        self.client = self.enterContext(TestClient(app))

    def post(self, data):
        return self.client.post("/api/v1/recommendations",json=body(data))

    def test_batch_uses_same_donor_once_and_keeps_existing_forecast_route(self):
        result = self.post(request(forecast_mode="local_ml_only"))
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()["recommendation"]["forecast_source"],LOCAL)
        self.assertEqual(len(result.json()["forecast_series"]),2)
        self.service.forecast_station.assert_awaited_once()
        self.assertEqual(self.client.post("/api/v1/locations/forecast",json=VENUES[0]).status_code,200)
        self.assertIn("/api/v1/recommendations",self.client.get("/openapi.json").json()["paths"])

    def test_missing_local_horizon_returns_unavailable(self):
        result = self.post(request(locations=VENUES[:1],forecast_mode="local_ml_only",
                                   earliest_start=ISSUE+7*HOUR,latest_end=ISSUE+9*HOUR)).json()
        self.assertEqual(result["status"],"insufficient_forecast_data")
        self.assertEqual(result["rejected_windows"][0]["details"],["unsupported_forecast_horizon"])

    def test_timeout_on_one_venue_preserves_successful_local_windows(self):
        async def delayed(*args):
            await asyncio.sleep(2)
        with (patch("backend.spatial.regional_fallback.RegionalProvider.fetch",side_effect=delayed),
              patch("backend.app.load_spatial",return_value=SpatialSettings(regional_seconds=.05))):
            result = self.post(request(locations=[VENUES[0],VENUES[2]])).json()
        self.assertEqual(result["status"],"partial_success")
        self.assertEqual(result["recommendation"]["location_id"],"a")
        self.assertEqual(result["rejected_windows"][0]["details"],["provider_unavailable"])

    def test_bad_constraints_return_structured_422(self):
        base = body(request())
        invalid = [
            {"locations":[VENUES[0]|{"latitude":91}]},
            {"locations":[VENUES[0],VENUES[1]|{"location_id":"a"}]},
            {"locations":[VENUES[0],VENUES[0]|{"location_id":"other"}]},
            {"duration_minutes":90}, {"duration_minutes":0}, {"ranking_strategy":"arbitrary"}, {"top_k":0},
            {"earliest_start":"2026-12-15T16:00:00"}, {"earliest_start":ISSUE.isoformat()},
            {"earliest_start":(ISSUE+HOUR+timedelta(minutes=30)).isoformat()},
            {"latest_end":(ISSUE+12*HOUR).isoformat(), "earliest_start":ISSUE.isoformat()},
            {"latest_end":(ISSUE+13*HOUR).isoformat()},
            {"latest_end":(ISSUE-HOUR).isoformat()},
            {"original_plan":{"location_id":"unknown","start_time":(ISSUE+HOUR).isoformat()}},
            {"original_plan":{"location_id":"a","start_time":(ISSUE+4*HOUR).isoformat()}},
            {"locations":[VENUES[0]|{"location_id":str(i),"latitude":i} for i in range(6)]},
        ]
        for updates in invalid:
            with self.subTest(updates=updates):
                response = self.client.post("/api/v1/recommendations",json=base|updates)
                self.assertEqual(response.status_code,422)
                self.assertEqual(response.json()["error"]["code"],"invalid_request")
