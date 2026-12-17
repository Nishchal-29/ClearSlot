from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd
import sklearn
from sklearn.dummy import DummyRegressor

from ML.data import HISTORY
from ML.config import serialize
from ML.dataset import local_clock, outage_lengths
from ML.evaluation import activity_backtest
from ML.features import (
    FEATURES, HORIZONS, METEO_FEATURES, build_origins, chronological_partitions, expand_leads,
    station_origins,
)
from ML.inference import context_at, predict, predict_request
from ML.models import apply_calibration, calibrate, load_bundle, order_quantiles, save_bundle
from ML.openaq import clean_archive_rows
from ML.training import spatial_holdout


def fixture(station="new_station", n=250):
    clock = pd.date_range("2026-01-01T00:30Z", periods=n, freq="h")
    return pd.DataFrame({
        "station_id": station, "timestamp": clock, "latitude": 28.6, "longitude": 77.2,
        "pm25": 50.0 + np.arange(n) * 0.1, "pm10": np.nan,
        "weather_at": pd.Series(pd.NaT, dtype="datetime64[ns, UTC]", index=np.arange(n)),
    }).reindex(columns=HISTORY)


def dummy_bundle():
    columns = [column for column in FEATURES if column not in METEO_FEATURES]
    models = {q: DummyRegressor(strategy="constant", constant=value).fit([[0]], [0])
              for q, value in (("q10", -10), ("q50", 0), ("q90", 10))}
    return {
        "version": 2, "model_version": "test-artifact", "versions": {"scikit-learn": sklearn.__version__},
        "features": columns, "models": models, "residual": True, "short_model": None, "threads": 1,
        "blend": {int(lead): 1.0 for lead in HORIZONS},
        "stations": {"seen": {"latitude": 28.6, "longitude": 77.2}},
        "settings": {"max_age_hours": 6, "min_recent_readings": 3, "near_km": 80, "max_distance_km": 250},
        "calibration": {"pooled": {"lower": 0, "upper": 0}, "leads": {}, "groups": {}},
    }


class V2Tests(unittest.TestCase):
    def test_hourly_ist_grid_and_outage_audit(self):
        from datetime import date

        clock = local_clock(date(2025, 11, 25), date(2026, 11, 24))
        self.assertEqual(len(clock), 8760)
        self.assertEqual(clock[0], pd.Timestamp("2025-11-24T18:30Z"))
        np.testing.assert_array_equal(outage_lengths([False, False, True, False]), [2, 1])

    def test_archive_uses_matching_location_and_exact_hour(self):
        raw = pd.DataFrame({
            "location_id": [235, 235, 982], "parameter": "pm25", "units": "mg/m³",
            "datetime": ["2026-11-24T09:00:00+05:30", "2026-11-24T09:15:00+05:30",
                         "2026-11-24T09:00:00+05:30"],
            "value": [.08, 2., 4.],
        })
        cleaned = clean_archive_rows(raw, 235)
        self.assertEqual(cleaned.index.tolist(), [pd.Timestamp("2026-11-24T03:30Z")])
        self.assertEqual(cleaned.pm25.item(), 80.)

    def test_weather_future_and_arrival_are_masked(self):
        history = fixture(n=30)
        history["available_at"] = history.timestamp + pd.Timedelta(hours=2)
        history["weather_at"] = history.timestamp.dt.floor("h")
        history["temperature_2m"] = 12.
        history["weather_issue_at"] = history.timestamp + pd.Timedelta(hours=1)
        issue = history.timestamp.iloc[-1]
        context, unknown = context_at(history, issue, live=True)
        self.assertFalse(unknown)
        self.assertTrue(context.temperature_2m.isna().all())
        self.assertTrue(context.pm25.tail(2).isna().all())
        self.assertEqual(context.pm25.notna().sum(), 28)

    def test_augmentation_recomputes_context_and_keeps_original_label(self):
        rows = fixture()
        rows.loc[39, "pm25"] = np.nan
        index = np.array([40])
        current = build_origins(rows, index)
        delayed = build_origins(rows, index, outage=2, scenario="delayed_arrival")
        self.assertEqual(delayed.age_hours.item(), 2)
        self.assertEqual(delayed.persistence.item(), np.float32(rows.pm25.iloc[38]))
        self.assertNotEqual(delayed.pm25_mean_6h.item(), current.pm25_mean_6h.item())
        for origins in (current, delayed):
            origins[[f"actual_{h}" for h in HORIZONS]] = rows.pm25.iloc[40 + HORIZONS].to_numpy()[None, :]
        forecasts = expand_leads(pd.concat([current, delayed]), labels=True)
        self.assertTrue((forecasts.groupby("horizon_hours").actual.nunique() == 1).all())
        self.assertTrue(forecasts.valid_at.gt(forecasts.timestamp).all())

    def test_holdout_is_grouped_and_labels_stay_within_partition(self):
        data = pd.DataFrame({
            "station_id": list("abcdef"), "state": "state", "city": ["A", "A", "B", "B", "C", "C"],
        })
        held = spatial_holdout(data, 1/3, 42)
        self.assertEqual(len(held), 2)
        self.assertEqual(data.loc[data.station_id.isin(held)].city.nunique(), 1)
        rows = fixture()
        boundaries = chronological_partitions(rows.timestamp, [.65, .10, .10, .15])
        origins = station_origins(rows, boundaries, augmentation_ratio=.3, augment_test=True)
        for name, (start, stop) in boundaries.items():
            part = origins.loc[origins.split.eq(name)]
            self.assertTrue(part.timestamp.ge(start).all())
            self.assertTrue((part.timestamp + pd.Timedelta(hours=6)).lt(stop).all())
        self.assertTrue((origins.loc[origins.split.eq("validation")].scenario == "natural").all())

    def test_quantiles_and_calibration(self):
        ordered = order_quantiles(np.asarray([[10., -2., -3.], [9., 3., 1.]]))
        np.testing.assert_allclose(ordered, [[0, 0, 0], [3, 3, 3]])
        rows = pd.DataFrame({"horizon_hours": 1, "age_hours": 0, "actual": [20.] * 200})
        raw = np.tile([5., 10., 15.], (len(rows), 1))
        adjusted = apply_calibration(rows, raw, calibrate(rows, raw))
        self.assertTrue((adjusted[:, 2] == 20).all())
        self.assertTrue((adjusted[:, 0] <= adjusted[:, 1]).all())

    def test_unseen_batch_feature_parity_serialization_and_stale_abstention(self):
        rows = fixture(n=35)
        issue = rows.timestamp.iloc[-1]
        far = rows.assign(station_id="far", latitude=0., longitude=0.)
        stale = rows.assign(station_id="stale")
        stale.loc[stale.timestamp.gt(issue - pd.Timedelta(hours=7)), "pm25"] = np.nan
        tiny = rows.tail(10).assign(station_id="tiny")
        bundle = dummy_bundle()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "model.joblib"
            save_bundle(path, bundle)
            result = predict(pd.concat([rows, far, stale, tiny]), load_bundle(path), issue)
        expected = build_origins(rows, np.asarray([len(rows) - 1])).persistence.item()
        stations = {item["station_id"]: item for item in result["stations"]}
        self.assertEqual(stations["far"]["status"], "unsupported_region")
        self.assertEqual(stations["stale"]["status"], "stale")
        self.assertEqual(stations["tiny"]["status"], "insufficient_data")
        self.assertEqual(stations["new_station"]["status"], "ok")
        self.assertFalse(stations["new_station"]["seen_during_training"])
        self.assertEqual(len(stations["new_station"]["forecasts"]), 6)
        self.assertTrue(all(item["q50"] == expected for item in stations["new_station"]["forecasts"]))
        self.assertNotIn("NaN", serialize(result))

    def test_live_adapter_requires_known_arrivals_and_supports_seen_station(self):
        rows = fixture("seen", n=33).drop(columns=["pm10", "weather_at", *METEO_FEATURES[:5]])
        issue = rows.timestamp.iloc[-1]
        response = predict(rows, dummy_bundle(), issue, live=True)
        self.assertEqual(response["stations"][0]["status"], "insufficient_data")
        values = rows[["station_id", "timestamp", "latitude", "longitude", "pm25"]].copy()
        values["ingested_at"] = values.timestamp.map(pd.Timestamp.isoformat)
        values["timestamp"] = values.timestamp.map(pd.Timestamp.isoformat)
        response = predict_request({"history": values.to_dict("records"), "forecast_issue_at": issue.isoformat()},
                                   dummy_bundle())
        self.assertTrue(response["stations"][0]["seen_during_training"])
        self.assertEqual(response["stations"][0]["status"], "ok")

    def test_activity_eligibility_is_local_and_keeps_missing_forecasts(self):
        issues = []
        for city, level in (("A", 100.), ("B", 25.)):
            for lead in HORIZONS:
                issues.append({"timestamp": pd.Timestamp("2026-01-01T00:30Z"), "city": city, "state": city,
                               "station_id": city, "horizon_hours": lead, "actual": level,
                               "q50": level, "q90": level + 10, "persistence": level})
        outcomes = activity_backtest(pd.DataFrame(issues))
        self.assertEqual(outcomes[0]["samples"], 2)
        self.assertEqual(outcomes[0]["observed_mean_pm25"], 62.5)


if __name__ == "__main__":
    unittest.main()
