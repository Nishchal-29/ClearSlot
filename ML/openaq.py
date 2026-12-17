"""Conservative late-period CPCB backfill using the public OpenAQ archive."""

from datetime import timedelta
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import unicodedata

import numpy as np
import pandas as pd
import requests

from ML.data import IST, clean_pollution, get, session

ARCHIVE = "https://openaq-data-archive.s3.amazonaws.com/records/csv.gz"


def name_key(value: str) -> str:
    site = str(value).split(",")[0]
    site = re.split(r"\s+-\s+", site)[0]
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKC", site).casefold())


def openaq_catalogue(settings: dict, metadata: Path):
    path = metadata / "openaq_location_catalogue.json"
    with session() as client:
        raw = get(client, settings["catalogue_url"], {}, path)
    locations = json.loads(raw)["results"]
    return [
        item for item in locations if (item.get("provider") or {}).get("name") == "CPCB"
        and item.get("coordinates") and not item.get("isMobile")
        and any(sensor["parameter"]["name"] == "pm25" for sensor in item["sensors"])
    ], sha256(raw).hexdigest()


def hourly_archive(client, location_id: int, days: list, cache: Path):
    parts = []
    provenance = []
    for day in days:
        stem = f"location-{location_id}-{day:%Y%m%d}.csv.gz"
        url = f"{ARCHIVE}/locationid={location_id}/year={day:%Y}/month={day:%m}/{stem}"
        path = cache / stem
        try:
            payload = get(client, url, {}, path)
        except requests.HTTPError as error:
            if error.response.status_code == 404:
                continue
            raise
        parts.append(pd.read_csv(BytesIO(payload), compression="gzip"))
        provenance.append(path.as_posix())
    if not parts:
        return pd.DataFrame(columns=["pm25", "pm10"]), provenance
    return clean_archive_rows(pd.concat(parts, ignore_index=True), location_id), provenance


def clean_archive_rows(rows: pd.DataFrame, location_id: int) -> pd.DataFrame:
    rows = rows.loc[rows.parameter.isin(["pm25", "pm10"]) & rows.location_id.eq(location_id)].copy()
    local = pd.to_datetime(rows.datetime, utc=True, format="mixed").dt.tz_convert(IST)
    hours = local.eq(local.dt.floor("h"))
    rows = rows.loc[hours]
    canonical = pd.DataFrame({
        "station_id": str(location_id), "parameter_name": rows.parameter.map({"pm25": "PM2.5", "pm10": "PM10"}),
        "unit": rows.units, "collected_at": local.loc[hours].dt.tz_localize(None), "value": rows.value,
    })
    return clean_pollution(canonical, "cpcb_caaqm")


def backfill_cpcb(station, data: pd.DataFrame, settings: dict, locations: list[dict], distance):
    """Use matched CPCB values at exact station hours, filling only after XKDR ends."""
    audit = {"station_id": station.station_id, "added_pm25": 0, "added_pm10": 0}
    if station.source != "cpcb_caaqm":
        return data, audit | {"status": "not_cpcb"}
    last = data.pm25.last_valid_index()
    if last is None or data.index[-1] <= last + pd.Timedelta(hours=24):
        return data, audit | {"status": "no_late_gap"}
    candidates = []
    for item in locations:
        if name_key(item["name"]) != name_key(station.station_name):
            continue
        km = float(distance(station.latitude, station.longitude, item["coordinates"]["latitude"],
                            item["coordinates"]["longitude"]))
        if km <= settings["matching_km"]:
            candidates.append((km, item["id"]))
    if not candidates:
        return data, audit | {"status": "no_verified_name_coordinate_match"}
    local_end = last.tz_convert(IST).date()
    overlap = [local_end - timedelta(days=i) for i in range(settings["overlap_days"] - 1, -1, -1)]
    days = pd.date_range(local_end + timedelta(days=1), data.index[-1].tz_convert(IST).date()).date.tolist()
    cache = Path(settings["cache"])
    failures = []
    with session() as client:
        for km, location in sorted(candidates)[:3]:
            interval, overlap_files = hourly_archive(client, location, overlap, cache)
            paired = data[["pm25"]].join(interval[["pm25"]].rename(columns={"pm25": "archive"})).dropna()
            corr = (paired.pm25.corr(paired.archive)
                    if len(paired) >= 2 and paired.pm25.nunique() > 1 and paired.archive.nunique() > 1 else np.nan)
            relative = ((paired.pm25 - paired.archive).abs() / paired.pm25.clip(lower=20)).median()
            check = {
                "location_id": location, "distance_km": km, "overlap_hours": len(paired),
                "overlap_correlation": float(corr) if np.isfinite(corr) else None,
                "overlap_median_relative_error": float(relative) if np.isfinite(relative) else None,
            }
            if (len(paired) < settings["minimum_overlap"] or not np.isfinite(corr)
                    or corr < settings["minimum_correlation"] or relative > settings["maximum_median_relative_error"]):
                failures.append(check)
                continue
            recovered, daily_files = hourly_archive(client, location, days, cache)
            if recovered.empty:
                failures.append(check | {"reason": "no late-period archive files"})
                continue
            recovered = recovered.reindex(data.index).where(data.index.to_series().gt(last), np.nan)
            paired_pm10 = data[["pm10"]].join(
                interval[["pm10"]].rename(columns={"pm10": "archive"}),
            ).dropna()
            pm10_corr = (paired_pm10.pm10.corr(paired_pm10.archive) if len(paired_pm10) >= 2
                         and paired_pm10.pm10.nunique() > 1 and paired_pm10.archive.nunique() > 1 else np.nan)
            pm10_relative = ((paired_pm10.pm10 - paired_pm10.archive).abs()
                             / paired_pm10.pm10.clip(lower=20)).median()
            if (len(paired_pm10) < settings["minimum_overlap"] or not np.isfinite(pm10_corr)
                    or pm10_corr < settings["minimum_correlation"]
                    or pm10_relative > settings["maximum_median_relative_error"]):
                recovered["pm10"] = np.nan
            combined = data.combine_first(recovered)
            audit.update({f"added_{pollutant}": int((data[pollutant].isna() & combined[pollutant].notna()).sum())
                          for pollutant in ("pm25", "pm10")})
            return combined, audit | check | {"status": "reconciled", "archive_files": overlap_files + daily_files}
    return data, audit | {"status": "overlap_check_failed", "candidate_checks": failures}