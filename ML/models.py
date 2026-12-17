"""CPU quantile regressors, short-horizon blending and chronological calibration."""

from io import BytesIO
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from ML.data import write_bytes
from .features import FEATURES, HORIZONS

QUANTILES = {"q10": 0.10, "q50": 0.50, "q90": 0.90}
BUNDLE_VERSION = 2


def matrix(rows: pd.DataFrame, columns: list[str]) -> np.ndarray:
    return rows[columns].to_numpy(dtype=np.float32)


def fit_quantile(rows: pd.DataFrame, columns: list[str], parameters: dict, *,
                 residual: bool, quantile: float = 0.5):
    target = rows.actual.to_numpy(dtype=np.float32)
    if residual:
        target = target - rows.persistence.to_numpy(dtype=np.float32)
    model = HistGradientBoostingRegressor(
        loss="quantile", quantile=quantile, early_stopping=False,
        max_iter=parameters["iterations"], learning_rate=parameters["learning_rate"],
        max_leaf_nodes=parameters["max_leaf_nodes"], min_samples_leaf=parameters["min_samples_leaf"],
        l2_regularization=1.0, random_state=parameters["seed"],
    )
    with threadpool_limits(limits=parameters["threads"]):
        return model.fit(matrix(rows, columns), target)


def forecast_point(model, rows: pd.DataFrame, columns: list[str], residual: bool) -> np.ndarray:
    estimate = model.predict(matrix(rows, columns))
    if residual:
        estimate += rows.persistence.to_numpy()
    return np.maximum(0, estimate)


def fit_ridge(rows: pd.DataFrame, columns: list[str]):
    pipeline = make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True),
                             StandardScaler(), Ridge(alpha=10))
    return pipeline.fit(matrix(rows, columns), rows.actual)


def baseline_points(rows: pd.DataFrame, ridge, ridge_columns: list[str]) -> dict:
    return {
        "persistence": rows.persistence.to_numpy(),
        "seasonal_persistence": rows.seasonal_persistence.to_numpy(),
        "rolling_mean": rows.pm25_mean_6h.fillna(rows.persistence).to_numpy(),
        "ridge": np.maximum(0, ridge.predict(matrix(rows, ridge_columns))),
    }


def select_blend(validation: pd.DataFrame, learned: np.ndarray) -> dict[int, float]:
    """Choose the median's learned weight at each lead using validation MAE."""
    result = {}
    persistence, actual = validation.persistence.to_numpy(), validation.actual.to_numpy()
    leads = validation.horizon_hours.to_numpy()
    for lead in HORIZONS:
        mask = leads == lead
        if not mask.any():
            raise ValueError(f"No validation labels at lead {lead}")
        trials = np.linspace(0, 1, 5)
        errors = [np.abs((1 - w) * persistence[mask] + w * learned[mask] - actual[mask]).mean()
                  for w in trials]
        result[int(lead)] = float(trials[np.argmin(errors)])
    return result


def raw_quantiles(rows: pd.DataFrame, bundle: dict) -> tuple[np.ndarray, float]:
    inputs = matrix(rows, bundle["features"])
    with threadpool_limits(limits=bundle["threads"]):
        predictions = np.column_stack(
            [bundle["models"][name].predict(inputs) for name in QUANTILES],
        ).astype(np.float64, copy=False)
    persistence = rows.persistence.to_numpy()
    if bundle["residual"]:
        predictions += persistence[:, None]
    if bundle["short_model"] is not None:
        short = rows.horizon_hours.eq(1).to_numpy()
        if short.any():
            with threadpool_limits(limits=bundle["threads"]):
                predictions[short, 1] = forecast_point(
                    bundle["short_model"], rows.loc[short], bundle["features"], bundle["residual"],
                )
    weight = rows.horizon_hours.map(bundle["blend"]).to_numpy()
    predictions[:, 1] = np.maximum(0, predictions[:, 1]) * weight + persistence * (1 - weight)
    crossing = (predictions[:, 0] > predictions[:, 1]) | (predictions[:, 2] < predictions[:, 1])
    predictions = order_quantiles(predictions)
    return predictions, float(crossing.mean())


def order_quantiles(values: np.ndarray) -> np.ndarray:
    values = np.maximum(0, values)
    values[:, 0] = np.minimum(values[:, 0], values[:, 1])
    values[:, 2] = np.maximum(values[:, 2], values[:, 1])
    return values


def age_bucket(age: pd.Series) -> pd.Series:
    return pd.Series(np.select([age.eq(0), age.le(3), age.le(6)],
                               ["fresh", "1–3h", "4–6h"], default="over_6h"), index=age.index)


def calibrate(rows: pd.DataFrame, raw: np.ndarray, min_group: int = 160) -> dict:
    """Estimate signed tail offsets on the calibration split with pooled fallback."""
    data = pd.DataFrame({
        "hold": rows.horizon_hours.to_numpy(), "age": age_bucket(rows.age_hours).to_numpy(),
        "lower_score": raw[:, 0] - rows.actual.to_numpy(), "upper_score": rows.actual.to_numpy() - raw[:, 2],
    })

    def entry(group):
        size = len(group)
        rank = min(size, int(np.ceil((size + 1) * 0.90))) - 1
        scores = group[["lower_score", "upper_score"]].to_numpy()
        offset = np.partition(scores, rank, axis=0)[rank]
        return {"lower": float(offset[0]), "upper": float(offset[1]), "samples": size}

    calibration = {"pooled": entry(data), "leads": {}, "groups": {}, "min_group": min_group}
    for lead, group in data.groupby("hold"):
        calibration["leads"][str(lead)] = entry(group)
        calibration["groups"][str(lead)] = {
            key: entry(subset) for key, subset in group.groupby("age") if len(subset) >= min_group
        }
    return calibration


def apply_calibration(rows: pd.DataFrame, raw: np.ndarray, calibration: dict) -> np.ndarray:
    adjusted = raw.copy()
    keys = pd.DataFrame({"lead": rows.horizon_hours, "age": age_bucket(rows.age_hours)})
    for (lead, age), locations in keys.groupby(["lead", "age"]).indices.items():
        by_lead = calibration["leads"].get(str(lead), calibration["pooled"])
        local = calibration["groups"].get(str(lead), {}).get(age, by_lead)
        adjusted[locations, 0] -= local["lower"]
        adjusted[locations, 2] += local["upper"]
    return order_quantiles(adjusted)


def save_bundle(path: str | Path, bundle: dict) -> None:
    output = BytesIO()
    joblib.dump(bundle, output, compress=3)
    write_bytes(path, output.getvalue())


def load_bundle(path: str | Path) -> dict:
    bundle = joblib.load(path)
    if bundle.get("version") != BUNDLE_VERSION:
        raise ValueError("This command expects a V2 bundle")
    if bundle["versions"]["scikit-learn"] != sklearn.__version__:
        raise ValueError(f"Install scikit-learn {bundle['versions']['scikit-learn']} for this bundle")
    columns = bundle["features"]
    if not columns or columns != [item for item in FEATURES if item in columns]:
        raise ValueError("The V2 bundle feature schema differs from this implementation")
    if set(bundle["models"]) != set(QUANTILES) or not bundle["stations"]:
        raise ValueError("The V2 bundle is missing estimators or geographical reference stations")
    return bundle