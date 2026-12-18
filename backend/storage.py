"""Cloud-independent repository operations and a transactional SQLite adapter."""

from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from typing import Protocol

from .schemas import Forecast, Mode, Observation, Station, now_utc, stamp


def next_observation(obs: Observation, prior: Observation | None) -> Observation | None:
    """Share duplicate and revision semantics across storage implementations."""
    if prior is None:
        return obs
    compared = {"value", "period_start_at", "provider_published_at", "quality_flags", "source"}
    if (obs.model_dump(include=compared) == prior.model_dump(include=compared)
            or obs.ingested_at < prior.ingested_at):
        return None
    return obs.model_copy(update={
        "first_seen_at": prior.first_seen_at, "revision_seen_at": obs.first_seen_at,
        "revision": prior.revision + 1,
    })


class StationRepository(Protocol):
    def put_station(self, station: Station) -> None: ...
    def station(self, station_id: str) -> Station | None: ...
    def stations(self) -> list[Station]: ...
    def mark_fetch(self, station_id: str, at: datetime) -> None: ...


class ObservationRepository(Protocol):
    def add_observations(self, observations: list[Observation]) -> dict: ...
    def history(self, station_id: str, start: datetime, end: datetime, *, as_of=None,
                pollutant=None, limit=None, offset=0) -> list[Observation]: ...
    def latest(self, station_id: str, pollutant: str, sensor_id: int, *,
               as_of=None, end=None) -> Observation | None: ...


class ForecastRepository(Protocol):
    def put_forecast(self, forecast: Forecast) -> Forecast: ...
    def forecast(self, station_id: str, model: str, digest: str, issue: datetime, mode: Mode) -> Forecast | None: ...
    def latest_forecast(self, station_id: str, model: str, digest: str, issue: datetime,
                        after: datetime) -> Forecast | None: ...


class Repository(StationRepository, ObservationRepository, ForecastRepository, Protocol):
    def ping(self) -> bool: ...
    def save_job(self, record: dict) -> None: ...
    def prune(self, observation_before: datetime, forecast_before: datetime) -> dict: ...


SCHEMA = """
CREATE TABLE IF NOT EXISTS stations (
    station_id TEXT PRIMARY KEY, payload TEXT NOT NULL, last_fetch_at TEXT
);
CREATE TABLE IF NOT EXISTS observations (
    station_id TEXT NOT NULL, pollutant TEXT NOT NULL, sensor_id INTEGER NOT NULL,
    observed_at TEXT NOT NULL, revision INTEGER NOT NULL, available_at TEXT NOT NULL,
    payload TEXT NOT NULL, PRIMARY KEY (station_id, pollutant, sensor_id, observed_at, revision)
);
CREATE INDEX IF NOT EXISTS observations_time ON observations(station_id, observed_at, available_at);
CREATE TABLE IF NOT EXISTS forecasts (
    station_id TEXT NOT NULL, model TEXT NOT NULL, digest TEXT NOT NULL,
    issue TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (station_id, model, digest, issue, mode)
);
CREATE TABLE IF NOT EXISTS job_runs (
    job_id TEXT PRIMARY KEY, job_type TEXT NOT NULL, execution_at TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS job_runs_type ON job_runs(job_type, execution_at);
CREATE TABLE IF NOT EXISTS recommendation_data (
    category TEXT NOT NULL, record_key TEXT NOT NULL, expires_at INTEGER NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(category, record_key)
);
CREATE INDEX IF NOT EXISTS recommendation_expiry ON recommendation_data(expires_at);
"""


class SQLite:
    """Use short-lived connections so HTTP and job workers can safely share a WAL database."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    def get_recommendation_data(self, category, key):
        with self.connection() as db:
            row = db.execute("SELECT expires_at,payload FROM recommendation_data WHERE category=? "
                             "AND record_key=? AND expires_at>?", (category,key,int(now_utc().timestamp()))).fetchone()
            return {"expires_at":row["expires_at"],"data":json.loads(row["payload"])} if row else None

    def put_recommendation_data(self, category, key, data, expires_at):
        with self.connection(write=True) as db:
            db.execute("DELETE FROM recommendation_data WHERE expires_at<=?", (int(now_utc().timestamp()),))
            cursor = db.execute("INSERT OR IGNORE INTO recommendation_data VALUES (?,?,?,?)",
                                (category,key,expires_at,json.dumps(data,allow_nan=False)))
            return cursor.rowcount == 1

    @contextmanager
    def connection(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def ping(self) -> bool:
        with self.connection() as db:
            return db.execute("SELECT COUNT(*) FROM stations").fetchone()[0] >= 0

    def put_station(self, station: Station) -> None:
        fetch = stamp(station.last_fetch_at) if station.last_fetch_at else None
        with self.connection(write=True) as db:
            db.execute("""INSERT INTO stations VALUES (?, ?, ?)
                       ON CONFLICT(station_id) DO UPDATE SET payload=excluded.payload""",
                       (station.station_id, station.model_dump_json(), fetch))

    @staticmethod
    def read_station(row) -> Station:
        return Station.model_validate(json.loads(row["payload"]) | {"last_fetch_at": row["last_fetch_at"]})

    def station(self, station_id: str) -> Station | None:
        with self.connection() as db:
            row = db.execute("SELECT * FROM stations WHERE station_id=?", (station_id,)).fetchone()
            return self.read_station(row) if row else None

    def stations(self) -> list[Station]:
        with self.connection() as db:
            return [self.read_station(row) for row in db.execute("SELECT * FROM stations ORDER BY station_id")]

    def mark_fetch(self, station_id: str, at: datetime) -> None:
        with self.connection(write=True) as db:
            db.execute("""UPDATE stations SET last_fetch_at=? WHERE station_id=?
                          AND (last_fetch_at IS NULL OR last_fetch_at < ?)""",
                       (stamp(at), station_id, stamp(at)))

    def add_observations(self, observations: list[Observation]) -> dict:
        counts = dict(inserted=0, duplicates=0, revisions=0)
        with self.connection(write=True) as db:
            for obs in observations:
                key = (obs.station_id, obs.pollutant, obs.sensor_id, stamp(obs.observed_at))
                row = db.execute("""SELECT payload FROM observations WHERE station_id=? AND pollutant=?
                                 AND sensor_id=? AND observed_at=? ORDER BY revision DESC LIMIT 1""", key).fetchone()
                prior = Observation.model_validate_json(row["payload"]) if row else None
                obs = next_observation(obs, prior)
                if obs is None:
                    counts["duplicates"] += 1
                    continue
                db.execute("INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (*key, obs.revision, stamp(obs.available_at), obs.model_dump_json()))
                counts["revisions" if prior else "inserted"] += 1
        return counts

    def history(self, station_id: str, start: datetime, end: datetime, *, as_of=None,
                pollutant=None, limit=None, offset=0) -> list[Observation]:
        where = "station_id=? AND observed_at BETWEEN ? AND ?"
        params = [station_id, stamp(start), stamp(end)]
        if as_of is not None:
            where += " AND available_at<=?"
            params.append(stamp(as_of))
        if pollutant is not None:
            where += " AND pollutant=?"
            params.append(pollutant)
        with self.connection() as db:
            rows = db.execute(f"""SELECT payload FROM (
                SELECT payload, observed_at, pollutant, sensor_id, ROW_NUMBER() OVER (
                    PARTITION BY pollutant, sensor_id, observed_at ORDER BY revision DESC
                ) AS ranking FROM observations WHERE {where}
            ) WHERE ranking=1 ORDER BY observed_at DESC, pollutant, sensor_id LIMIT ? OFFSET ?""",
                (*params, limit if limit is not None else -1, offset),
            )
            return [Observation.model_validate_json(row["payload"]) for row in rows]

    def latest(self, station_id: str, pollutant: str, sensor_id: int, *,
               as_of=None, end=None) -> Observation | None:
        params = [station_id, pollutant, sensor_id]
        where = "station_id=? AND pollutant=? AND sensor_id=?"
        for field, value in (("available_at", as_of), ("observed_at", end)):
            if value is not None:
                where += f" AND {field}<=?"
                params.append(stamp(value))
        with self.connection() as db:
            row = db.execute(f"""SELECT payload FROM observations WHERE {where}
                                ORDER BY observed_at DESC, revision DESC LIMIT 1""", params).fetchone()
            return Observation.model_validate_json(row["payload"]) if row else None

    def put_forecast(self, forecast: Forecast) -> Forecast:
        key = (forecast.station_id, forecast.model_version, forecast.artifact_sha256,
               stamp(forecast.forecast_issue_at), forecast.mode)
        with self.connection(write=True) as db:
            if forecast.mode == "live":
                db.execute("INSERT OR IGNORE INTO forecasts VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (*key, forecast.status, forecast.model_dump_json()))
            else:
                db.execute("""INSERT INTO forecasts VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(station_id, model, digest, issue, mode)
                    DO UPDATE SET status=excluded.status, payload=excluded.payload""",
                           (*key, forecast.status, forecast.model_dump_json()))
            row = db.execute("""SELECT payload FROM forecasts WHERE
                station_id=? AND model=? AND digest=? AND issue=? AND mode=?""", key).fetchone()
            return Forecast.model_validate_json(row["payload"])

    def forecast(self, station_id, model, digest, issue, mode):
        with self.connection() as db:
            row = db.execute("""SELECT payload FROM forecasts WHERE
                station_id=? AND model=? AND digest=? AND issue=? AND mode=?""",
                (station_id, model, digest, stamp(issue), mode)).fetchone()
            return Forecast.model_validate_json(row["payload"]) if row else None

    def latest_forecast(self, station_id, model, digest, issue, after):
        with self.connection() as db:
            row = db.execute("""SELECT payload FROM forecasts WHERE station_id=? AND model=? AND digest=?
                AND mode='live' AND status='ok' AND issue<=? AND issue>? ORDER BY issue DESC LIMIT 1""",
                (station_id, model, digest, stamp(issue), stamp(after))).fetchone()
            return Forecast.model_validate_json(row["payload"]) if row else None

    def save_job(self, record: dict) -> None:
        with self.connection(write=True) as db:
            db.execute("INSERT OR IGNORE INTO job_runs VALUES (?, ?, ?, ?)",
                       (record["job_id"], record["job_type"], record["execution_at"], json.dumps(record)))

    def prune(self, observation_before, forecast_before):
        with self.connection(write=True) as db:
            observations = db.execute("DELETE FROM observations WHERE observed_at<?",
                                      (stamp(observation_before),)).rowcount
            forecasts = db.execute("DELETE FROM forecasts WHERE mode='live' AND issue<?",
                                   (stamp(forecast_before),)).rowcount
            jobs = db.execute("DELETE FROM job_runs WHERE execution_at<?", (stamp(observation_before),)).rowcount
            return dict(observations=observations, forecasts=forecasts, jobs=jobs)
