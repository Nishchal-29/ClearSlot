"""Bounded station refresh with a durable Lambda handoff in AWS."""

import asyncio
import json

from .regional_fallback import TTLCache

COOLDOWNS = TTLCache()


async def acquire_history(services, station_id, settings, now):
    config = services.config
    if config.environment == "aws":
        if not config.spatial_ingestion_function:
            return "worker_unavailable"
        reserved = await asyncio.to_thread(services.repo.claim_spatial_refresh, station_id, now,
                                           settings.bootstrap_cooldown_seconds)
        if not reserved:
            return "cooldown"
        from backend.aws.service_factory import aws_client

        # The job ID persists across Lambda retries. The existing ingestion worker
        # uses the provider's retrieval time when it stores observations.
        bucket = int(now.timestamp()) // settings.bootstrap_cooldown_seconds
        payload = {"station_ids": [station_id], "job_id": f"spatial-refresh-{station_id.replace(':', '-')}-{bucket}"}
        response = await asyncio.to_thread(aws_client("lambda", config.aws_region).invoke,
                                           FunctionName=config.spatial_ingestion_function,
                                           InvocationType="Event", Payload=json.dumps(payload).encode())
        return "queued" if response["StatusCode"] == 202 else "worker_unavailable"

    key = (str(config.sqlite_path.resolve()), station_id)
    if not COOLDOWNS.claim(key, settings.bootstrap_cooldown_seconds):
        return "cooldown"
    result = await services.ingest_station(station_id)
    if result["status"] not in ("ok", "partial"):
        return "provider_unavailable"
    return "history_stored" if result.get("inserted", 0) or result.get("revisions", 0) else "history_unchanged"
