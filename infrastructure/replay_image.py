"""Prepare and verify a minimal frozen-model smoke fixture outside the image."""

import argparse
from datetime import timedelta
import json
from math import isclose
from pathlib import Path

import pandas as pd

from backend.config import load_settings
from backend.model import ModelService
from backend.schemas import utc


def prepare(destination):
    directory = load_settings().model_path.parent
    example = json.loads((directory / "example_forecasts.json").read_text(encoding="utf-8"))["fresh_station_example"]
    station = example["stations"][0]
    issue = utc(example["forecast_issue_at"])
    rows = pd.read_csv("demo_assets/forecasts/replay_observations.csv")
    rows["timestamp"] = pd.to_datetime(rows.timestamp, utc=True)
    lookup = pd.read_parquet("data/processed/north-india-2025-2026.parquet",
                             columns=["station_id", "timestamp", "pm10"],
                             filters=[("station_id", "==", station["station_id"]),
                                      ("timestamp", ">=", issue - timedelta(hours=35)),
                                      ("timestamp", "<=", issue)])
    context = rows.loc[rows.station_id.eq(station["station_id"]) & rows.timestamp.le(issue)].merge(
        lookup, on=["station_id", "timestamp"], how="left",
    ).assign(latitude=station["latitude"], longitude=station["longitude"])
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "issue_at": issue.isoformat(), "inputs": json.loads(context.to_json(orient="records", date_format="iso",
                                                                           double_precision=15)),
        "forecasts": station["forecasts"],
    }
    destination.write_text(json.dumps(payload, allow_nan=False), encoding="utf-8")


def verify(source):
    from backend.aws.entrypoints import api_handler, forecast_handler, ingestion_handler

    assert all(callable(handler) for handler in (api_handler, forecast_handler, ingestion_handler))
    bundle = json.loads(source.read_text(encoding="utf-8"))
    model = ModelService(load_settings())
    result = model.predict(bundle["inputs"], utc(bundle["issue_at"]), live=False)
    if result["status"] != "ok" or len(result["forecasts"]) != 6:
        raise RuntimeError("Frozen replay failed to produce six forecast horizons")
    maximum_error = 0.0
    for actual, expected in zip(result["forecasts"], bundle["forecasts"], strict=True):
        for key, value in expected.items():
            if key in ("q10", "q50", "q90"):
                maximum_error = max(maximum_error, abs(actual[key] - value))
                if not isclose(actual[key], value, rel_tol=1e-12, abs_tol=1e-10):
                    raise RuntimeError(f"Replay mismatch at horizon {actual['horizon_hours']}, {key}")
            elif actual[key] != value:
                raise RuntimeError(f"Replay metadata mismatch for {key}")
    print(json.dumps({"model_version": model.version, "sha256": model.digest,
                      "verified_quantiles": 18, "max_absolute_error_ug_m3": maximum_error}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "verify"])
    parser.add_argument("fixture", type=Path)
    options = parser.parse_args()
    (prepare if options.action == "prepare" else verify)(options.fixture)


if __name__ == "__main__":
    main()
