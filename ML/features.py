"""Shared causal features and observation-outage simulation."""

import warnings

import numpy as np
import pandas as pd

from ML.data import IST, WEATHER

HORIZONS = np.arange(1, 7, dtype=np.int8)
LOOKBACK = 25
LAGS = (0, 1, 2, 3, 6, 12, 24)
METEO = [name for name in WEATHER if name != "wind_direction_10m"]
POLLUTION_FEATURES = [
    "persistence", "previous_day", *[f"pm25_lag_{lag}" for lag in LAGS],
    *[f"pm25_{stat}_{span}h" for span in (3, 6, 12, 24)
      for stat in ("mean", "median", "std", "min", "max")],
    "ewma_pm25", "pm25_change_1h", "pm25_change_3h", "pm25_change_6h",
]
RELIABILITY = ["age_hours", "missing_6h", "readings_24h", "completeness_24h"]
METEO_FEATURES = [*METEO, "wind_sin", "wind_cos", "weather_age_hours", "weather_missing"]
COORDINATES = ["latitude", "longitude"]
PM10_FEATURES = ["pm10_current", "pm10_lag_1h", "pm10_missing"]
ORIGIN_TIME = ["hour_sin", "hour_cos", "month_sin", "month_cos", "weekday", "winter"]
LEAD_FEATURES = ["horizon_hours", "valid_hour_sin", "valid_hour_cos", "seasonal_persistence"]
FEATURES = [
    *POLLUTION_FEATURES, *RELIABILITY, *METEO_FEATURES, *PM10_FEATURES,
    *COORDINATES, *ORIGIN_TIME, *LEAD_FEATURES,
]
SCENARIOS = ("random_gaps", "delayed_arrival", "missing_pm10", "missing_weather", "combined")
FUTURE = [f"actual_{h}" for h in HORIZONS]


def build_origins(rows: pd.DataFrame, positions: np.ndarray, *, outage=0, scenario="natural",
                  seed=42) -> pd.DataFrame:
    """Take the 25 slots through each issue, then mask and derive features from them."""
    rng = np.random.default_rng(seed)
    past = np.lib.stride_tricks.sliding_window_view(rows.pm25.to_numpy(dtype=float), LOOKBACK)
    pm = past[positions - LOOKBACK + 1].copy()
    pm10 = np.lib.stride_tricks.sliding_window_view(rows.pm10.to_numpy(dtype=float), 2)
    auxiliary = pm10[positions - 1].copy()
    if outage:
        pm[:, -outage:] = np.nan
        auxiliary[:, -min(2, outage):] = np.nan
    if scenario in ("random_gaps", "combined"):
        mask = rng.random(pm.shape) < 0.20
        if outage < LOOKBACK:
            mask[:, -(outage + 1)] = False
        pm[mask] = np.nan
    if scenario in ("missing_pm10", "combined"):
        auxiliary[:] = np.nan

    valid = np.isfinite(pm)
    column = np.arange(len(pm))
    index_from_right = np.argmax(valid[:, ::-1], axis=1)
    age = np.where(valid.any(axis=1), index_from_right, LOOKBACK).astype(float)
    latest = pm[column, LOOKBACK - 1 - index_from_right]
    result = {
        "persistence": latest,
        "previous_day": pm[:, 0],
        "age_hours": age,
        "missing_6h": (~valid[:, -6:]).sum(axis=1),
        "readings_24h": valid[:, -24:].sum(axis=1),
        "completeness_24h": valid[:, -24:].mean(axis=1),
        "pm10_current": auxiliary[:, 1],
        "pm10_lag_1h": auxiliary[:, 0],
        "pm10_missing": ~np.isfinite(auxiliary[:, 1]),
    }
    filled = pm.copy()
    for lag in (1, 2):
        filled[:, lag:] = np.where(
            np.isnan(filled[:, lag:]), pm[:, :-lag], filled[:, lag:],
        )
    for lag in LAGS:
        result[f"pm25_lag_{lag}"] = filled[:, -(lag + 1)]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for span in (3, 6, 12, 24):
            window = pm[:, -span:]
            for name, metric in (("mean", np.nanmean), ("median", np.nanmedian), ("std", np.nanstd),
                                 ("min", np.nanmin), ("max", np.nanmax)):
                result[f"pm25_{name}_{span}h"] = metric(window, axis=1)
    weights = 0.8 ** np.arange(LOOKBACK - 1, -1, -1)
    weight_sum = valid @ weights
    result["ewma_pm25"] = np.divide(
        np.nan_to_num(pm) @ weights, weight_sum, out=np.full(len(pm), np.nan), where=weight_sum > 0,
    )
    for lag in (1, 3, 6):
        result[f"pm25_change_{lag}h"] = filled[:, -1] - filled[:, -(lag + 1)]

    weather = rows[[*METEO, "wind_direction_10m"]].astype(np.float32).where(rows.weather_at.notna())
    weather = weather.ffill(limit=3).iloc[positions].reset_index(drop=True)
    clock = pd.DatetimeIndex(rows.timestamp.iloc[positions])
    weather_at = rows.weather_at.ffill(limit=3).iloc[positions]
    weather_age = (clock - pd.DatetimeIndex(weather_at)).total_seconds() / 3600
    if scenario in ("missing_weather", "combined"):
        weather[:] = np.nan
        weather_age = np.full(len(clock), np.nan)
    result.update({name: weather[name].to_numpy() for name in METEO})
    radians = np.deg2rad(weather.wind_direction_10m)
    result.update(wind_sin=np.sin(radians), wind_cos=np.cos(radians),
                  weather_age_hours=weather_age, weather_missing=weather.isna().sum(axis=1))
    result["latitude"] = rows.latitude.iloc[0]
    result["longitude"] = rows.longitude.iloc[0]
    local = clock.tz_convert(IST)
    result.update(
        hour_sin=np.sin(local.hour * 2 * np.pi / 24), hour_cos=np.cos(local.hour * 2 * np.pi / 24),
        month_sin=np.sin((local.month - 1) * 2 * np.pi / 12),
        month_cos=np.cos((local.month - 1) * 2 * np.pi / 12),
        weekday=local.dayofweek, winter=local.month.isin([11, 12, 1, 2]),
    )
    origin = pd.DataFrame(result, dtype=np.float32)
    origin["station_id"] = rows.station_id.iloc[0]
    origin["timestamp"] = clock
    origin["scenario"] = scenario
    origin["scenario_seed"] = seed
    origin["injected_delay_hours"] = outage
    for lead in HORIZONS:
        origin[f"day_ago_{lead}"] = pm[:, lead]
    return origin


def chronological_partitions(clock: pd.Series, fractions: list[float]) -> dict:
    if len(fractions) != 4 or min(fractions) <= 0 or not np.isclose(sum(fractions), 1):
        raise ValueError("Provide four positive chronological split fractions summing to 1")
    times = pd.DatetimeIndex(clock.unique()).sort_values()
    if len(times) < 24 * 7:
        raise ValueError("Provide at least seven days for the chronological experiment")
    edges = [times[0], *[times[int(len(times) * cut)] for cut in np.cumsum(fractions)[:-1]],
             times[-1] + pd.Timedelta(hours=1)]
    return dict(zip(("train", "validation", "calibration", "test"), zip(edges, edges[1:])))


def station_origins(history: pd.DataFrame, boundaries: dict, *, seed=42,
                    augmentation_ratio=0.0, augment_test=False) -> pd.DataFrame:
    """Build exact future labels independently of each scenario's masked context."""
    rng = np.random.default_rng(seed)
    records = []
    for _, rows in history.groupby("station_id", sort=True):
        rows = rows.reset_index(drop=True)
        pm = rows.pm25.to_numpy(dtype=float)
        for split, (start, stop) in boundaries.items():
            # Purge every origin whose +6 label could reach the next partition.
            chosen = np.flatnonzero(
                rows.timestamp.ge(start) & rows.timestamp.lt(stop - pd.Timedelta(hours=6)),
            )
            chosen = chosen[(chosen >= LOOKBACK - 1) & (chosen + 6 < len(rows))]
            chosen = chosen[np.isfinite(pm[chosen[:, None] + HORIZONS]).any(axis=1)]
            if not len(chosen):
                continue
            scenarios = [(chosen, 0, "natural")]
            if split in ("train", "calibration") and augmentation_ratio:
                count = min(len(chosen), int(len(chosen) * augmentation_ratio))
                candidates = rng.choice(chosen, count, replace=False)
                groups = [(age, "delayed_arrival") for age in HORIZONS]
                groups += [(2, "combined"), (0, "random_gaps"), (0, "missing_pm10"),
                           (0, "missing_weather")]
                for take, (age, scenario) in zip(np.array_split(candidates, len(groups)), groups):
                    scenarios.append((take, int(age), scenario))
            if split == "test" and augment_test:
                matched = chosen[np.isfinite(pm[chosen[:, None] - np.arange(10)]).all(axis=1)]
                matched = rng.choice(matched, min(len(matched), 180), replace=False)
                for age in (0, 1, 2, 3, 4, 5, 6, 9):
                    scenarios.append((matched, age, "delayed_arrival"))
                scenarios.extend((matched, 2 if label == "combined" else 0, label)
                                 for label in SCENARIOS if label != "delayed_arrival")
            for positions, age, scenario in scenarios:
                if not len(positions):
                    continue
                seeded = int(rng.integers(0, 2**31))
                feature_rows = build_origins(rows, positions, outage=age, scenario=scenario, seed=seeded)
                feature_rows[FUTURE] = pm[positions[:, None] + HORIZONS].astype(np.float32)
                feature_rows["split"] = split
                records.append(feature_rows)
    if not records:
        raise ValueError("No usable station issue times or observed future labels")
    return pd.concat(records, ignore_index=True)


def expand_leads(origins: pd.DataFrame, *, labels: bool, keep_missing=False) -> pd.DataFrame:
    sequence = []
    for lead in HORIZONS:
        columns = [column for column in origins if column not in FUTURE and not column.startswith("day_ago_")]
        frame = origins[columns].copy()
        frame["horizon_hours"] = lead
        frame["seasonal_persistence"] = origins[f"day_ago_{lead}"]
        frame["valid_at"] = frame.timestamp + pd.Timedelta(hours=int(lead))
        hour = frame.valid_at.dt.tz_convert(IST).dt.hour
        frame["valid_hour_sin"] = np.sin(hour * 2 * np.pi / 24).astype(np.float32)
        frame["valid_hour_cos"] = np.cos(hour * 2 * np.pi / 24).astype(np.float32)
        if labels:
            frame["actual"] = origins[f"actual_{lead}"]
            if not keep_missing:
                frame = frame.loc[frame.actual.notna()]
        sequence.append(frame)
    return pd.concat(sequence, ignore_index=True)


def supported(origins: pd.DataFrame, settings: dict) -> pd.Series:
    return (origins.age_hours <= settings["max_age_hours"]) & (
        origins.readings_24h >= settings["min_recent_readings"]
    ) & origins.persistence.notna()