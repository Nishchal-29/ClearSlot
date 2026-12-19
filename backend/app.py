"""FastAPI interface for the local online inference service."""

import asyncio
from contextlib import asynccontextmanager
import httpx
from datetime import datetime, timedelta
import json
import logging
import os
import pickle
import re
import sqlite3
from time import perf_counter
from uuid import uuid4
from typing import Literal

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from starlette.responses import JSONResponse

from .config import REQUEST_ID, Settings, load_settings, log
from .conversation import ExtractionFailure, IntentRequest, IntentResponse, parse_intent
from .jobs import forecast_many, ingest_many
from .model import ModelService
from .provider import OpenAQ, ProviderError
from .recommendations import explanation_api, planning_assistant
from .recommendations.schemas import RecommendationRequest, RecommendationResponse
from .recommendations.service import recommend
from .schemas import (
    BatchRequest, ForecastView, Latitude, Longitude, ObservationPage, Pollutant, ReplayRequest, StationId,
    StationView, hour, now_utc, utc,
)
from .services import Services
from .storage import SQLite
from .spatial.config import load_spatial
from .spatial.regional_fallback import RegionalProvider
from .spatial.schemas import LocationBatch, LocationForecast, LocationRequest
from .spatial.service import SpatialService

LOGGER = logging.getLogger(__name__)
SAFE_CHART = re.compile(r"^[a-z][a-z0-9_]{0,79}$")


class Health(BaseModel):
    status: str
    model_loaded: bool
    model_version: str | None = None
    repository_available: bool
    provider_configured: bool = False
    horizons: list[int] = []
    errors: list[str] = []


class Transcription(BaseModel):
    transcript: str
    detected_language: str | None
    audio_duration_seconds: float
    transcription_status: Literal["transcribed", "no_speech"]
    transcription_provider: Literal["faster_whisper"]
    model_version: str
    processing_ms: float


class BodyLimit:
    def __init__(self, app, max_bytes=16384):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        payload = bytearray()
        while True:
            item = await receive()
            if item["type"] == "http.disconnect":
                return
            payload.extend(item.get("body", b""))
            limit = 1_000_000 if scope.get("path") == "/api/v1/voice/transcribe" else self.max_bytes
            if len(payload) > limit:
                error = {"code": "body_too_large", "request_id": scope.get("state", {}).get("request_id")}
                await JSONResponse({"error": error}, status_code=413)(scope, receive, send)
                return
            if not item.get("more_body"):
                break
        delivered = False

        async def bounded():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": bytes(payload), "more_body": False}

        await self.app(scope, bounded, send)


def build_services(settings, *, clock=now_utc, transport=None, repo=None, model=None, rate_gate=None):
    if repo is None:
        if settings.storage_backend != "sqlite":
            raise ValueError("A repository adapter is required for the configured storage backend")
        repo = SQLite(settings.sqlite_path)
    return Services(settings, repo, model or ModelService(settings),
                    OpenAQ(settings, transport=transport, clock=clock, rate_gate=rate_gate), clock=clock)


def create_app(settings: Settings | None = None, *, service_factory=build_services, repository_errors=()) -> FastAPI:
    @asynccontextmanager
    async def lifespan(api):
        api.state.services = None
        api.state.init_error = None
        try:
            config = settings or load_settings()
            logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(), format="%(message)s")
            logging.getLogger("httpx").setLevel(logging.WARNING)
            api.state.services = service_factory(config)
            api.state.chart_root = (config.assets_path / "charts").resolve()
            api.state.charts = sorted(item.stem for item in api.state.chart_root.glob("*.json")
                                      if SAFE_CHART.fullmatch(item.stem)
                                      and item.resolve().parent == api.state.chart_root)
        except (OSError, ValueError, KeyError, TypeError, EOFError, ImportError,
                pickle.UnpicklingError, sqlite3.Error, *repository_errors) as error:
            api.state.init_error = getattr(error, "code", type(error).__name__)
            log(LOGGER, "startup_failed", error=type(error).__name__)
        try:
            yield
        finally:
            if api.state.services:
                await api.state.services.close()

    cloud = settings is not None and settings.environment == "aws"
    presentation = {"docs_url": None, "redoc_url": None, "openapi_url": None} if cloud else {}
    api = FastAPI(title="Clear Air Window Online Inference", version="1.0", lifespan=lifespan, **presentation)
    api.add_middleware(BodyLimit)
    # Explicit settings are available to middleware before lifespan on configured deployments.
    try:
        middleware_settings = settings or load_settings()
        if middleware_settings.cors_origins:
            api.add_middleware(CORSMiddleware, allow_origins=middleware_settings.cors_origins,
                               allow_methods=["GET", "POST"], allow_headers=["Content-Type", "X-Request-ID"],
                               expose_headers=["X-Request-ID"])
    except (OSError, ValueError, TypeError):
        pass

    @api.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = str(uuid4())
        started = perf_counter()
        token = REQUEST_ID.set(request.state.request_id)
        try:
            response = await call_next(request)
        finally:
            REQUEST_ID.reset(token)
        response.headers["X-Request-ID"] = request.state.request_id
        route = request.scope.get("route")
        log(LOGGER, "http_request", request_id=request.state.request_id, method=request.method,
            route=getattr(route, "path", "unmatched"), status=response.status_code,
            elapsed_ms=round((perf_counter() - started) * 1000, 2))
        return response

    def fail(request, status, code):
        return JSONResponse({"error": {"code": code, "request_id": request.state.request_id}}, status_code=status)

    @api.exception_handler(ProviderError)
    async def provider_error(request, error):
        return fail(request, 404 if error.status == 404 else 503, error.code)

    @api.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        return fail(request, 422, "invalid_request")

    @api.exception_handler(ValueError)
    async def invalid(request, error):
        return fail(request, 422, "invalid_request")

    @api.exception_handler(HTTPException)
    async def http_error(request, error):
        return fail(request, error.status_code, error.detail)

    @api.exception_handler(sqlite3.Error)
    async def repository_error(request, error):
        log(LOGGER, "repository_error", request_id=request.state.request_id, error=type(error).__name__)
        return fail(request, 503, "repository_unavailable")

    for error_type in repository_errors:
        api.add_exception_handler(error_type, repository_error)

    def services(request):
        if request.app.state.services is None:
            raise HTTPException(503, "service_unavailable")
        return request.app.state.services

    def station_or_404(service, key):
        station = service.repo.station(key)
        if station is None:
            raise HTTPException(404, "unknown_station")
        return station

    def health_for(request) -> Health:
        current = request.app.state.services
        if current is None:
            return Health(status="degraded", model_loaded=False, repository_available=False,
                          errors=[request.app.state.init_error or "startup_pending"])
        try:
            healthy = current.repo.ping()
        except (OSError, sqlite3.Error, *repository_errors):
            healthy = False
        return Health(status="ok" if healthy else "degraded", repository_available=healthy,
                      model_loaded=True, model_version=current.model.version,
                      horizons=current.model.horizons, provider_configured=current.provider.configured)

    @api.get("/health", response_model=Health)
    def health(request: Request):
        return health_for(request)

    @api.get("/ready", response_model=Health, responses={503: {"model": Health}})
    def ready(request: Request):
        state = health_for(request)
        if state.status != "ok":
            return JSONResponse(state.model_dump(mode="json"), status_code=503)
        return state

    @api.get("/api/v1/stations/nearby", response_model=list[StationView])
    async def nearby(request: Request, latitude: Latitude, longitude: Longitude,
                     radius_km: float = Query(15, gt=0, le=25),
                     limit: int = Query(min(10, settings.max_batch) if cloud else 10, ge=1, le=50)):
        return await services(request).discover(latitude, longitude, radius_km, limit)

    @api.get("/api/v1/stations", response_model=list[StationView])
    def stations(request: Request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
        service = services(request)
        return [service.station_view(row) for row in service.repo.stations()[offset:offset + limit]]

    @api.get("/api/v1/stations/{station_id}", response_model=StationView)
    def get_station(request: Request, station_id: StationId):
        service = services(request)
        return service.station_view(station_or_404(service, station_id))

    @api.get("/api/v1/stations/{station_id}/observations", response_model=ObservationPage)
    def observations(request: Request, station_id: StationId, pollutant: Pollutant | None = None,
                     lookback_hours: int = Query(72, ge=1, le=720),
                     start_at: datetime | None = None, end_at: datetime | None = None,
                     limit: int = Query(150, ge=1, le=500), offset: int = Query(0, ge=0)):
        service = services(request)
        station = station_or_404(service, station_id)
        now = utc(service.clock())
        end = utc(end_at) if end_at else now
        start = utc(start_at) if start_at else end - timedelta(hours=lookback_hours)
        if start > end or end > now or end - start > timedelta(hours=720):
            raise ValueError("Observation range exceeds the supported history window")
        rows = service.repo.history(station_id, start, end, as_of=now, pollutant=pollutant,
                                    limit=limit + 1, offset=offset)
        return ObservationPage(items=rows[:limit], next_offset=offset + limit if len(rows) > limit else None,
                               station=service.station_view(station))

    @api.get("/api/v1/stations/{station_id}/forecast", response_model=ForecastView)
    async def forecast(request: Request, station_id: StationId):
        service = services(request)
        await asyncio.to_thread(station_or_404, service, station_id)
        return await service.forecast_station(station_id)

    @api.post("/api/v1/forecasts/batch", response_model=list[ForecastView])
    async def batch(request: Request, payload: BatchRequest):
        service = services(request)
        ids = list(dict.fromkeys(payload.station_ids))
        if service.config.environment == "aws" and payload.force_refresh:
            raise HTTPException(403, "cloud_refresh_requires_ingestion_job")
        if len(ids) > service.config.max_batch or (payload.force_refresh and len(ids) > 5):
            raise HTTPException(422, "batch_limit_exceeded")
        # Capture one issue cutoff before network I/O. Newly retrieved values can only affect later issues.
        issue = hour(service.clock())
        ingestion = await ingest_many(service, ids) if payload.force_refresh else []
        result = await forecast_many(service, ids, issue=issue)
        for record, item in zip(ingestion, result):
            if record["status"] == "provider_unavailable":
                item.forecast.warnings.append("OpenAQ refresh failed")
                if item.forecast.status in ("awaiting_issue_time", "insufficient_data"):
                    item.forecast.status = "provider_unavailable"
        return result

    @api.post("/api/v1/forecasts/replay", response_model=list[ForecastView])
    async def replay(request: Request, payload: ReplayRequest):
        service = services(request)
        if service.config.environment != "local":
            raise HTTPException(404, "replay_disabled")
        if len(payload.station_ids) > service.config.max_batch:
            raise HTTPException(422, "batch_limit_exceeded")
        issue = utc(payload.issue_at)
        if issue != hour(issue) or issue > service.clock():
            raise ValueError("Replay requires an elapsed Indian local clock hour")
        return await forecast_many(service, list(dict.fromkeys(payload.station_ids)), issue=issue,
                                   mode="historical_replay", latest=False)

    @api.get("/api/v1/analytics/summary")
    def analytics_summary(request: Request):
        service = services(request)
        files = ("dataset_summary", "model_summary", "performance_by_horizon")
        return {name: json.loads((service.config.assets_path / "metrics" / f"{name}.json").read_text(encoding="utf-8"))
                for name in files if (service.config.assets_path / "metrics" / f"{name}.json").is_file()}

    @asynccontextmanager
    async def spatial_service(request):
        service = services(request)
        policy = load_spatial(service.config.spatial_config_path)
        async with httpx.AsyncClient() as client:
            regional = RegionalProvider(client, service.clock, policy.regional_ttl_seconds)
            yield SpatialService(service, policy, regional, repository_errors)

    @api.post("/api/v1/locations/forecast", response_model=LocationForecast, tags=["locations"],
              summary="Estimate hourly PM2.5 at a location from nearby station forecasts")
    async def location_forecast(request: Request, payload: LocationRequest):
        return (await location_batch(request, LocationBatch(locations=[payload])))[0]

    @api.post("/api/v1/locations/forecast/batch", response_model=list[LocationForecast], tags=["locations"],
              summary="Estimate PM2.5 for multiple locations on a shared hourly time grid")
    async def location_batch(request: Request, payload: LocationBatch):
        async with spatial_service(request) as spatial:
            result = await spatial.batch(payload.resolved())
        log(LOGGER, "spatial_forecast", sources=[row.source for row in result],
            statuses=[row.status for row in result], contributors=[len(row.contributing_stations) for row in result])
        return result

    async def limit_guest_planning(request: Request):
        if cloud:
            from .aws.public_access import ROUTE_KEYS

            event = request.scope.get("aws.event", {}).get("requestContext", {})
            if event.get("routeKey") in ROUTE_KEYS:
                from botocore.exceptions import BotoCoreError, ClientError
                from .aws.guest_planning import claim

                address = event.get("http", {}).get("sourceIp")
                try:
                    if not address:
                        raise ValueError
                    permitted = await asyncio.wait_for(asyncio.to_thread(claim, services(request).repo, address), 2)
                except (BotoCoreError, ClientError, TimeoutError, ValueError):
                    raise HTTPException(503, "planning_quota_unavailable") from None
                if not permitted:
                    raise HTTPException(429, "planning_rate_limited")

    @api.post("/api/v1/intent/parse", response_model=IntentResponse, tags=["conversation"])
    async def activity_intent(request: Request, payload: IntentRequest):
        if cloud and not explanation_api.caller(request.scope, "aws"):
            raise HTTPException(403, "authenticated_planning_required")
        await limit_guest_planning(request)
        config = settings or load_settings()
        spatial = load_spatial(config.spatial_config_path)
        try:
            async with asyncio.timeout(9):
                return await asyncio.to_thread(parse_intent, payload, now_utc(),
                                               spatial.maximum_target_count, spatial.regional_horizon_hours)
        except ExtractionFailure as error:
            code = str(error)
            raise HTTPException(504 if code.endswith("timeout") else 502, code) from None
        except TimeoutError:
            raise HTTPException(504, "intent_provider_timeout") from None

    @api.post("/api/v1/voice/transcribe", response_model=Transcription, tags=["conversation"])
    async def voice_transcription(request: Request, audio: bytes = Body(media_type="application/octet-stream")):
        if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/octet-stream":
            raise HTTPException(415, "audio_content_type_required")
        if cloud:
            raise HTTPException(410, "use_browser_speech")
        try:
            from Audio.transcribe import AudioError, transcribe_audio
            try:
                return await asyncio.to_thread(transcribe_audio, audio)
            except AudioError as error:
                raise HTTPException(429 if str(error) == "transcription_busy" else 422, str(error)) from None
        except (ImportError, OSError, RuntimeError):
            raise HTTPException(503, "transcription_worker_unavailable") from None

    @api.post("/api/v1/recommendations", response_model=RecommendationResponse, tags=["recommendations"],
              summary="Rank continuous outdoor activity windows by predicted PM2.5",
              description="Uses one hourly spatial forecast batch. Different forecast sources receive separate rankings.",
              responses={422: {"description": "Invalid venue, duration, or future time constraints"}})
    async def activity_recommendations(request: Request, payload: RecommendationRequest):
        async with spatial_service(request) as spatial:
            result = await recommend(payload, spatial)
        service = services(request)
        owner = explanation_api.caller(request.scope, service.config.environment)
        if owner and hasattr(service.repo, "put_recommendation_data"):
            try:
                result.recommendation_id = await asyncio.wait_for(asyncio.to_thread(
                    explanation_api.store_recommendation,service.repo,owner,result,explanation_api.settings(),payload),
                    timeout=2)
                result.explanation_available = result.recommendation_id is not None
            except (TimeoutError,OSError,ValueError,sqlite3.Error,*repository_errors):
                log(LOGGER,"recommendation_snapshot_unavailable")
                result.warnings.append("explanation_snapshot_unavailable")
        log(LOGGER, "activity_recommendation", status=result.status, venues=len(payload.locations),
            sources=[rank.forecast_source for rank in result.rankings], evaluated=result.evaluated_window_count,
            eligible=result.eligible_window_count, elapsed_ms=result.processing_ms)
        return result

    @api.post("/api/v1/recommendations/ask", response_model=planning_assistant.Answer,
              tags=["recommendations"], summary="Ask about a validated recommendation or recalculate a changed plan")
    async def ask_recommendation(request: Request, payload: planning_assistant.AskRequest):
        service = services(request)
        owner = explanation_api.caller(request.scope, service.config.environment)
        snapshot = (await asyncio.to_thread(service.repo.get_recommendation_data,
                    explanation_api.SNAPSHOT, payload.recommendation_id)
                    if owner and hasattr(service.repo, "get_recommendation_data") else None)
        if not snapshot or snapshot["data"]["owner"] != owner:
            raise HTTPException(404, "recommendation_snapshot_not_found")
        await limit_guest_planning(request)

        async def recalculate(plan):
            async with spatial_service(request) as spatial:
                return await recommend(plan, spatial)

        result = await planning_assistant.answer(snapshot["data"], payload, explanation_api.settings(), recalculate)
        log(LOGGER, "recommendation_question", topic=result.topic, recalculated=result.recalculated)
        return result

    @api.post("/api/v1/recommendations/explain", response_model=explanation_api.Explanation,
              tags=["recommendations"], summary="Explain a server-generated recommendation")
    async def explain_recommendation(request: Request, payload: explanation_api.ExplainRequest):
        service = services(request)
        owner = explanation_api.caller(request.scope,service.config.environment)
        result = (await explanation_api.explain(service.repo,owner,payload,explanation_api.settings())
                  if owner and hasattr(service.repo,"get_recommendation_data") else None)
        if result is None:
            raise HTTPException(404,"recommendation_snapshot_not_found")
        log(LOGGER,"recommendation_explanation",source=result.explanation_source,model=result.model_id,
            elapsed_ms=result.latency_ms,input_tokens=result.input_tokens,output_tokens=result.output_tokens,
            cache_hit=result.cache_hit,fallback_reason=result.fallback_reason)
        return result

    @api.get("/api/v1/analytics/recommendations", tags=["analytics"],
             summary="Read precomputed multi-criteria benchmark results")
    def recommendation_analytics(request: Request):
        root = services(request).config.assets_path / "recommendations"
        names = ("strategy_comparison", "ranking_sensitivity", "ablation_results", "generative_ai_metrics")
        if not all((root/f"{name}.json").is_file() for name in names):
            raise HTTPException(404,"recommendation_analytics_unavailable")
        return {name:json.loads((root/f"{name}.json").read_text(encoding="utf-8")) for name in names}

    @api.get("/api/v1/analytics/spatial", tags=["analytics"],
             summary="Read precomputed spatial forecast validation metrics")
    def spatial_analytics(request: Request):
        root = services(request).config.assets_path / "spatial"
        path = root / "phase41_summary.json"
        if not path.is_file():
            path = root / "summary.json"
        if not path.is_file():
            raise HTTPException(404, "spatial_analytics_unavailable")
        return json.loads(path.read_text(encoding="utf-8"))

    @api.get("/api/v1/analytics/catalogue")
    def catalogue(request: Request):
        services(request)
        return {"charts": request.app.state.charts}

    @api.get("/api/v1/analytics/charts/{chart_id}")
    def chart(request: Request, chart_id: str):
        services(request)
        if chart_id not in request.app.state.charts:
            raise HTTPException(404, "unknown_chart")
        root = request.app.state.chart_root
        path = (root / f"{chart_id}.json").resolve()
        if path.parent != root or not path.is_file():
            raise HTTPException(404, "unknown_chart")
        return json.loads(path.read_text(encoding="utf-8"))

    return api


app = create_app()
