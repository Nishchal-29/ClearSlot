"""Versioned training, temporal selection and an independent city/station holdout."""

from hashlib import sha256
from pathlib import Path
import json
import logging
import sys
from time import perf_counter

import numpy as np
import pandas as pd
import sklearn
from threadpoolctl import threadpool_limits

from .config import read_table, save_json, save_table
from .dataset import history_from
from .evaluation import evaluate_saved, point_metrics, replay_availability
from .features import (
    COORDINATES, FEATURES, HORIZONS, METEO_FEATURES, PM10_FEATURES, POLLUTION_FEATURES,
    RELIABILITY, chronological_partitions, expand_leads, station_origins, supported,
)
from .models import (
    BUNDLE_VERSION, QUANTILES, apply_calibration, baseline_points, calibrate, fit_quantile,
    fit_ridge, forecast_point, raw_quantiles, save_bundle, select_blend,
)

LOG = logging.getLogger(__name__)


def station_metadata(history: pd.DataFrame, path: str | None) -> pd.DataFrame:
    meta = history.groupby("station_id")[["latitude", "longitude"]].first().reset_index()
    if path:
        catalogue = read_table(path)
        names = catalogue[["station_id", "city_name", "state_name"]].rename(
            columns={"city_name": "city", "state_name": "state"},
        )
        meta = meta.merge(names, on="station_id", how="left", validate="one_to_one")
    else:
        meta["city"] = "Unknown"
        meta["state"] = "Unknown"
    return meta.fillna({"city": "Unknown", "state": "Unknown"})


def spatial_holdout(meta: pd.DataFrame, fraction: float, seed: int) -> list[str]:
    """Hold out entire cities first; use station holdout if city labels are unavailable."""
    if len(meta) < 3:
        return []
    limit = min(len(meta) - 2, max(1, round(len(meta) * fraction)))
    rng = np.random.default_rng(seed)
    selected = []
    cities = meta.loc[meta.city.ne("Unknown")].groupby(["state", "city"]).station_id.agg(list)
    candidates = sorted(cities.tolist(), key=lambda rows: (-len(rows), rows))
    for stations in candidates:
        if len(stations) <= limit - len(selected):
            selected.extend(stations)
    remaining = sorted(set(meta.station_id) - set(selected))
    selected.extend(rng.choice(remaining, limit - len(selected), replace=False).tolist())
    return sorted(selected)


def cached_origins(history: pd.DataFrame, boundaries: dict, settings: dict, destination: Path) -> pd.DataFrame:
    location = Path(settings["history"])
    stamp = location.stat()
    source = Path(__file__).with_name("features.py").read_bytes()
    key = sha256(source + json.dumps([
        str(location.resolve()), stamp.st_size, stamp.st_mtime_ns, settings["split"],
        settings["seed"], settings["augmentation_ratio"],
    ]).encode()).hexdigest()[:16]
    path = destination / f"origins-{key}.parquet"
    if path.exists():
        LOG.info("feature_cache path=%s", path)
        return read_table(path)
    rows = station_origins(history, boundaries, seed=settings["seed"],
                           augmentation_ratio=settings["augmentation_ratio"], augment_test=True)
    save_table(path, rows)
    return rows


def train_fold(origins: pd.DataFrame, meta: pd.DataFrame, settings: dict, *, full: bool):
    started = perf_counter()
    usable = origins.loc[supported(origins, settings)]
    pool = usable.loc[usable.split.eq("train")]
    training = pool.sample(
        n=min(len(pool), settings["max_train_issues"]), random_state=settings["seed"],
    )
    train = expand_leads(training, labels=True)
    validation = expand_leads(usable.loc[usable.split.eq("validation")], labels=True)
    calibration = expand_leads(usable.loc[usable.split.eq("calibration")], labels=True)
    for name, sample in (("train", train), ("validation", validation), ("calibration", calibration)):
        if sample.groupby("horizon_hours").size().reindex(HORIZONS, fill_value=0).min() < 20:
            raise ValueError(f"Need at least 20 {name} labels for each lead")
    columns = [name for name in FEATURES if name not in METEO_FEATURES]
    trials = [
        ("residual", columns, True, True, {}),
        ("direct", columns, False, True, {}),
        ("no_coordinates", [name for name in columns if name not in COORDINATES], True, True, {}),
    ]
    if full:
        trials.extend([
            ("residual_compact", columns, True, True,
             {"max_leaf_nodes": max(15, settings["max_leaf_nodes"] // 2), "learning_rate": 0.12}),
            ("no_pm10", [name for name in columns if name not in PM10_FEATURES], True, True, {}),
            ("no_missingness", [name for name in columns if name not in RELIABILITY], True, True, {}),
            ("no_pollution_lags", [name for name in columns if name not in POLLUTION_FEATURES[1:]
                                  and name != "seasonal_persistence"], True, True, {}),
            ("no_augmentation", columns, True, False, {}),
        ])
        if settings.get("include_weather_experiment"):
            trials.append(("era5_retrospective", FEATURES, True, True, {}))
    results, best, plain, augmented_reference = [], None, None, None
    spatial_reference = {}
    with threadpool_limits(limits=settings["threads"]):
        ridge = fit_ridge(train, columns)
        for name, preds in baseline_points(validation, ridge, columns).items():
            results.append({"trial": name, **point_metrics(validation.actual, preds)})
        for name, subset, residual, augmented, changes in trials:
            clock = perf_counter()
            parameters = settings | changes
            if augmented:
                training_rows = train
            else:
                natural = pool.loc[pool.scenario.eq("natural")]
                natural = natural.sample(n=min(len(training), len(natural)), random_state=settings["seed"])
                training_rows = expand_leads(natural, labels=True)
            model = fit_quantile(training_rows, subset, parameters, residual=residual)
            forecast = forecast_point(model, validation, subset, residual)
            scores = point_metrics(validation.actual, forecast)
            results.append({
                "trial": name, "feature_count": len(subset), "training_samples": len(training_rows),
                "seconds": perf_counter() - clock, "residual": residual, "augmented": augmented,
                "max_leaf_nodes": parameters["max_leaf_nodes"], "learning_rate": parameters["learning_rate"],
                "iterations": parameters["iterations"], **scores,
            })
            LOG.info("trial=%s validation_mae=%.3f seconds=%.1f", name, scores["mae"], results[-1]["seconds"])
            if name == "no_augmentation":
                plain = model
            if name == "residual":
                augmented_reference = model
            if not full and name in ("residual", "no_coordinates"):
                spatial_reference[name] = (model, subset)
            if name in ("era5_retrospective", "no_augmentation", "no_missingness", "no_pollution_lags"):
                continue
            if best is None or scores["mae"] < best[0]:
                best = scores["mae"], name, subset, residual, model, forecast, parameters
        _, selected, subset, residual, median, forecast, parameters = best
        first = validation.horizon_hours.eq(1)
        short = fit_quantile(train.loc[train.horizon_hours.eq(1)], subset, parameters, residual=residual)
        short_prediction = forecast_point(short, validation.loc[first], subset, residual)
        short_score = point_metrics(validation.loc[first, "actual"], short_prediction)
        common = point_metrics(validation.loc[first, "actual"], forecast[first.to_numpy()])
        results.extend([{"trial": "conditioned_lead_1", **common},
                        {"trial": "specialized_lead_1", **short_score}])
        if short_score["mae"] < common["mae"]:
            forecast[first.to_numpy()] = short_prediction
        else:
            short = None
        blend = select_blend(validation, forecast)
        weights = validation.horizon_hours.map(blend).to_numpy()
        hybrid = forecast * weights + validation.persistence.to_numpy() * (1 - weights)
        results.append({"trial": "validation_selected_hybrid", **point_metrics(validation.actual, hybrid)})
        estimators = {"q50": median}
        for label in ("q10", "q90"):
            estimators[label] = fit_quantile(train, subset, parameters, residual=residual,
                                            quantile=QUANTILES[label])
    bundle = {
        "version": BUNDLE_VERSION, "model_version": settings["model_version"], "selected_trial": selected,
        "features": subset, "models": estimators, "short_model": short, "residual": residual,
        "blend": blend, "ridge": ridge, "ridge_features": columns, "unaugmented": plain,
        "augmented_reference": augmented_reference if full else None,
        "spatial_reference": spatial_reference,
        "threads": settings["threads"],
        "versions": {"scikit-learn": sklearn.__version__, "numpy": np.__version__, "pandas": pd.__version__},
        "stations": meta.set_index("station_id").to_dict(orient="index"),
        "settings": {key: settings[key] for key in ("max_age_hours", "min_recent_readings",
                                                     "near_km", "max_distance_km", "seed")},
        "hyperparameters": {key: parameters[key] for key in (
            "iterations", "max_leaf_nodes", "learning_rate", "min_samples_leaf", "augmentation_ratio",
        )},
        "weather_mode": "excluded_from_production",
        "split_examples": {name: len(frame) for name, frame in (
            ("train_sampled", train), ("validation", validation), ("calibration", calibration),
        )},
    }
    raw, crossing = raw_quantiles(calibration, bundle)
    bundle["calibration"] = calibrate(calibration, raw)
    bundle["calibration_preorder_crossing"] = crossing
    bundle["elapsed_seconds"] = perf_counter() - started
    return bundle, pd.DataFrame(results)


def score_fold(origins: pd.DataFrame, bundle: dict, fold: str) -> tuple[pd.DataFrame, float]:
    retained = [
        "station_id", "timestamp", "horizon_hours", "valid_at", "scenario", "scenario_seed",
        "injected_delay_hours", "actual", "age_hours", "completeness_24h",
    ]
    predictions = []
    total_crossings = 0.0
    total_scored = 0
    for _, batch in origins.groupby(["scenario", "injected_delay_hours"]):
        rows = expand_leads(batch, labels=True)
        output = rows[retained].copy()
        keys = ["q10", "q50", "q90", "q10_raw", "q90_raw", "persistence", "seasonal_persistence",
                "rolling_mean", "ridge", "unaugmented", "augmented_reference", "with_coordinates",
                "without_coordinates"]
        output[keys] = np.nan
        eligible = rows.loc[supported(rows, bundle["settings"])]
        if not eligible.empty:
            raw, crossing = raw_quantiles(eligible, bundle)
            total_crossings += crossing * len(eligible)
            total_scored += len(eligible)
            corrected = apply_calibration(eligible, raw, bundle["calibration"])
            output.loc[eligible.index, ["q10", "q50", "q90"]] = corrected
            output.loc[eligible.index, ["q10_raw", "q90_raw"]] = raw[:, [0, 2]]
            with threadpool_limits(limits=bundle["threads"]):
                estimates = baseline_points(eligible, bundle["ridge"], bundle["ridge_features"])
                for key, values in estimates.items():
                    output.loc[eligible.index, key] = values
                if bundle["unaugmented"] is not None:
                    output.loc[eligible.index, "unaugmented"] = forecast_point(
                        bundle["unaugmented"], eligible, bundle["ridge_features"], True,
                    )
                    output.loc[eligible.index, "augmented_reference"] = forecast_point(
                        bundle["augmented_reference"], eligible, bundle["ridge_features"], True,
                    )
                for key, trial in (("with_coordinates", "residual"), ("without_coordinates", "no_coordinates")):
                    if trial in bundle["spatial_reference"]:
                        model, names = bundle["spatial_reference"][trial]
                        output.loc[eligible.index, key] = forecast_point(model, eligible, names, True)
        predictions.append(output)
    scored = pd.concat(predictions, ignore_index=True)
    scored["fold"] = fold
    return scored, total_crossings / total_scored if total_scored else 0.0


def train(settings: dict) -> dict:
    started = perf_counter()
    output = Path(settings["output"])
    history = history_from(settings["history"])
    metadata = station_metadata(history, settings.get("metadata"))
    boundaries = chronological_partitions(history.timestamp, settings["split"])
    origins = cached_origins(history, boundaries, settings, output)
    LOG.info("prepared station_hours=%d issue_rows=%d", len(history), len(origins))
    main, experiments = train_fold(origins, metadata, settings, full=True)
    test = origins.loc[origins.split.eq("test")]
    temporal, temporal_crossing = score_fold(test, main, "temporal")
    folds = [temporal]
    holdout = spatial_holdout(metadata, settings["holdout_station_fraction"], settings["seed"])
    if holdout and settings.get("include_spatial", True):
        LOG.info("spatial_holdout stations=%s", ",".join(holdout))
        training_origins = origins.loc[~origins.station_id.isin(holdout)]
        train_meta = metadata.loc[~metadata.station_id.isin(holdout)]
        spatial, spatial_experiments = train_fold(training_origins, train_meta, settings, full=False)
        spatial_scores, spatial_crossing = score_fold(
            test.loc[test.station_id.isin(holdout) & test.scenario.eq("natural")], spatial, "spatial",
        )
        folds.append(spatial_scores)
        experiments = pd.concat([experiments.assign(fold="temporal"),
                                 spatial_experiments.assign(fold="spatial")], ignore_index=True)
        spatial["ridge"] = spatial["unaugmented"] = None
        spatial["spatial_reference"] = {}
        spatial["test_preorder_crossing"] = spatial_crossing
        save_bundle(output / "spatial_holdout.joblib", spatial)
    else:
        holdout = []
    scored = pd.concat(folds, ignore_index=True).merge(
        metadata[["station_id", "city", "state"]], on="station_id", validate="many_to_one",
    )
    save_table(output / "test_predictions.parquet", scored)
    save_table(output / "experiment_results.csv", experiments)
    save_json(output / "replay_availability.json", replay_availability(history, boundaries["test"], settings))
    report = evaluate_saved({"artifact_dir": output})
    main["test_preorder_crossing"] = temporal_crossing
    main["partitions"] = {key: [item.isoformat() for item in value] for key, value in boundaries.items()}
    main["evaluation_summary"] = report["temporal"]
    main["ridge"] = main["unaugmented"] = main["augmented_reference"] = None
    save_bundle(output / "forecast.joblib", main)
    save_json(output / "calibration.json", main["calibration"])
    save_json(output / "feature_schema.json", {
        "feature_order": main["features"], "excluded_weather": METEO_FEATURES,
        "input_required": ["station_id", "timestamp", "latitude", "longitude", "pm25"],
        "input_optional": ["pm10", "available_at", "weather_at"],
        "feature_dtype": "float32", "concentration_unit": "ug/m3",
        "feature_units": {name: "hours" if name.endswith("_hours") else
                          "degrees" if name in COORDINATES else
                          "ug/m3" if name.startswith("pm25_") or name in POLLUTION_FEATURES or
                          name in ("seasonal_persistence", "pm10_current", "pm10_lag_1h") else
                          "unitless" for name in main["features"]},
    })
    manifest = {key: main[key] for key in (
        "model_version", "version", "versions", "selected_trial", "residual", "blend", "weather_mode",
        "partitions", "elapsed_seconds", "hyperparameters", "split_examples", "settings", "stations",
        "calibration_preorder_crossing", "test_preorder_crossing",
    )}
    manifest.update(
        feature_count=len(main["features"]), spatial_holdout_stations=holdout,
        spatial_training_stations=sorted(set(metadata.station_id) - set(holdout)) if holdout else [],
        horizons=HORIZONS.tolist(), nominal_coverage=0.8, station_hours=len(history),
        pm25_valid=int(history.pm25.notna().sum()), pm25_completeness=float(history.pm25.notna().mean()),
        first_observed_at=history.loc[history.pm25.notna(), "timestamp"].min().isoformat(),
        last_observed_at=history.loc[history.pm25.notna(), "timestamp"].max().isoformat(),
        model_bytes=(output / "forecast.joblib").stat().st_size, specialized_lead_1=main["short_model"] is not None,
        total_run_seconds=perf_counter() - started, cpu_threads=settings["threads"],
        peak_resident_memory_mib=peak_memory(),
    )
    save_json(output / "model_metadata.json", manifest)
    return manifest


def peak_memory() -> float | None:
    """Return the process high-water mark where the platform makes it available."""
    if sys.platform == "win32":
        try:
            import psutil
        except ImportError:
            return None
        return psutil.Process().memory_info().peak_wset / 1024**2
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024**2 if sys.platform == "darwin" else 1024)