"""Framework-independent JSON handlers with externally supplied cloud dependencies."""

import asyncio
from collections.abc import Callable

from .jobs import run_forecast_job, run_ingestion_job
from .services import Services


def build_handlers(services_factory: Callable[[], Services]):
    """Create Lambda-style handlers. The factory may reuse a cached ModelService."""
    async def execute(fn, event, time_field):
        services = services_factory()
        try:
            return await fn(services, event.get("station_ids"), event.get(time_field), event.get("job_id"))
        finally:
            await services.close()

    def handle_ingestion(event, context=None):
        return asyncio.run(execute(run_ingestion_job, event, "now"))

    def handle_forecasting(event, context=None):
        return asyncio.run(execute(run_forecast_job, event, "issue_at"))

    return handle_ingestion, handle_forecasting
