"""Local registry, ingestion, forecasting, retention and validation commands."""

import argparse
import asyncio
import json
import logging
import os
from datetime import timedelta

from .app import build_services
from .config import load_settings
from .jobs import run_forecast_job, run_ingestion_job
from .provider import ProviderError
from .schemas import StationId, utc
from pydantic import TypeAdapter


async def run(options):
    settings = load_settings(options.config)
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(), format="%(message)s")
    if options.command == "validate":
        from .validation import validate

        return await validate(settings, live=options.live, locations=options.location_id,
                              download_archive=options.download_archive)
    service = build_services(settings)
    try:
        supplied = getattr(options, "stations", None)
        ids = TypeAdapter(list[StationId]).validate_python(supplied) if supplied else None
        if options.command == "bootstrap":
            results = [await service.onboard(key) for key in options.location_id]
            if options.near:
                nearby = await service.discover(*options.near, options.radius_km, options.limit)
                results.extend((await run_ingestion_job(service, [item.station_id for item in nearby]))["results"])
            return {"storage_ready": service.repo.ping(), "model_version": service.model.version, "stations": results}
        if options.command == "ingest":
            return await run_ingestion_job(service, ids)
        if options.command == "forecast":
            return await run_forecast_job(service, ids, options.issue_at)
        if options.command == "refresh":
            ingestion = await run_ingestion_job(service, ids)
            return {"ingestion": ingestion, "forecast": await run_forecast_job(service, ids)}
        now = utc(service.clock())
        return service.repo.prune(now - timedelta(days=settings.observation_retention_days),
                                  now - timedelta(days=settings.forecast_retention_days))
    finally:
        await service.close()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m backend")
    parser.add_argument("--config")
    sub = parser.add_subparsers(dest="command", required=True)
    setup = sub.add_parser("bootstrap")
    setup.add_argument("--location-id", type=int, nargs="+", default=[])
    setup.add_argument("--near", type=float, nargs=2, metavar=("LATITUDE", "LONGITUDE"))
    setup.add_argument("--radius-km", type=float, default=15)
    setup.add_argument("--limit", type=int, default=5)
    for name in ("ingest", "forecast", "refresh"):
        command = sub.add_parser(name)
        command.add_argument("--stations", nargs="+")
        if name == "forecast":
            command.add_argument("--issue-at")
    sub.add_parser("prune")
    validation = sub.add_parser("validate")
    validation.add_argument("--live", action="store_true")
    validation.add_argument("--download-archive", action="store_true")
    validation.add_argument("--location-id", nargs="+", type=int, default=[])
    options = parser.parse_args(argv)
    try:
        print(json.dumps(asyncio.run(run(options)), ensure_ascii=True, allow_nan=False, default=str, indent=2))
    except (ProviderError, OSError, ValueError) as error:
        parser.exit(1, f"Online workflow error: {error}\n")


if __name__ == "__main__":
    main()
