"""Download and align hourly station concentrations and gridded weather."""

from datetime import timedelta
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unicodedata

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

IST = "Asia/Kolkata"
XKDR = "https://airquality.xkdr.org/v1"
# Public credential published by XKDR for their 2024 demo.
DEMO_KEY = "aqi_demo_wbf92Qx21zX-Wa_Tg8Dx1nXe"
ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
POLLUTANTS = {"PM2.5": "pm25", "PM10": "pm10"}
WEATHER = (
    "temperature_2m", "relative_humidity_2m", "wind_speed_10m",
    "wind_direction_10m", "precipitation", "surface_pressure",
)
TARGET_UNITS = {
    "pm25": "µg/m³", "temperature_2m": "°C", "relative_humidity_2m": "%",
    "wind_speed_10m": "km/h", "precipitation": "mm",
}
OBSERVATIONS = [*POLLUTANTS.values(), *WEATHER]
BOUNDS = {
    "pm25": (0, None), "pm10": (0, None), "relative_humidity_2m": (0, 100),
    "wind_speed_10m": (0, None), "wind_direction_10m": (0, 360),
    "precipitation": (0, None), "surface_pressure": (0, None),
}
HISTORY = ["station_id", "timestamp", "latitude", "longitude", "weather_at", *OBSERVATIONS]


def write_bytes(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        temp_path = Path(temporary.name)
        temporary.write(content)
    try:
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def session():
    client = requests.Session()
    retry = Retry(total=3, backoff_factor=1, status_forcelist=(429, 500, 502, 503, 504))
    client.mount("https://", HTTPAdapter(max_retries=retry))
    return client


def get(client, url, params, cache=None, *, xkdr=False):
    if cache is not None and cache.exists():
        return cache.read_bytes()
    headers = {"Authorization": f"Bearer {os.getenv('XKDR_API_KEY') or DEMO_KEY}"} if xkdr else {}
    response = client.get(url, params=params, headers=headers, timeout=(15, 90))
    response.raise_for_status()
    if response.headers.get("X-Truncated", "").lower() == "true":
        raise ValueError("XKDR truncated the measurements response")
    if cache is not None:
        write_bytes(cache, response.content)
    return response.content


def stations(client, city=None, ids=None):
    params = {"format": "csv"}
    if city:
        params["city"] = city
    frame = pd.read_csv(BytesIO(get(client, f"{XKDR}/stations", params, xkdr=True)))
    if ids:
        missing = set(ids) - set(frame.station_id)
        if missing:
            raise ValueError(f"Station IDs absent from XKDR station catalogue: {sorted(missing)}")
        frame = frame.set_index("station_id").loc[list(dict.fromkeys(ids))].reset_index()
        if frame[["latitude", "longitude"]].isna().any().any():
            raise ValueError("All selected stations must have coordinates in the XKDR catalogue")
    return frame


def clean_values(values, variable):
    numeric = pd.to_numeric(values, errors="coerce").replace([np.inf, -np.inf], np.nan)
    low, high = BOUNDS.get(variable, (None, None))
    if low is not None:
        numeric = numeric.where(numeric >= low)
    if high is not None:
        numeric = numeric.where(numeric <= high)
    return numeric


def clean_pollution(raw, source, *, audit=None):
    expected = {"station_id", "collected_at", "parameter_name", "unit", "value"}
    if not expected.issubset(raw.columns):
        raise ValueError(f"Unexpected XKDR columns: {list(raw.columns)}")
    raw = raw.loc[raw.parameter_name.isin(POLLUTANTS)].copy()
    timezone = {"cpcb_caaqm": IST, "us_embassy": "UTC"}[source]
    raw["timestamp"] = (
        pd.to_datetime(raw.collected_at, errors="coerce", format="mixed")
        .dt.tz_localize(timezone).dt.tz_convert("UTC")
    )
    # Both source schedules land on an Indian local clock hour.
    local = raw.timestamp.dt.tz_convert(IST)
    if audit is not None:
        audit["off_grid_rows"] = int((~local.eq(local.dt.floor("h"))).sum())
    raw = raw.loc[local.eq(local.dt.floor("h"))].copy()
    units = raw.unit.fillna("").map(lambda value: unicodedata.normalize("NFKC", value).lower())
    units = units.str.replace(r"\s+|\^", "", regex=True)
    units = units.replace({"μg/m3": "ug/m3"})
    factors = units.map({"ug/m3": 1.0, "mg/m3": 1000.0})
    if (~raw.unit.isna() & factors.isna()).any():
        unexpected = sorted(raw.loc[raw.unit.notna() & factors.isna(), "unit"].unique())
        raise ValueError(f"Unsupported particulate concentration units: {unexpected}")
    raw["value"] = clean_values(raw.value, "pm25") * factors
    if audit is not None:
        audit["invalid_rows"] = int(raw.value.isna().sum())
        valid = raw.loc[raw.value.notna()]
        audit["duplicate_valid_rows"] = int(valid.duplicated(["timestamp", "parameter_name"]).sum())
    # Median gives a deterministic answer when multiple valid readings share a timestamp.
    return raw.pivot_table(
        index="timestamp", columns="parameter_name", values="value", aggfunc="median",
    ).rename(columns=POLLUTANTS).reindex(columns=list(POLLUTANTS.values()))


def fetch_pollution(client, station, start, end, cache):
    chunks = []
    cursor = start
    while cursor <= end:
        last = min(end, cursor + timedelta(days=59))
        params = {
            "station": station.station_id, "parameter": list(POLLUTANTS),
            "source": station.source, "start": cursor.isoformat(), "end": last.isoformat(),
            "format": "csv", "agg": "raw",
        }
        path = cache / f"{station.station_id}-{cursor}-{last}-particulates.csv"
        payload = get(client, f"{XKDR}/measurements", params, path, xkdr=True)
        if payload.strip():
            chunks.append(pd.read_csv(BytesIO(payload)))
        cursor = last + timedelta(days=1)
    if not chunks:
        raise ValueError(f"XKDR returned no rows for {station.station_id}")
    return clean_pollution(pd.concat(chunks, ignore_index=True), station.source)


def fetch_weather(client, station, start, end, cache):
    params = {
        "latitude": station.latitude, "longitude": station.longitude,
        "start_date": start.date().isoformat(), "end_date": end.date().isoformat(),
        "hourly": ",".join(WEATHER), "timezone": "GMT", "models": "era5",
        "temperature_unit": "celsius", "wind_speed_unit": "kmh", "precipitation_unit": "mm",
    }
    path = cache / f"{station.station_id}-{params['start_date']}-{params['end_date']}-era5.json"
    payload = json.loads(get(client, ARCHIVE, params, path))
    hourly = pd.DataFrame(payload["hourly"]).rename(columns={"time": "weather_at"})
    hourly["weather_at"] = pd.to_datetime(hourly.weather_at, utc=True)
    return hourly.set_index("weather_at")[list(WEATHER)]


def download_history(ids, start, end, cache):
    """XKDR dates are interpreted as Indian calendar dates in the combined CSV."""
    if start > end:
        raise ValueError("Start date must be on or before end date")
    clock = pd.date_range(
        pd.Timestamp(start, tz=IST), pd.Timestamp(end, tz=IST) + pd.Timedelta(hours=23),
        freq="h",
    ).tz_convert("UTC")
    frames = []
    with session() as client:
        for station in stations(client, ids=ids).itertuples(index=False):
            print(f"Fetching {station.station_id} ({station.station_name})", flush=True)
            # AirNow's raw date filter uses UTC. Include the previous UTC date.
            raw_start = clock[0].date() if station.source == "us_embassy" else start
            raw_end = clock[-1].date() if station.source == "us_embassy" else end
            pollution = fetch_pollution(client, station, raw_start, raw_end, cache)
            frame = pollution.reindex(clock).rename_axis("timestamp").reset_index()
            if frame.pm25.count() == 0:
                raise ValueError(f"No valid PM2.5 labels for {station.station_id} in the requested dates")
            weather = fetch_weather(client, station, clock[0], clock[-1], cache)
            # CPCB/AirNow timestamps are at :30 UTC. Choose the prior UTC weather hour.
            frame["weather_at"] = frame.timestamp.dt.floor("h")
            frame = frame.join(weather, on="weather_at")
            frame["station_id"] = station.station_id
            frame["latitude"] = station.latitude
            frame["longitude"] = station.longitude
            frames.append(frame)
    return clean_history(pd.concat(frames, ignore_index=True))


def utc_column(values, name):
    # Contract for external CSVs requires a timezone suffix on every timestamp.
    strings = values.astype("string").str.strip()
    has_offset = strings.str.contains(r"(?:Z|[+-]\d{2}:?\d{2})$", case=False, na=False)
    parsed = pd.to_datetime(strings.where(has_offset), utc=True, errors="coerce", format="mixed")
    if (values.notna() & parsed.isna()).any():
        raise ValueError(f"{name} must use ISO 8601 timestamps with a timezone offset")
    return parsed


def clean_history(frame):
    """Validate the canonical CSV and restore each station's complete hourly grid."""
    required = set(HISTORY) - {"pm10"}
    if frame.empty or not required.issubset(frame.columns):
        raise ValueError(f"Empty history or missing columns: {sorted(required - set(frame.columns))}")
    frame = frame.reindex(columns=HISTORY).copy()
    frame["station_id"] = frame.station_id.astype("string").str.strip()
    frame["timestamp"] = utc_column(frame.timestamp, "timestamp")
    frame["weather_at"] = utc_column(frame.weather_at, "weather_at")
    local = frame.timestamp.dt.tz_convert(IST)
    if frame.station_id.fillna("").eq("").any() or not local.eq(local.dt.floor("h")).all():
        raise ValueError("Each row needs a station ID and a timestamp on an Indian local clock hour")
    if frame.duplicated(["station_id", "timestamp"]).any():
        raise ValueError("The canonical CSV requires one row per station and timestamp")
    has_weather_time = frame.weather_at.notna()
    expected_weather_at = frame.timestamp.dt.floor("h")
    if (has_weather_time & frame.weather_at.ne(expected_weather_at)).any():
        raise ValueError("weather_at must be the preceding UTC whole hour for its station timestamp")
    for column in OBSERVATIONS:
        frame[column] = clean_values(frame[column], column)
    if (frame.weather_at.isna() & frame[list(WEATHER)].notna().any(axis=1)).any():
        raise ValueError("Weather values require a weather_at timestamp")
    for column, limit in (("latitude", 90), ("longitude", 180)):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
        if not frame[column].between(-limit, limit).all():
            raise ValueError(f"Invalid station {column}")
    frames = []
    for station_id, rows in frame.groupby("station_id", sort=True):
        if (rows[["latitude", "longitude"]].nunique() != 1).any():
            raise ValueError(f"Station coordinates changed in the history for {station_id}")
        grid = pd.date_range(rows.timestamp.min(), rows.timestamp.max(), freq="h")
        hourly = rows.set_index("timestamp").reindex(grid).rename_axis("timestamp")
        hourly["station_id"] = station_id
        hourly["latitude"] = rows.latitude.iloc[0]
        hourly["longitude"] = rows.longitude.iloc[0]
        frames.append(hourly.reset_index())
    return pd.concat(frames, ignore_index=True)[HISTORY]
