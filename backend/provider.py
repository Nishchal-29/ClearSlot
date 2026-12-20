"""OpenAQ v3 HTTP client and normalization of hourly readings."""

import asyncio
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
import logging
from math import ceil
import random
from time import monotonic, perf_counter
from typing import Any, Protocol
import unicodedata

import httpx
from pydantic import BaseModel, Field, ValidationError

from .config import Settings, log
from .schemas import Latitude, Longitude, Observation, Station, hour, now_utc, utc

LOGGER = logging.getLogger(__name__)


class ProviderError(Exception):
    def __init__(self, code: str, *, status: int | None = None):
        self.code, self.status = code, status
        super().__init__(code)


class RateGate(Protocol):
    async def acquire(self) -> None: ...
    async def pause(self, seconds: float) -> None: ...


class Parameter(BaseModel):
    name: str
    units: str


class Sensor(BaseModel):
    id: int = Field(gt=0)
    parameter: Parameter
    datetimeLast: dict | None = None


class Coordinates(BaseModel):
    latitude: Latitude
    longitude: Longitude


class Location(BaseModel):
    id: int = Field(gt=0)
    name: str | None = None
    coordinates: Coordinates | None = None
    locality: str | None = None
    country: dict | None = None
    provider: dict | None = None
    timezone: str | None = None
    isMobile: bool = False
    sensors: list[Sensor] = []


class Page(BaseModel):
    meta: dict = {}
    results: list[dict[str, Any]]


def unit_factor(unit: str) -> float:
    key = "".join(unicodedata.normalize("NFKC", unit).lower().split()).replace("^", "")
    if key in {"μg/m3", "ug/m3"}:
        return 1
    if key == "mg/m3":
        return 1000
    raise ValueError("unsupported_mass_unit")


def select_sensors(embedded: list[Sensor], observations: dict[int, datetime] | None = None) -> dict:
    candidates: dict[str, list[tuple[datetime, int]]] = {}
    for sensor in embedded:
        pollutant = sensor.parameter.name.lower()
        if pollutant not in ("pm25", "pm10"):
            continue
        try:
            unit_factor(sensor.parameter.units)
        except ValueError:
            continue
        known = (observations or {}).get(sensor.id)
        try:
            seen = known or utc((sensor.datetimeLast or {})["utc"])
        except (KeyError, ValueError, TypeError):
            seen = utc("1970-01-01T00:00:00Z")
        candidates.setdefault(pollutant, []).append((seen, -sensor.id))
    return {pollutant: -max(choices)[1] for pollutant, choices in candidates.items()}


def normalize(row: dict, station: Station, sensor_id: int, pollutant: str,
              received: datetime, ingested: datetime) -> Observation:
    period = row["period"]
    start = utc(period["datetimeFrom"]["utc"])
    end = utc(period["datetimeTo"]["utc"])
    parameter = Parameter.model_validate(row["parameter"])
    if parameter.name.lower() != pollutant:
        raise ValueError("sensor_pollutant_mismatch")
    if isinstance(row["value"], bool):
        raise ValueError("invalid_concentration")
    value = float(row["value"]) * unit_factor(parameter.units)
    flags = []
    if end != hour(end):
        flags.append("off_model_grid")
    if (row.get("flagInfo") or {}).get("hasFlags"):
        flags.append("provider_flag")
    published = row.get("publishedAt")
    return Observation(
        station_id=station.station_id, sensor_id=sensor_id, pollutant=pollutant,
        value=value, period_start_at=start, observed_at=end, first_seen_at=received,
        ingested_at=ingested, provider_published_at=utc(published) if published else None,
        quality_flags=flags,
    )


def retry_after(value: str | None) -> float:
    if not value:
        return 0
    try:
        return max(0, float(value))
    except ValueError:
        try:
            return max(0, (utc(parsedate_to_datetime(value)) - now_utc()).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return 0


class OpenAQ:
    def __init__(self, settings: Settings, *, transport=None, clock=now_utc, rate_gate: RateGate | None = None):
        self.settings = settings
        key = settings.api_key.get_secret_value().strip()
        self.configured = bool(key)
        self.clock = clock
        self.rate_gate = rate_gate
        self.client = httpx.AsyncClient(base_url="https://api.openaq.org",
                                        headers={"X-API-Key": key} if key else {},
                                        timeout=settings.timeout_seconds, transport=transport,
                                        limits=httpx.Limits(max_connections=settings.provider_concurrency))
        self.slots = asyncio.Semaphore(settings.provider_concurrency)
        self.rate_lock = asyncio.Lock()
        self.next_slot = 0.0
        self.seen_429_at = 0.0
        self.attempts = self.failures = 0
        self.elapsed_ms = 0.0

    async def aclose(self):
        await self.client.aclose()

    def metrics(self):
        return dict(requests=self.attempts, failed_requests=self.failures, total_ms=self.elapsed_ms)

    async def pace(self):
        async with self.rate_lock:
            await asyncio.sleep(max(0, max(self.next_slot, self.seen_429_at) - monotonic()))
            self.next_slot = monotonic() + 60 / self.settings.provider_requests_per_minute

    async def page(self, path: str, params: dict) -> tuple[Page, datetime]:
        if not self.configured:
            raise ProviderError("openaq_key_missing")
        for attempt in range(self.settings.provider_retries + 1):
            async with self.slots:
                await self.pace()
                if self.rate_gate:
                    await self.rate_gate.acquire()
                start = perf_counter()
                status = None
                try:
                    response = await self.client.get(path, params=params)
                    received = self.clock()
                    status = response.status_code
                    if response.is_success:
                        try:
                            return Page.model_validate(response.json()), received
                        except (ValueError, ValidationError):
                            raise ProviderError("invalid_provider_response", status=status) from None
                    code = ("openaq_authentication_failed" if status in (401, 403)
                            else "openaq_not_found" if status == 404 else "provider_http_error")
                    code = "provider_rate_limited" if status == 429 else code
                    delay = retry_after(response.headers.get("Retry-After"))
                    if status == 429 and (delay or self.rate_gate):
                        delay = delay or 60 / self.settings.provider_requests_per_minute
                        self.seen_429_at = max(self.seen_429_at, monotonic() + delay)
                        if self.rate_gate:
                            await self.rate_gate.pause(delay)
                    if status not in (408, 429, 500, 502, 503, 504):
                        raise ProviderError(code, status=status)
                except httpx.TimeoutException:
                    code, delay = "provider_timeout", 0
                except httpx.TransportError:
                    code, delay = "provider_transport_error", 0
                finally:
                    elapsed = (perf_counter() - start) * 1000
                    self.attempts += 1
                    self.failures += int(status is None or status >= 400)
                    self.elapsed_ms += elapsed
                    log(LOGGER, "provider_request", path=path, status=status, elapsed_ms=round(elapsed, 2))
            if attempt == self.settings.provider_retries or delay >= self.settings.provider_deadline_seconds:
                raise ProviderError(code, status=status)
            await asyncio.sleep(max(delay, min(8, 0.4 * 2**attempt) + random.uniform(0, 0.15)))
        raise AssertionError("unreachable retry state")

    async def pages(self, path: str, params: dict, *, page_size=100, max_pages=8):
        limit = page_size
        for number in range(1, max_pages + 1):
            batch, received = await self.page(path, params | {"limit": limit, "page": number})
            yield batch.results, received
            found = batch.meta.get("found")
            if len(batch.results) < limit or (str(found).isdigit() and number * limit >= int(found)):
                return
        raise ProviderError("provider_pagination_budget_exceeded")

    async def nearby(self, latitude: float, longitude: float, radius_km: float) -> list[Location]:
        locations = []
        async for rows, _ in self.pages("/v3/locations", dict(
            coordinates=f"{latitude:.4f},{longitude:.4f}", radius=ceil(radius_km * 1000),
            parameters_id=2, mobile="false",
        )):
            try:
                locations.extend(Location.model_validate(row) for row in rows)
            except ValidationError:
                raise ProviderError("invalid_location_response") from None
        return locations

    async def location(self, location_id: int) -> Location:
        batch, _ = await self.page(f"/v3/locations/{location_id}", {})
        if len(batch.results) != 1:
            raise ProviderError("openaq_not_found", status=404)
        try:
            result = Location.model_validate(batch.results[0])
            if result.id != location_id:
                raise ProviderError("invalid_location_response")
            return result
        except ValidationError:
            raise ProviderError("invalid_location_response") from None

    async def sensors(self, location_id: int) -> list[Sensor]:
        sensors = []
        async for rows, _ in self.pages(f"/v3/locations/{location_id}/sensors", {}):
            try:
                sensors.extend(Sensor.model_validate(row) for row in rows)
            except ValidationError:
                raise ProviderError("invalid_sensor_response") from None
        return sensors

    async def latest(self, location_id: int) -> dict[int, datetime]:
        result = {}
        async for rows, _ in self.pages(f"/v3/locations/{location_id}/latest", {}):
            try:
                for row in rows:
                    sensor = int(row["sensorsId"])
                    observed = utc(row["datetime"]["utc"])
                    result[sensor] = max(result.get(sensor, observed), observed)
            except (KeyError, ValueError, TypeError):
                raise ProviderError("invalid_latest_response") from None
        return result

    async def spatial_locations(self, boxes) -> list[Location]:
        locations = {}
        for box in boxes:
            params = {"bbox": ",".join(f"{part:.6f}" for part in box),
                      "parameters_id": 2, "mobile": "false"}
            try:
                async for rows, _ in self.pages("/v3/locations", params, max_pages=3):
                    for row in rows:
                        location = Location.model_validate(row)
                        locations[location.id] = location
            except ValidationError:
                raise ProviderError("invalid_location_response") from None
        return list(locations.values())

    async def hourly_rows(self, sensor_id: int, start: datetime, end: datetime, endpoint: str) -> list:
        data = []
        async for rows, received in self.pages(f"/v3/sensors/{sensor_id}/{endpoint}", {
            "datetime_from": utc(start - timedelta(hours=1)).isoformat(), "datetime_to": utc(end).isoformat(),
        }):
            data.extend((row, received) for row in rows)
        return data

    async def hours(self, sensor_id: int, start: datetime, end: datetime) -> list:
        return await self.hourly_rows(sensor_id, start, end, "hours")

    async def fresh_pm25_hours(self, sensor_id: int, start: datetime, end: datetime) -> list:
        # OpenAQ's precomputed hours can lag behind original measurements. Limit the
        # aggregation query to recent hours and keep the precomputed route for older data.
        recent_start = max(start, hour(end) - timedelta(hours=11))
        try:
            rows = await self.hourly_rows(sensor_id, recent_start, end, "measurements/hourly")
        except ProviderError as error:
            log(LOGGER, "recent_hourly_fallback", sensor_id=sensor_id, reason=error.code)
            return await self.hours(sensor_id, start, end)
        complete = []
        for row, received in rows:
            coverage = row.get("coverage") or {}
            counts = coverage.get("expectedCount"), coverage.get("observedCount")
            if (not all(type(count) is int for count in counts) or not 0 < counts[0] <= counts[1]
                or coverage.get("percentCoverage") != 100 or (row.get("flagInfo") or {}).get("hasFlags")):
                continue
            try:
                period = row["period"]
                observed = utc(period["datetimeTo"]["utc"])
                period_start = utc(period["datetimeFrom"]["utc"])
            except (AttributeError, KeyError, TypeError, ValueError):
                continue
            if observed == hour(observed) and recent_start <= observed <= end and observed - period_start == timedelta(hours=1):
                # The aggregation endpoint can round its display value. Its summary
                # carries the mean at full precision for the same observation period.
                average = (row.get("summary") or {}).get("avg", row.get("value"))
                complete.append((row | {"value": average}, received))
        if not complete:
            log(LOGGER, "recent_hourly_fallback", sensor_id=sensor_id, reason="no_complete_hours")
            return await self.hours(sensor_id, start, end)
        older_end = recent_start - timedelta(hours=1)
        if older_end >= start:
            try:
                older = await self.hours(sensor_id, start, older_end)
            except ProviderError as error:
                log(LOGGER, "historical_hours_unavailable", sensor_id=sensor_id, reason=error.code)
            else:
                complete = older + complete
        log(LOGGER, "recent_hourly_observations", sensor_id=sensor_id, complete_hours=len(complete))
        return complete
