"""Validated startup configuration from the environment and a local .env."""

from contextvars import ContextVar
import json
import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field, SecretStr
import yaml

REQUEST_ID: ContextVar[str | None] = ContextVar("request_id", default=None)


class Settings(BaseModel):
    environment: str = "local"
    model_path: Path
    model_version: str
    artifact_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    training_stations: Path | None = None
    sqlite_path: Path
    assets_path: Path
    storage_backend: str = "sqlite"
    api_key: SecretStr = SecretStr("")
    timeout_seconds: float = Field(default=12, gt=0, le=60)
    provider_deadline_seconds: float = Field(default=35, gt=0, le=120)
    provider_retries: int = Field(default=2, ge=0, le=4)
    provider_concurrency: int = Field(default=4, ge=1, le=10)
    provider_requests_per_minute: int = Field(default=30, ge=1, le=60)
    bootstrap_hours: int = Field(default=72, ge=25, le=168)
    overlap_hours: int = Field(default=6, ge=1, le=24)
    max_batch: int = Field(default=50, ge=1, le=50)
    observation_retention_days: int = Field(default=30, ge=7)
    forecast_retention_days: int = Field(default=7, ge=1)
    inference_workers: int = Field(default=2, ge=1, le=4)
    cors_origins: list[str] = []
    aws_region: str | None = None
    stations_table: str | None = None
    observations_table: str | None = None
    forecasts_table: str | None = None
    jobs_table: str | None = None
    openaq_secret_arn: str | None = None
    spatial_config_path: Path = Path("configs/spatial.yaml")
    spatial_ingestion_function: str | None = None


def load_settings(path: str | Path | None = None) -> Settings:
    if os.environ.get("APP_ENV") != "aws":
        load_dotenv(Path.cwd() / ".env", override=False, encoding="utf-8-sig")
    path = Path(path or os.environ.get("CLEAR_AIR_ONLINE_CONFIG", "configs/online_inference.yaml"))
    try:
        with path.open(encoding="utf-8") as source:
            values = yaml.safe_load(source)
    except yaml.YAMLError:
        raise ValueError("Online configuration contains invalid YAML") from None
    if not isinstance(values, dict):
        raise ValueError("Online configuration must be a YAML mapping")
    for variable, key in {
        "APP_ENV": "environment", "STORAGE_BACKEND": "storage_backend", "SQLITE_PATH": "sqlite_path",
        "MODEL_PATH": "model_path", "OPENAQ_API_KEY": "api_key",
        "AWS_REGION": "aws_region", "DDB_STATIONS_TABLE": "stations_table",
        "DDB_OBSERVATIONS_TABLE": "observations_table", "DDB_FORECASTS_TABLE": "forecasts_table",
        "DDB_JOBS_TABLE": "jobs_table", "OPENAQ_SECRET_ARN": "openaq_secret_arn",
        "ANALYTICS_ASSET_PATH": "assets_path", "OPENAQ_REQUESTS_PER_MINUTE": "provider_requests_per_minute",
        "OPENAQ_CONCURRENCY": "provider_concurrency", "OBSERVATION_RETENTION_DAYS": "observation_retention_days",
        "FORECAST_RETENTION_DAYS": "forecast_retention_days",
        "CLEAR_AIR_SPATIAL_CONFIG": "spatial_config_path",
        "SPATIAL_INGESTION_FUNCTION": "spatial_ingestion_function",
    }.items():
        if variable in os.environ:
            values[key] = os.environ[variable]
    if values.get("environment") == "aws":
        values.pop("api_key", None)
    return Settings.model_validate(values)


def log(logger: logging.Logger, event: str, **fields) -> None:
    if (request_id := REQUEST_ID.get()) is not None:
        fields.setdefault("request_id", request_id)
    logger.info(json.dumps({"event": event, **fields}, default=str, allow_nan=False))
