"""CAMS Global regional PM2.5 via Open-Meteo."""

import asyncio
from collections import OrderedDict
from datetime import timedelta
from math import isfinite
from threading import Lock
from time import monotonic

import httpx

from backend.schemas import utc
from .schemas import RegionalMetadata


class TTLCache:
    def __init__(self, size=128):
        self.values = OrderedDict()
        self.size = size
        self.lock = Lock()

    def get(self, key):
        with self.lock:
            item = self.values.get(key)
            if item and item[0] > monotonic():
                self.values.move_to_end(key)
                return item[1]
            self.values.pop(key, None)
            return None

    def put(self, key, value, ttl):
        with self.lock:
            self.values[key] = monotonic()+ttl, value
            self.values.move_to_end(key)
            if len(self.values)>self.size:
                self.values.popitem(last=False)

    def claim(self, key, ttl):
        with self.lock:
            current = monotonic()
            if key in self.values and self.values[key][0] > current:
                return False
            self.values[key] = current + ttl, True
            self.values.move_to_end(key)
            if len(self.values) > self.size:
                self.values.popitem(last=False)
            return True


REGIONAL_CACHE = TTLCache()


class RegionalUnavailable(Exception):
    pass


class RegionalProvider:
    def __init__(self, client, clock, ttl, cache=REGIONAL_CACHE):
        self.client, self.clock, self.ttl, self.cache = client, clock, ttl, cache

    async def fetch(self, latitude, longitude, issue, end=None):
        dates = (issue - timedelta(hours=1), (end or issue + timedelta(hours=6)) + timedelta(hours=1))
        key = (latitude, longitude, dates[0].date(), dates[1].date())
        previous = self.cache.get(key)
        if previous is not None:
            return previous
        params = {"latitude": latitude, "longitude": longitude, "hourly": "pm2_5",
                  "domains": "cams_global", "timezone": "GMT", "timeformat": "unixtime",
                  "start_date": dates[0].date().isoformat(), "end_date": dates[1].date().isoformat()}
        for attempt in range(2):
            try:
                response = await self.client.get("https://air-quality-api.open-meteo.com/v1/air-quality",
                                                 params=params, timeout=2)
                response.raise_for_status()
                payload = response.json()
                unit = payload["hourly_units"]["pm2_5"].replace("μ","µ")
                if payload["utc_offset_seconds"] != 0 or unit not in ("µg/m³", "ug/m3"):
                    raise ValueError("Unexpected regional units or time offset")
                hourly = payload["hourly"]
                grid = {}
                for timestamp, value in zip(hourly["time"], hourly["pm2_5"], strict=True):
                    if type(timestamp) is not int or timestamp % 3600 or timestamp in grid:
                        raise ValueError("Invalid regional timestamps")
                    grid[timestamp] = value if type(value) in (int, float) and isfinite(value) and value >= 0 else None
                metadata = RegionalMetadata(grid_latitude=payload["latitude"], grid_longitude=payload["longitude"],
                                            retrieved_at=utc(self.clock()))
                result = grid, metadata
                self.cache.put(key, result, self.ttl)
                return result
            except httpx.HTTPStatusError as error:
                if error.response.status_code < 500 or attempt:
                    break
            except httpx.TransportError:
                if attempt:
                    break
            except (ValueError, KeyError, TypeError, AttributeError):
                break
            await asyncio.sleep(.15)
        raise RegionalUnavailable("regional_provider_unavailable")


def align(grid, target):
    seconds = int(target.timestamp())
    before = seconds // 3600 * 3600
    left = grid.get(before)
    if seconds == before:
        return left
    right = grid.get(before + 3600)
    if left is None or right is None:
        return None
    return left + (right-left)*(seconds-before)/3600
