"""Single or batch station forecasts with explicit applicability and abstention."""

import numpy as np
import pandas as pd

from ML.data import HISTORY, IST, WEATHER, clean_history, utc_column
from .dataset import distances_km
from .features import LOOKBACK, build_origins, expand_leads, supported
from .models import apply_calibration, raw_quantiles


def parse_issue(issue: str | pd.Timestamp) -> pd.Timestamp:
    timestamp = pd.Timestamp(issue)
    if pd.isna(timestamp) or timestamp.tzinfo is None:
        raise ValueError("Forecast issue time requires a timezone offset")
    local = timestamp.tz_convert(IST)
    if local != local.floor("h"):
        raise ValueError("Forecast issue time must fall on an Indian local clock hour")
    return timestamp.tz_convert("UTC")


def context_at(frame: pd.DataFrame, issue: pd.Timestamp, *, live: bool):
    rows = frame.copy()
    rows["timestamp"] = utc_column(rows.timestamp, "timestamp")
    rows = rows.loc[rows.timestamp.le(issue)].copy()
    if rows.empty:
        return rows, False
    availability = []
    for name in ("available_at", "ingested_at"):
        if name in rows:
            availability.append(utc_column(rows[name], name))
    known_at = (pd.concat(availability, axis=1).max(axis=1) if availability
                else rows.timestamp.where(rows.timestamp.isna()))
    unknown = rows.pm25.notna() & known_at.isna()
    blocked = known_at.gt(issue) | (known_at.isna() & live)
    rows.loc[blocked, ["pm25", "pm10"]] = np.nan
    if "weather_valid_at" in rows and "weather_at" not in rows:
        rows = rows.rename(columns={"weather_valid_at": "weather_at"})
    if "weather_issue_at" in rows:
        weather_issue = utc_column(rows.weather_issue_at, "weather_issue_at")
        future_weather = weather_issue.gt(issue) | weather_issue.gt(rows.timestamp)
        columns = [column for column in ("weather_at", *WEATHER) if column in rows]
        rows.loc[future_weather, columns] = None
    return clean_history(rows.reindex(columns=HISTORY)), bool(unknown.any())


def forecast_station(frame: pd.DataFrame, station_id: str, bundle: dict, issue: pd.Timestamp,
                     *, live: bool) -> dict:
    seen = station_id in bundle["stations"]
    result = {
        "station_id": station_id, "latitude": None, "longitude": None, "seen_during_training": seen,
        "status": "insufficient_data", "data_quality": {
            "last_pm25_at": None, "observation_age_hours": None, "input_completeness": 0,
            "geographical_applicability": "unknown", "nearest_training_station_km": None,
        }, "forecasts": [], "warnings": [],
    }
    quality, warnings = result["data_quality"], result["warnings"]
    if frame.empty:
        warnings.append("No history provided for this station")
        return result
    try:
        rows, unknown = context_at(frame, issue, live=live)
    except (TypeError, ValueError) as error:
        result["status"] = "invalid_input"
        warnings.append(str(error))
        return result
    if rows.empty:
        warnings.append("No hourly slots at or before forecast issue")
        return result
    latitude, longitude = map(float, rows.iloc[0][["latitude", "longitude"]])
    result.update(latitude=latitude, longitude=longitude)
    if seen:
        reference = bundle["stations"][station_id]
        if float(distances_km(latitude, longitude, reference["latitude"], reference["longitude"])) > 1:
            result["status"] = "invalid_input"
            warnings.append("Station coordinates are more than 1 km from its training catalogue entry")
            return result
    coords = np.asarray([(row["latitude"], row["longitude"]) for row in bundle["stations"].values()])
    local_distance = float(np.min(distances_km(latitude, longitude, *coords.T)))
    rules = bundle["settings"]
    quality["nearest_training_station_km"] = round(local_distance, 2)
    if local_distance <= rules["near_km"]:
        quality["geographical_applicability"] = "in_domain"
    elif local_distance <= rules["max_distance_km"]:
        quality["geographical_applicability"] = "near_coverage"
        warnings.append("Location is beyond the core training-station proximity threshold")
    else:
        quality["geographical_applicability"] = "outside_coverage"
        result["status"] = "unsupported_region"
        warnings.append("Location is outside the model's geographical applicability threshold")
        return result
    if not seen:
        warnings.append("Unseen station. Check the spatial holdout results for transfer accuracy")
    if unknown:
        warnings.append("Some arrival timestamps are missing; " +
                        ("live mode excluded those readings" if live else "replay uses their observed times"))
    last = rows.loc[rows.pm25.notna(), "timestamp"].max()
    clock = pd.date_range(issue - pd.Timedelta(hours=LOOKBACK - 1), issue, freq="h")
    observed = rows.set_index("timestamp").reindex(clock).rename_axis("timestamp")
    quality["input_completeness"] = float(observed.pm25.tail(24).notna().mean())
    if pd.isna(last):
        warnings.append("No eligible PM2.5 measurements by the forecast issue time")
        return result
    age = float((issue - last).total_seconds() / 3600)
    quality.update(last_pm25_at=last.isoformat(), observation_age_hours=age)
    if age > rules["max_age_hours"]:
        result["status"] = "stale"
        warnings.append("PM2.5 observation age exceeds the validated maximum")
        return result
    if rows.timestamp.min() > clock[0]:
        warnings.append(f"Provide hourly context reaching back at least {LOOKBACK - 1} hours")
        return result
    observed["station_id"], observed["latitude"], observed["longitude"] = station_id, latitude, longitude
    origin = build_origins(observed.reset_index(), np.asarray([LOOKBACK - 1]))
    if not supported(origin, rules).iloc[0]:
        warnings.append("Too few valid PM2.5 readings in the preceding 24 hours")
        return result
    forecasts = expand_leads(origin, labels=False)
    raw, _ = raw_quantiles(forecasts, bundle)
    quantiles = apply_calibration(forecasts, raw, bundle["calibration"])
    if not np.isfinite(quantiles).all():
        result["status"] = "prediction_failed"
        warnings.append("Model returned nonfinite predictions")
        return result
    for row, (lower, median, upper) in zip(forecasts.itertuples(), quantiles, strict=True):
        result["forecasts"].append({
            "horizon_hours": int(row.horizon_hours), "valid_at": row.valid_at.isoformat(),
            "pollutant": "pm25", "unit": "ug/m3", "q10": float(lower), "q50": float(median),
            "q90": float(upper),
        })
    result["status"] = "ok"
    return result


def predict(history: pd.DataFrame, bundle: dict, issue: str | pd.Timestamp,
            station_ids: list[str] | None = None, *, live=False) -> dict:
    """Generate JSON-safe output from normalized hourly station rows."""
    required = {"station_id", "timestamp", "latitude", "longitude", "pm25"}
    if not required.issubset(history):
        raise ValueError(f"Missing required history columns: {sorted(required - set(history.columns))}")
    timestamp = parse_issue(issue)
    grouped = {str(key): group for key, group in history.groupby("station_id", sort=True)}
    selected = list(dict.fromkeys(station_ids)) if station_ids else list(grouped)
    if not selected:
        raise ValueError("Provide at least one station")
    return {
        "model_version": bundle["model_version"], "forecast_issue_at": timestamp.isoformat(),
        "nominal_interval_coverage": 0.8, "input_mode": "live" if live else "historical_replay",
        "stations": [forecast_station(grouped.get(key, history.iloc[:0]), key, bundle, timestamp, live=live)
                     for key in selected],
    }


def predict_request(payload: dict, bundle: dict) -> dict:
    """Adapter for a JSON request. A future Lambda can supply a cached trusted bundle."""
    return predict(pd.DataFrame(payload["history"]), bundle, payload["forecast_issue_at"],
                   payload.get("stations"), live=payload.get("live", True))