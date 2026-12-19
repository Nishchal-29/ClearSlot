from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock

from pydantic import ValidationError

from backend.recommendations.planning_assistant import Action, Classification, optimize, planning_sections


def saved_plan():
    return {
        "trace": {"issue": "2026-12-19T11:30:00+00:00", "selected": {
            "start_time_ist": "2026-12-19T18:00:00+05:30", "location_id": "preferred",
            "mean_pm25": 25.69, "forecast_source": "regional_api_fallback",
        }},
        "plan_request": {
            "activity_type": "cricket", "duration_minutes": 120, "forecast_mode": "auto",
            "ranking_strategy": "balanced", "earliest_start": "2026-12-19T17:00:00+05:30",
            "latest_end": "2026-12-19T22:00:00+05:30",
            "locations": [
                {"location_id": "preferred", "latitude": 12.97, "longitude": 77.59},
                {"location_id": "other", "latitude": 12.91, "longitude": 77.64},
            ],
        },
    }


class PlanningInsightsTest(TestCase):
    def test_regional_insights_use_ranked_options_and_actual_fallback_reason(self):
        row = {"start_time_ist": "2026-12-19T17:00:00+05:30", "end_time_ist": "2026-12-19T19:00:00+05:30",
               "location_name": "Bengaluru ground", "mean_pm25": 25.69}
        group = {"source": "regional_api_fallback", "strategy": "lowest_predicted_pollution", "preferred": row,
                 "alternative": row | {"mean_pm25": 26.76, "start_time_ist": "2026-12-19T19:00:00+05:30",
                                       "end_time_ist": "2026-12-19T21:00:00+05:30"},
                 "count": 3, "min_mean": 25.69, "max_mean": 26.76, "min_peak": 27.9, "max_peak": 27.9,
                 "fallback_reasons": ["unsupported_model_region"], "overlap": None}
        by_title = {section.title: section.text for section in planning_sections({"groups": [group]})}
        self.assertIn("1.07 µg/m³ higher", by_title["Alternative · 19:00 to 21:00 IST"])
        self.assertIn("same predicted peak", by_title["Schedule flexibility"])
        self.assertIn("outside the supported region", by_title["Why regional forecasting?"])
        self.assertIn("uncertainty bounds are unavailable", by_title["What should you know?"])

    def test_actions_reject_unverified_output(self):
        for value in [{"topic": "shift", "hours": 1.5}, {"topic": "duration", "hours": "2"},
                      {"topic": "preferred", "answer": "invented"}, {"topic": "unrecognized"}]:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                Action.model_validate(value)

    def test_explicit_later_shift_overrides_reversed_model_direction(self):
        output = Classification(topic="shift", hours=1, direction="earlier")
        self.assertEqual(output.action("What if I start one hour later?").hours, 1)
        self.assertEqual(output.action("Start one hour earlier.").hours, -1)
        self.assertEqual(output.action("Earlier or later?").topic, "clarify")


class RecalculationTest(IsolatedAsyncioTestCase):
    async def test_shift_uses_exact_new_start_and_only_saved_winning_venue(self):
        run = AsyncMock(return_value=SimpleNamespace(rankings=[]))
        message, recalculated = await optimize(saved_plan(), Action(topic="shift", hours=1), run)
        plan = run.await_args.args[0]
        self.assertEqual(plan.earliest_start.isoformat(), "2026-12-19T13:30:00+00:00")
        self.assertEqual(plan.duration_minutes, 120)
        self.assertEqual([venue.location_id for venue in plan.locations], ["preferred"])
        self.assertTrue(recalculated)
        self.assertIn("no complete eligible", message)

    async def test_duration_clarifies_then_reranks_original_window_and_venues(self):
        run = AsyncMock(return_value=SimpleNamespace(rankings=[]))
        message, recalculated = await optimize(saved_plan(), Action(topic="duration"), run)
        self.assertIn("How many", message)
        self.assertFalse(recalculated)
        run.assert_not_awaited()
        await optimize(saved_plan(), Action(topic="duration", hours=3), run)
        plan = run.await_args.args[0]
        self.assertEqual(plan.duration_minutes, 180)
        self.assertEqual(plan.earliest_start.isoformat(), "2026-12-19T11:30:00+00:00")
        self.assertEqual([venue.location_id for venue in plan.locations], ["preferred", "other"])
