"""Lambda dependencies and execution-environment caches."""

from functools import lru_cache
import json
import re
from threading import Lock
from time import monotonic

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import SecretStr

from backend.app import build_services
from backend.config import load_settings
from backend.model import ModelService

from .rate_limit import DynamoRateGate
from .repository import DynamoRepository, RepositoryConflict


class CloudConfigurationError(ValueError):
    pass


REPOSITORY_ERRORS = (ClientError, BotoCoreError, RepositoryConflict)
AWS_CLIENT_CONFIG = Config(connect_timeout=2, read_timeout=4, retries={"total_max_attempts": 3, "mode": "standard"})
SECRET_TTL_SECONDS = 300
_secrets = {}
_secret_lock = Lock()


def validate_settings(settings, *, with_provider):
    if settings.environment != "aws" or settings.storage_backend != "dynamodb":
        raise CloudConfigurationError("AWS handlers require aws/dynamodb configuration")
    if not settings.aws_region:
        raise CloudConfigurationError("AWS_REGION is required")
    names = (settings.stations_table, settings.observations_table, settings.forecasts_table, settings.jobs_table)
    if any(not name or not re.fullmatch(r"[A-Za-z0-9_.-]{3,255}", name) for name in names) or len(set(names)) != 4:
        raise CloudConfigurationError("Four distinct DynamoDB table names are required")
    if with_provider and not re.fullmatch(
        rf"arn:aws:secretsmanager:{re.escape(settings.aws_region)}:[0-9]{{12}}:secret:[A-Za-z0-9/_+=.@-]+-[A-Za-z0-9]{{6}}",
        settings.openaq_secret_arn or "",
    ):
        raise CloudConfigurationError("Set OPENAQ_SECRET_ARN to a full Secrets Manager ARN in this Region")


@lru_cache(maxsize=1)
def aws_settings():
    settings = load_settings()
    validate_settings(settings, with_provider=False)
    return settings


@lru_cache(maxsize=4)
def aws_client(service, region):
    return boto3.client(service, region_name=region, config=AWS_CLIENT_CONFIG)


@lru_cache(maxsize=1)
def frozen_model(path, version, digest):
    settings = aws_settings()
    if (settings.model_path, settings.model_version, settings.artifact_sha256) != (path, version, digest):
        raise CloudConfigurationError("Model settings differ from the configured Lambda artifact")
    return ModelService(settings)


def provider_key(client, arn):
    with _secret_lock:
        previous = _secrets.get(arn)
        if previous is not None and previous[0] > monotonic():
            return previous[1]
        value = client.get_secret_value(SecretId=arn, VersionStage="AWSCURRENT").get("SecretString")
        if value and value.lstrip().startswith("{"):
            try:
                secret = json.loads(value)
                value = secret.get("OPENAQ_API_KEY") if isinstance(secret, dict) else None
            except ValueError:
                value = None
        if not isinstance(value, str) or not value.strip() or any(char.isspace() for char in value.strip()):
            raise CloudConfigurationError("Secrets Manager must contain an OpenAQ key")
        key = SecretStr(value.strip())
        _secrets[arn] = (monotonic() + SECRET_TTL_SECONDS, key)
        return key


def create_aws_services(settings=None, *, with_provider=True, model=None, clock=None, transport=None):
    settings = settings or aws_settings()
    validate_settings(settings, with_provider=with_provider)
    repository = DynamoRepository(
        aws_client("dynamodb", settings.aws_region),
        stations=settings.stations_table, observations=settings.observations_table,
        forecasts=settings.forecasts_table, jobs=settings.jobs_table,
        observation_days=settings.observation_retention_days, forecast_days=settings.forecast_retention_days,
        **({"clock": clock} if clock is not None else {}),
    )
    key = (provider_key(aws_client("secretsmanager", settings.aws_region), settings.openaq_secret_arn)
           if with_provider else SecretStr(""))
    limiter = DynamoRateGate(repository, settings.provider_requests_per_minute) if with_provider else None
    model = model or frozen_model(settings.model_path, settings.model_version, settings.artifact_sha256)
    return build_services(settings.model_copy(update={"api_key": key}), repo=repository, model=model,
                          transport=transport, rate_gate=limiter, clock=repository.clock)
