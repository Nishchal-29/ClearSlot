"""Independently executable jobs shared by the local CLI and future cloud handlers."""

import asyncio
import logging
from time import perf_counter
from uuid import uuid4

from .config import log
from .schemas import hour, utc
from .services import Services

LOGGER = logging.getLogger(__name__)


async def resolve_station_ids(services: Services, supplied=None, *, limit=None):
    if supplied is None:
        stations = await asyncio.to_thread(services.repo.stations)
        return [record.station_id for record in stations if record.status == "active" and record.provider == "openaq"]
    ids = list(dict.fromkeys(supplied))
    if len(ids) > (services.config.max_batch if limit is None else limit):
        raise ValueError("Too many station IDs for one batch")
    return ids


async def ingest_many(services: Services, ids, *, now=None, backfill=False):
    slots = asyncio.Semaphore(max(1, services.config.provider_concurrency // 2))

    async def serve(station_id):
        async with slots:
            return await services.ingest_station(station_id, now=now, backfill=backfill)

    return await asyncio.gather(*(serve(key) for key in ids))


async def run_ingestion_job(services: Services, station_ids=None, now=None, job_id=None, *, scheduled_at=None,
                            onboarding_errors=(), backfill=False, cohort_limit=None):
    start = perf_counter()
    execution = services.clock()
    selected = await resolve_station_ids(services, station_ids, limit=cohort_limit)
    before = services.provider.metrics()
    failed = {item["station_id"] for item in onboarding_errors}
    results = await ingest_many(services, [key for key in selected if key not in failed],
                                now=utc(now) if now else None, backfill=backfill)
    results.extend(item | {"status": "onboarding_failed"} for item in onboarding_errors)
    after = services.provider.metrics()
    record = dict(job_id=job_id or str(uuid4()), job_type="ingestion", execution_at=execution.isoformat(),
                  stations=len(results), successes=sum(r["status"] == "ok" for r in results),
                  partial=sum(r["status"] == "partial" for r in results),
                  failures=sum(r["status"] not in ("ok", "partial") for r in results),
                  provider={key: after[key] - before[key] for key in after},
                  elapsed_ms=round((perf_counter() - start) * 1000, 2), results=results)
    if scheduled_at is not None:
        record["scheduled_at"] = utc(scheduled_at).isoformat()
    await asyncio.to_thread(services.repo.save_job, record)
    log(LOGGER, "job_finished", **{k: v for k, v in record.items() if k != "results"})
    return record


async def forecast_many(services: Services, ids, *, issue=None, mode="live", latest=True):
    return await asyncio.gather(*(services.forecast_station(item, issue=issue, mode=mode, latest=latest)
                                  for item in ids))


async def run_forecast_job(services: Services, station_ids=None, issue_at=None, job_id=None, *, scheduled_at=None,
                           cohort_limit=None):
    start = perf_counter()
    execution = services.clock()
    issue = utc(issue_at) if issue_at else hour(execution)
    selected = await resolve_station_ids(services, station_ids, limit=cohort_limit)
    predictions = await forecast_many(services, selected, issue=issue, latest=False)
    results = [item.model_dump(mode="json") for item in predictions]
    successes = sum(result.forecast.status == "ok" for result in predictions)
    record = dict(job_id=job_id or str(uuid4()), job_type="forecast", execution_at=execution.isoformat(),
                  forecast_issue_at=issue.isoformat(), stations=len(results), successes=successes,
                  abstentions=len(results) - successes, cache_hits=sum(row.cache_hit for row in predictions),
                  availability_rate=successes / len(results) if results else None,
                  abstention_rate=1 - successes / len(results) if results else None,
                  elapsed_ms=round((perf_counter() - start) * 1000, 2), results=results)
    if scheduled_at is not None:
        record["scheduled_at"] = utc(scheduled_at).isoformat()
    await asyncio.to_thread(services.repo.save_job, record)
    log(LOGGER, "job_finished", **{k: v for k, v in record.items() if k != "results"})
    return record
