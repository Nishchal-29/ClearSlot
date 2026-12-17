"""Provider discovery, audited cohort selection and canonical hourly datasets."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from ML.data import (
    HISTORY, IST, POLLUTANTS, WEATHER, XKDR, clean_history, clean_pollution, fetch_weather,
    get, session,
)
from .config import read_table, save_json, save_table

LOG = logging.getLogger(__name__)


def local_clock(start: date, end: date) -> pd.DatetimeIndex:
    if end < start:
        raise ValueError("Historical end date precedes start date")
    lo = pd.Timestamp(start, tz=IST)
    hi = pd.Timestamp(end, tz=IST) + pd.Timedelta(hours=23)
    return pd.date_range(lo, hi, freq="h").tz_convert("UTC")


def discover(settings: dict) -> pd.DataFrame:
    cache = Path(settings["metadata"]) / "station_catalogue.csv"
    with session() as client:
        body = get(client, f"{XKDR}/stations", {"format": "csv"}, cache, xkdr=True)
    return pd.read_csv(BytesIO(body), dtype={"station_id": "string"})


def distances_km(lat, lon, reference_lat, reference_lon):
    lat, lon, reference_lat, reference_lon = map(np.radians, (lat, lon, reference_lat, reference_lon))
    half_chord = np.sin((lat - reference_lat) / 2) ** 2
    half_chord += np.cos(lat) * np.cos(reference_lat) * np.sin((lon - reference_lon) / 2) ** 2
    return 12742 * np.arcsin(np.sqrt(np.clip(half_chord, 0, 1)))


def outage_lengths(valid: np.ndarray) -> np.ndarray:
    cuts = np.flatnonzero(np.diff(np.r_[False, ~np.asarray(valid, dtype=bool), False]))
    return cuts[1::2] - cuts[::2]


def coverage(frame: pd.DataFrame) -> dict:
    valid = frame.pm25.notna()
    clock = frame.index.tz_convert(IST)
    winter = clock.month.isin([11, 12, 1, 2])
    gaps = outage_lengths(valid.to_numpy())
    return {
        "pm25_valid": int(valid.sum()),
        "pm25_completeness": float(valid.mean()),
        "pm10_completeness": float(frame.pm10.notna().mean()),
        "winter_completeness": float(valid[winter].mean()) if winter.any() else None,
        "longest_gap_hours": int(max(gaps, default=0)),
        "outages": len(gaps),
        "monthly_pm25_completeness": valid.groupby(clock.strftime("%Y-%m")).mean().to_dict(),
        "first_pm25_utc": valid.index[valid][0].isoformat() if valid.any() else None,
        "last_pm25_utc": valid.index[valid][-1].isoformat() if valid.any() else None,
    }


def fetch_station_pollution(station, clock: pd.DatetimeIndex, settings: dict):
    source_clock = clock.tz_convert(IST) if station.source == "cpcb_caaqm" else clock
    cursor, end = source_clock[0].date(), source_clock[-1].date()
    cache = Path(settings["cache"]) / "pollution"
    chunks = []
    days = int(settings["chunk_days"])
    if not 1 <= days <= 183:
        raise ValueError("chunk_days must be between 1 and 183 at the public API row cap")
    provenance = []
    with session() as client:
        while cursor <= end:
            last = min(end, cursor + timedelta(days=days - 1))
            # Date windows paginate the measurement stream. The API exposes no offset.
            params = dict(station=station.station_id, source=station.source, start=cursor.isoformat(),
                          end=last.isoformat(), parameter=list(POLLUTANTS), format="csv", agg="raw",
                          limit=10000)
            path = cache / f"{station.station_id}-{cursor}-{last}.csv"
            payload = get(client, f"{XKDR}/measurements", params, path, xkdr=True)
            if payload.strip():
                try:
                    chunk = pd.read_csv(BytesIO(payload))
                except pd.errors.EmptyDataError:
                    chunk = None
                if chunk is not None and not chunk.empty:
                    chunks.append(chunk)
            provenance.append({
                "file": path.as_posix(), "start": cursor.isoformat(), "end": last.isoformat(),
                "cached_at_utc": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
            })
            cursor = last + timedelta(days=1)
    audit = {"off_grid_rows": 0, "invalid_rows": 0, "duplicate_valid_rows": 0}
    if chunks:
        observations = clean_pollution(pd.concat(chunks, ignore_index=True), station.source, audit=audit)
        frame = observations.reindex(clock)
    else:
        frame = pd.DataFrame(np.nan, index=clock, columns=list(POLLUTANTS.values()))
    return frame, {**coverage(frame), **audit, "raw_responses": provenance}


def choose_cohort(audited: pd.DataFrame, settings: dict) -> tuple[list[str], dict[str, str]]:
    candidates = audited.sort_values(
        ["pm25_completeness", "winter_completeness", "longest_gap_hours", "station_id"],
        ascending=[False, False, True, True],
    )
    selected, reasons = [], {}
    state_count, city_count = {}, {}
    chosen_coords = []
    while len(selected) < settings["station_count"]:
        eligible = []
        for row in candidates.itertuples(index=False):
            if row.station_id in reasons:
                continue
            city = (row.state_name, row.city_name)
            if row.pm25_completeness < settings["min_completeness"]:
                reasons[row.station_id] = "PM2.5 completeness below threshold"
            elif (pd.notna(row.winter_completeness)
                  and row.winter_completeness < settings["min_winter_completeness"]):
                reasons[row.station_id] = "winter completeness below threshold"
            elif row.longest_gap_hours > settings["max_gap_days"] * 24:
                reasons[row.station_id] = "longest outage exceeds threshold"
            elif city_count.get(city, 0) >= settings["max_per_city"]:
                reasons[row.station_id] = "city quota reached"
            elif chosen_coords and min(distances_km(
                row.latitude, row.longitude, *np.asarray(chosen_coords).T,
            )) < settings["minimum_spacing_km"]:
                reasons[row.station_id] = "near-duplicate location"
            else:
                eligible.append(row)
        if not eligible:
            break
        best = min(eligible, key=lambda row: (
            state_count.get(row.state_name, 0), city_count.get((row.state_name, row.city_name), 0),
            -row.pm25_completeness,
        ))
        city = (best.state_name, best.city_name)
        selected.append(best.station_id)
        reasons[best.station_id] = "selected"
        chosen_coords.append((best.latitude, best.longitude))
        state_count[best.state_name] = state_count.get(best.state_name, 0) + 1
        city_count[city] = city_count.get(city, 0) + 1
    return selected, {key: reasons.get(key, "quality passed, cohort full") for key in audited.station_id}


def prepare(settings: dict) -> pd.DataFrame:
    if settings.get("timezone", IST) != IST:
        raise ValueError("The Indian monitoring grid requires Asia/Kolkata")
    start, end = (date.fromisoformat(str(settings[key])) for key in ("start_date", "end_date"))
    clock = local_clock(start, end)
    metadata = Path(settings["metadata"])
    catalogue = discover(settings)
    candidates = catalogue.loc[
        catalogue.state_name.isin(settings["states"])
        & catalogue.latitude.between(-90, 90) & catalogue.longitude.between(-180, 180)
        & catalogue.parameters.fillna("").str.contains(r"\bPM2\.5\b")
        & catalogue.first_seen.fillna("").str[:10].lt(end.isoformat())
        & catalogue.last_seen.fillna("").str[:10].ge(start.isoformat())
    ].copy()
    candidates = candidates.sort_values(["last_seen", "first_seen"], ascending=[False, True])
    if candidates.empty:
        raise ValueError("The catalogue contains no eligible North India candidates for these dates")
    limit = max(1, int(np.ceil(
        settings["station_count"] * settings["candidate_multiplier"] / candidates.state_name.nunique(),
    )))
    entries = list(candidates.groupby("state_name").head(limit).itertuples(index=False))
    max_workers = min(4, max(1, int(settings["workers"])))

    def measure(station):
        rows, audit = fetch_station_pollution(station, clock, settings)
        LOG.info("station_quality station=%s pm25_completeness=%.3f", station.station_id,
                 audit["pm25_completeness"])
        return station.station_id, rows, audit

    with ThreadPoolExecutor(max_workers) as workers:
        results = list(workers.map(measure, entries))
    observed = {station_id: rows for station_id, rows, _ in results}
    audits = {station_id: audit for station_id, _, audit in results}
    audit_table = pd.DataFrame.from_dict(audits, orient="index").rename_axis("station_id").reset_index()
    measured = candidates.merge(audit_table.drop(columns="raw_responses"), on="station_id")
    selected, reasons = choose_cohort(measured, settings)
    measured["selection"] = measured.station_id.map(reasons)
    rejection = catalogue.merge(measured[["station_id", "selection"]], on="station_id", how="left")
    rejection["selection"] = rejection.selection.fillna("outside candidate filters or audit budget")
    save_table(metadata / "station_selection.csv", rejection)
    selected_meta = measured.loc[measured.station_id.isin(selected)].drop(columns="monthly_pm25_completeness")
    save_table(metadata / "selected_stations.csv", selected_meta)
    report = {
        "source": "XKDR India Air Quality Database", "requested_start_ist": start.isoformat(),
        "requested_end_ist": end.isoformat(), "slots_per_station": len(clock),
        "requested_stations": settings["station_count"], "selected_stations": len(selected),
        "catalogue_candidates": len(candidates), "audited_candidates": len(entries),
        "station_audits": audits,
    }
    save_json(metadata / "data_quality_report.json", report)
    if not selected:
        raise ValueError("No audited station passed coverage rules. See data_quality_report.json.")
    if len(selected) != settings["station_count"]:
        LOG.warning("station_shortfall requested=%d selected=%d", settings["station_count"], len(selected))
    fallback = settings.get("openaq_backfill")
    locations = []
    if fallback:
        from .openaq import backfill_cpcb, openaq_catalogue

        locations, digest = openaq_catalogue(fallback, metadata)
        fallback = fallback | {"cache": str(Path(settings["cache"]) / "openaq")}
        report["openaq_catalogue_sha256"] = digest
        report["openaq_catalogue_url"] = fallback["catalogue_url"]

    def with_weather(station):
        xkdr = observed[station.station_id]
        combined, recovery = xkdr, {"status": "disabled", "added_pm25": 0, "added_pm10": 0}
        if fallback:
            combined, recovery = backfill_cpcb(station, xkdr, fallback, locations, distances_km)
        rows = combined.rename_axis("timestamp").reset_index()
        for pollutant in ("pm25", "pm10"):
            rows[pollutant + "_source"] = np.select(
                [xkdr[pollutant].notna(), combined[pollutant].notna()], ["xkdr", "openaq_cpcb"], default="missing",
            )
        rows["station_id"], rows["latitude"], rows["longitude"] = (
            station.station_id, station.latitude, station.longitude,
        )
        with session() as client:
            source = fetch_weather(client, station, clock[0], clock[-1], Path(settings["cache"]) / "weather")
        rows["weather_at"] = rows.timestamp.dt.floor("h")
        rows = rows.join(source, on="weather_at")
        rows["weather_at"] = rows.weather_at.where(rows[list(WEATHER)].notna().any(axis=1))
        LOG.info("weather_join station=%s backfill=%s added_pm25=%d", station.station_id,
                 recovery["status"], recovery["added_pm25"])
        return rows, recovery, coverage(combined)
    with ThreadPoolExecutor(max_workers) as workers:
        enriched = list(workers.map(with_weather, selected_meta.itertuples(index=False)))
    sources = pd.concat([rows for rows, _, _ in enriched], ignore_index=True)
    provenance = ["timestamp", "station_id", "pm25_source", "pm10_source"]
    history = clean_history(sources).merge(sources[provenance], on=["timestamp", "station_id"],
                                           validate="one_to_one")
    combined_audit = {rows.station_id.iloc[0]: quality for rows, _, quality in enriched}
    report["final_station_quality"] = combined_audit
    report["backfill"] = {rows.station_id.iloc[0]: recovery for rows, recovery, _ in enriched}
    final_meta = selected_meta.copy()
    fields = ["pm25_valid", "pm25_completeness", "pm10_completeness", "winter_completeness",
              "longest_gap_hours", "outages", "first_pm25_utc", "last_pm25_utc"]
    for field in fields:
        final_meta["xkdr_" + field] = final_meta[field]
        final_meta[field] = final_meta.station_id.map({key: record[field] for key, record in combined_audit.items()})
    save_table(metadata / "selected_stations.csv", final_meta)
    report.update(
        station_hours=len(history), pm25_completeness=float(history.pm25.notna().mean()),
        weather_join_fraction=float(history.weather_at.notna().mean()),
        source_distribution=selected_meta.source.value_counts().to_dict(),
        pm25_value_provenance=history.pm25_source.value_counts().to_dict(),
    )
    save_json(metadata / "data_quality_report.json", report)
    save_table(settings["output"], history)
    return history


def history_from(path: str | Path) -> pd.DataFrame:
    frame = read_table(path)
    if "weather_valid_at" in frame and "weather_at" not in frame:
        frame = frame.rename(columns={"weather_valid_at": "weather_at"})
    for column in ("weather_at", *WEATHER):
        if column not in frame:
            frame[column] = None
    return clean_history(frame.reindex(columns=HISTORY))