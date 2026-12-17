"""Accuracy, uncertainty, robustness and retrospective scheduling metrics."""

from pathlib import Path

import numpy as np
import pandas as pd

from ML.data import IST
import json

from .config import read_table, save_json, save_table
from .models import QUANTILES


def point_metrics(actual, prediction) -> dict:
    actual, prediction = np.asarray(actual), np.asarray(prediction)
    common = np.isfinite(actual) & np.isfinite(prediction)
    if not common.any():
        return {"samples": 0, "mae": None, "rmse": None, "bias": None, "median_absolute_error": None,
                "r2": None}
    errors = prediction[common] - actual[common]
    squared = np.square(errors).sum(dtype=np.float64)
    centered = np.square(actual[common] - actual[common].mean()).sum(dtype=np.float64)
    return {
        "samples": int(common.sum()), "mae": float(np.abs(errors).mean()),
        "rmse": float(np.sqrt(squared / int(common.sum()))), "bias": float(errors.mean()),
        "median_absolute_error": float(np.median(np.abs(errors))),
        "r2": float(1 - squared / centered) if centered > 0 else None,
    }


def probabilistic(rows: pd.DataFrame) -> dict:
    result = point_metrics(rows.actual, rows.q50)
    if not result["samples"]:
        return result
    actual, lower, upper = rows.actual, rows.q10, rows.q90
    width = upper - lower
    below, above = actual.lt(lower), actual.gt(upper)
    result.update(
        coverage=float((~below & ~above).mean()),
        width=float(width.mean()), median_width=float(width.median()),
        below_q10=float(below.mean()), above_q90=float(above.mean()),
        interval_score=float((width + 10 * (lower - actual).clip(lower=0)
                              + 10 * (actual - upper).clip(lower=0)).mean()),
        pinball={
            name: float(np.maximum(quantile * (actual - rows[name]),
                                   (quantile - 1) * (actual - rows[name])).mean())
            for name, quantile in QUANTILES.items()
        },
    )
    for method in ("persistence", "seasonal_persistence", "rolling_mean", "ridge"):
        comparable = rows.loc[rows[method].notna()]
        baseline = point_metrics(comparable.actual, comparable[method])
        mae = point_metrics(comparable.actual, comparable.q50)["mae"]
        result[f"{method}_mae"] = baseline["mae"]
        result[f"{method}_rmse"] = baseline["rmse"]
        result[f"{method}_samples"] = baseline["samples"]
        result[f"{method}_matched_model_mae"] = mae
        result[f"{method}_skill_pct"] = 100 * (1 - mae / baseline["mae"]) if baseline["mae"] else None
    return result


def summarise(rows: pd.DataFrame, dimensions: list[str]) -> list[dict]:
    records = []
    for keys, group in rows.groupby(dimensions, observed=True, dropna=False):
        keys = keys if isinstance(keys, tuple) else (keys,)
        available = group.dropna(subset=["q10", "q50", "q90", "actual"])
        records.append({
            **dict(zip(dimensions, keys)), "eligible_labels": len(group),
            "availability": len(available) / len(group),
            **probabilistic(available),
        })
    return records


def activity_backtest(test: pd.DataFrame, *, threshold=150, uncertainty_weight=0.5) -> list[dict]:
    """Compare station/window decisions on origins with complete future ground truth."""
    key = ["timestamp", "state", "city", "station_id"]
    columns = ["actual", "q50", "q90", "persistence"]
    values = test.pivot(index=key, columns="horizon_hours", values=columns).sort_index()
    actual = values["actual"].dropna()
    values = values.loc[actual.index]
    candidate = values["q50"].notna().all(axis=1)
    issue_key = ["timestamp", "state", "city"]
    all_issues = actual.index.droplevel("station_id").nunique()
    values = values.loc[candidate]
    if values.empty:
        return []
    actual = values["actual"].to_numpy()
    median = values["q50"].to_numpy()
    upper = values["q90"].to_numpy()
    persistence = values["persistence"].to_numpy()
    results = []
    for duration in (1, 2, 3):
        def averages(array):
            return np.lib.stride_tricks.sliding_window_view(array, duration, axis=1).mean(axis=-1)

        observed = averages(actual)
        width = observed.shape[1]
        candidates = pd.DataFrame({
            **{name: values.index.get_level_values(name).repeat(width) for name in issue_key},
            "observed": observed.ravel(),
            "oracle": observed.ravel(), "median": averages(median).ravel(),
            "uncertainty_aware": averages(median + uncertainty_weight * (upper - median)).ravel(),
            "persistence": averages(persistence).ravel(),
        })
        by_issue = candidates.groupby(issue_key, sort=True)
        oracle = candidates.loc[by_issue.oracle.idxmin()].set_index(issue_key).observed
        reference = candidates.loc[by_issue.persistence.idxmin()].set_index(issue_key).observed
        for name in ("oracle", "median", "uncertainty_aware", "persistence"):
            chosen = candidates.loc[by_issue[name].idxmin()].set_index(issue_key).observed
            results.append({
                "duration_hours": duration, "strategy": name, "samples": len(chosen),
                "eligible_city_issue_pairs": all_issues, "abstention": 1 - len(chosen) / all_issues,
                "candidate_scope": "same_city",
                "observed_mean_pm25": float(chosen.mean()), "oracle_regret": float((chosen - oracle).mean()),
                "reduction_vs_persistence": float((reference - chosen).mean()),
                "fraction_at_or_above_threshold": float(chosen.ge(threshold).mean()),
                "threshold_ug_m3": threshold,
            })
    return results


def day_block_bootstrap(temporal: pd.DataFrame, seed=42) -> list[dict]:
    rng = np.random.default_rng(seed)
    eligible = temporal.loc[temporal.q50.notna()].copy()
    eligible["day"] = eligible.timestamp.dt.tz_convert(IST).dt.date
    eligible["absolute_error_difference"] = (
        (eligible.actual - eligible.persistence).abs() - (eligible.actual - eligible.q50).abs()
    )
    results = []
    for lead, group in eligible.groupby("horizon_hours"):
        daily = group.groupby("day").absolute_error_difference.agg(["sum", "count"])
        blocks = len(daily)
        picks = rng.integers(0, blocks, size=(400, blocks))
        gain = daily["sum"].to_numpy()[picks].sum(axis=1) / daily["count"].to_numpy()[picks].sum(axis=1)
        lower, upper = np.quantile(gain, [.025, .975])
        results.append({"horizon_hours": int(lead), "days": blocks, "samples": len(group),
                        "mae_gain_low": float(lower), "mae_gain_high": float(upper)})
    return results


def replay_availability(history: pd.DataFrame, test: tuple, settings: dict) -> dict:
    """Count station issue slots independently of whether future truth exists."""
    start, stop = test
    timestamp = history.timestamp
    valid = history.pm25.notna()
    latest = timestamp.where(valid).groupby(history.station_id).ffill()
    age = (timestamp - latest).dt.total_seconds() / 3600
    counts = valid.groupby(history.station_id).transform(lambda group: group.rolling(24).sum())
    test_mask = timestamp.ge(start) & timestamp.lt(stop)
    can_forecast = age.le(settings["max_age_hours"]) & counts.ge(settings["min_recent_readings"])
    totals = pd.DataFrame({"month": timestamp[test_mask].dt.tz_convert(IST).dt.strftime("%Y-%m"),
                           "station_id": history.station_id[test_mask], "available": can_forecast[test_mask]})

    def tally(rows):
        return {"issue_slots": len(rows), "available_slots": int(rows.available.sum()),
                "availability": float(rows.available.mean())}

    return {**tally(totals), "mode": "observation_time_replay",
            "by_month": [{"month": month, **tally(group)} for month, group in totals.groupby("month")],
            "by_station": [{"station_id": key, **tally(group)} for key, group in totals.groupby("station_id")]}


def build_report(data: pd.DataFrame, settings: dict) -> dict:
    local = data.timestamp.dt.tz_convert(IST)
    data = data.assign(
        month=local.dt.strftime("%Y-%m"),
        season=np.select([local.dt.month.isin([11, 12, 1, 2]), local.dt.month.isin([6, 7, 8, 9])],
                         ["winter", "monsoon"], default="other"),
        severity=np.select([data.actual.lt(60), data.actual.lt(150)], ["<60", "60–149"], default="150+"),
        completeness_band=np.select([data.completeness_24h.ge(0.90), data.completeness_24h.ge(0.50)],
                                    ["90–100%", "50–89%"], default="<50%"),
    )
    temporal = data.loc[data.fold.eq("temporal") & data.scenario.eq("natural")]
    spatial = data.loc[data.fold.eq("spatial") & data.scenario.eq("natural")]
    matching = temporal.loc[temporal.station_id.isin(spatial.station_id)]
    simulation = data.loc[data.fold.eq("temporal") & data.scenario.ne("natural")]
    before = temporal.assign(q10=temporal.q10_raw, q90=temporal.q90_raw)
    return {
        "nominal_coverage": 0.8, "unit": "ug/m3", "validation_mode": "retrospective",
        "temporal": summarise(temporal, ["horizon_hours"]),
        "before_calibration": summarise(before, ["horizon_hours"]),
        "natural_staleness": summarise(temporal, ["horizon_hours", "age_hours"]),
        "synthetic_staleness": summarise(simulation, ["scenario", "injected_delay_hours", "horizon_hours"]),
        "ablation_unaugmented_stale_mae": [
            {"injected_delay_hours": int(age), "horizon_hours": int(lead),
             "without_augmentation": point_metrics(group.actual, group.unaugmented),
             "with_augmentation": point_metrics(group.actual, group.augmented_reference)}
            for (age, lead), group in simulation.loc[simulation.scenario.eq("delayed_arrival")]
            .groupby(["injected_delay_hours", "horizon_hours"])
        ],
        "unseen_stations": summarise(spatial, ["horizon_hours"]),
        "seen_on_spatial_stations": summarise(matching, ["horizon_hours"]),
        "unseen_by_station": summarise(spatial, ["station_id", "horizon_hours"]),
        "unseen_by_region": summarise(spatial, ["state", "horizon_hours"]),
        "spatial_coordinate_ablation": [
            {"horizon_hours": int(lead), "with_coordinates": point_metrics(group.actual, group.with_coordinates),
             "without_coordinates": point_metrics(group.actual, group.without_coordinates)}
            for lead, group in spatial.groupby("horizon_hours")
        ],
        "by_station": summarise(temporal, ["station_id", "horizon_hours"]),
        "by_city": summarise(temporal, ["city", "horizon_hours"]),
        "by_state": summarise(temporal, ["state", "horizon_hours"]),
        "by_month": summarise(temporal, ["month", "horizon_hours"]),
        "by_season": summarise(temporal, ["season", "horizon_hours"]),
        "by_severity": summarise(temporal, ["severity", "horizon_hours"]),
        "by_completeness": summarise(temporal, ["completeness_band", "horizon_hours"]),
        "day_block_mae_gain_intervals": day_block_bootstrap(temporal),
        "scheduling": activity_backtest(temporal, threshold=settings.get("high_pm25_threshold", 150),
                                       uncertainty_weight=settings.get("uncertainty_weight", 0.5)),
    }


def evaluate_saved(settings: dict) -> dict:
    folder = Path(settings["artifact_dir"])
    predictions = read_table(folder / settings.get("scored", "test_predictions.parquet"))
    report = build_report(predictions, settings)
    if settings.get("history"):
        provenance = read_table(settings["history"])
        if "pm25_source" in provenance:
            real = predictions.loc[predictions.fold.eq("temporal") & predictions.scenario.eq("natural")]
            merged = real.merge(provenance[["station_id", "timestamp", "pm25_source"]].rename(
                columns={"timestamp": "valid_at"},
            ), on=["station_id", "valid_at"], validate="many_to_one")
            report["by_target_source"] = summarise(merged, ["pm25_source", "horizon_hours"])
    availability = folder / "replay_availability.json"
    if availability.exists():
        report["all_test_issue_availability"] = json.loads(availability.read_text(encoding="utf-8"))
    save_json(folder / "evaluation.json", report)
    save_table(folder / "metrics_by_horizon.csv", pd.DataFrame(report["temporal"]))
    return report