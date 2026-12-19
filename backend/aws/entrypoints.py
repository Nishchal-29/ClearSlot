"""Native Lambda entry points for Scheduler, manual jobs and API Gateway."""

import asyncio
from functools import lru_cache
import logging
from math import ceil
from typing import Annotated
from uuid import uuid4

from mangum import Mangum
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, ValidationError

from backend.app import create_app
from backend.config import REQUEST_ID, log
from backend.jobs import resolve_station_ids, run_forecast_job, run_ingestion_job
from backend.provider import ProviderError
from backend.schemas import StationId, hour, utc

from .public_access import ROUTE_KEYS, dispatch
from .service_factory import REPOSITORY_ERRORS, aws_settings, create_aws_services


LOGGER = logging.getLogger(__name__)
INGESTION_COHORT_LIMIT = 12
FORECAST_COHORT_LIMIT = 10


class JobEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scheduled_at: AwareDatetime | None = None
    job_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_.-]{1,80}$")


class IngestionEvent(JobEvent):
    station_ids: list[StationId] | None = Field(default=None, max_length=INGESTION_COHORT_LIMIT)
    bootstrap_location_ids: list[Annotated[int, Field(strict=True, gt=0)]] = Field(
        default_factory=list, max_length=INGESTION_COHORT_LIMIT,
    )
    backfill: StrictBool = False


class ForecastEvent(JobEvent):
    station_ids: list[StationId] | None = Field(default=None, max_length=FORECAST_COHORT_LIMIT)
    issue_at: AwareDatetime | None = None


async def execute_job(kind, event, request_id, lease_seconds):
    services = create_aws_services(with_provider=kind == "ingestion")
    try:
        now = utc(services.clock())
        scheduled = utc(event.scheduled_at) if event.scheduled_at else None
        if scheduled and scheduled > now:
            return {"status": "invalid_input", "error": "future_scheduled_time"}
        if kind == "ingestion" and event.backfill and (scheduled or not (event.station_ids or event.bootstrap_location_ids)):
            return {"status": "invalid_input", "error": "backfill_requires_explicit_manual_cohort"}
        # Scheduler retries and duplicate deliveries have the same nominal timestamp.
        job_id = ("scheduled-" + utc(scheduled).strftime("%Y%m%dT%H%M%SZ")
                  if scheduled else event.job_id or request_id)
        issue = None
        if kind == "forecast":
            issue = hour(scheduled or now)
            if event.issue_at is not None:
                issue = utc(event.issue_at)
                if issue != hour(issue) or issue > hour(now) or (scheduled and issue != hour(scheduled)):
                    return {"status": "invalid_input", "error": "invalid_issue_hour"}
        owner = str(uuid4())
        if not await asyncio.to_thread(services.repo.claim_job, kind, job_id, owner, lease_seconds=lease_seconds):
            log(LOGGER, "duplicate_job", job_type=kind, job_id=job_id)
            return {"status": "duplicate", "job_type": kind, "job_id": job_id}
        succeeded = False
        try:
            bootstrap = event.bootstrap_location_ids if kind == "ingestion" else []
            supplied = event.station_ids if not bootstrap or event.station_ids is not None else []
            limit = INGESTION_COHORT_LIMIT if kind == "ingestion" else FORECAST_COHORT_LIMIT
            ids = await resolve_station_ids(services, supplied, limit=limit)
            registered, onboarding_errors = [], []
            if len(set(ids) | {f"openaq:{key}" for key in bootstrap}) > limit:
                return {"status": "invalid_input", "error": "station_cohort_limit", "limit": limit}
            for location_id in dict.fromkeys(bootstrap):
                station_id = f"openaq:{location_id}"
                try:
                    station = await services.register_location(location_id)
                    registered.append(station.station_id)
                except (ProviderError, ValueError) as error:
                    onboarding_errors.append({"station_id": station_id, "error": getattr(error, "code", "invalid_location")})
            if kind == "ingestion":
                outcome = await run_ingestion_job(
                    services, list(dict.fromkeys([*ids, *registered])), job_id=job_id,
                    scheduled_at=scheduled, onboarding_errors=onboarding_errors, backfill=event.backfill,
                    cohort_limit=limit,
                )
            else:
                outcome = await run_forecast_job(services, ids, issue, job_id, scheduled_at=scheduled,
                                                 cohort_limit=limit)
            succeeded = True
            return outcome
        except Exception as error:
            log(LOGGER, "job_failed", job_type=kind, job_id=job_id, error_type=type(error).__name__)
            raise
        finally:
            await asyncio.to_thread(services.repo.finish_job, kind, job_id, owner, succeeded=succeeded)
    finally:
        await services.close()


def run_handler(kind, schema, event, context):
    logging.getLogger().setLevel(logging.INFO)
    request_id = getattr(context, "aws_request_id", None) or str(uuid4())
    token = REQUEST_ID.set(request_id)
    try:
        try:
            data = schema.model_validate(event)
        except ValidationError:
            log(LOGGER, "invalid_job_event", job_type=kind)
            return {"status": "invalid_input", "error": "invalid_job_event"}
        remaining = getattr(context, "get_remaining_time_in_millis", None)
        lease_seconds = ceil(remaining() / 1_000) + 10 if callable(remaining) else 480
        return asyncio.run(execute_job(kind, data, request_id, lease_seconds))
    finally:
        REQUEST_ID.reset(token)


def ingestion_handler(event, context=None):
    return run_handler("ingestion", IngestionEvent, event, context)


def forecast_handler(event, context=None):
    return run_handler("forecast", ForecastEvent, event, context)


@lru_cache(maxsize=1)
def api_adapter():
    settings = aws_settings().model_copy(update={"provider_deadline_seconds": 18, "timeout_seconds": 8})
    application = create_app(settings, service_factory=create_aws_services, repository_errors=REPOSITORY_ERRORS)
    return Mangum(application, lifespan="on", text_mime_types=[
        "text/", "application/json", "application/problem+json", "application/javascript", "image/svg+xml",
    ])


def api_handler(event, context):
    logging.getLogger().setLevel(logging.INFO)
    # HTTP API v2 can include the named stage in requestContext.http.path.
    if event.get("version") == "2.0":
        request = event["requestContext"]
        http = request["http"]
        if http["method"] == "OPTIONS":
            # API Gateway supplies the CORS headers for the configured origin.
            return {"statusCode": 204, "body": ""}
        stage = request.get("stage")
        path = http["path"]
        prefix = f"/{stage}"
        if stage and stage != "$default" and (path == prefix or path.startswith(prefix + "/")):
            path = path[len(prefix):] or "/"
        if request.get("routeKey") in ROUTE_KEYS:
            result = dispatch(event, path, http["method"])
            if isinstance(result, dict):
                return result
            path = result
        event = event | {"requestContext": request | {"http": http | {"path": path}}}
    # Mangum uses get_event_loop(); Python 3.14 requires an explicit loop here.
    with asyncio.Runner() as runner:
        runner.get_loop()
        return api_adapter()(event, context)
