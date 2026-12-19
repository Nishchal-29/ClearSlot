"""Allowlisted, rate-limited routes for the public ClearSlot dashboard."""

from base64 import b64decode
from functools import lru_cache
from hashlib import sha256
import json
import re
from typing import Annotated

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from backend.schemas import Latitude, Longitude


ROUTE_KEYS = {"GET /public/{proxy+}", "POST /public/{proxy+}"}
READ = {"/ready", "/api/v1/analytics/summary", "/api/v1/analytics/spatial", "/api/v1/analytics/recommendations"}
GUEST_INTENT = "/api/v1/intent/parse"
WRITE = {"/api/v1/locations/forecast", "/api/v1/locations/forecast/batch", "/api/v1/recommendations",
         "/api/v1/recommendations/explain", "/api/v1/recommendations/ask", GUEST_INTENT}
PLACES = {"/places/search-text", "/places/search-nearby", "/places/reverse-geocode"}
STATION = re.compile(r"/api/v1/stations/openaq:[0-9]{1,18}")
SESSION = re.compile(r"[0-9a-f]{64}")


class Position(BaseModel):
    model_config = ConfigDict(extra="forbid")
    position: tuple[Longitude, Latitude]


class SearchText(Position):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=160)]


class Nearby(Position):
    radius: int = Field(ge=1, le=10_000, strict=True)


@lru_cache(maxsize=1)
def place_client():
    return boto3.client("geo-places", region_name="ap-southeast-2", config=Config(
        connect_timeout=2, read_timeout=5, retries={"total_max_attempts": 1},
    ))


def snapshot_owner(event):
    session = (event.get("headers") or {}).get("x-clearslot-session", "")
    if SESSION.fullmatch(session):
        return sha256(f"clearslot-public:{session}".encode()).hexdigest()
    return None


def response(status, data):
    return {"statusCode": status, "headers": {"content-type": "application/json", "cache-control": "no-store"},
            "body": json.dumps(data)}


def places(path, event):
    try:
        body = event.get("body") or ""
        if len(body) > 4096:
            return response(413, {"error": {"code": "body_too_large"}})
        if event.get("isBase64Encoded"):
            body = b64decode(body, validate=True)
        common = {"Language": "en", "IntendedUse": "SingleUse"}
        if path == "/places/search-text":
            value = SearchText.model_validate_json(body)
            result = place_client().search_text(QueryText=value.query, BiasPosition=value.position, MaxResults=5, **common)
        elif path == "/places/search-nearby":
            value = Nearby.model_validate_json(body)
            result = place_client().search_nearby(QueryPosition=value.position, QueryRadius=value.radius,
                MaxResults=30, Filter={"IncludeCategories": ["sports_field", "sports_complex-stadium"]}, **common)
        else:
            value = Position.model_validate_json(body)
            result = place_client().reverse_geocode(QueryPosition=value.position, MaxResults=1, **common)
    except (ValidationError, ValueError):
        return response(422, {"error": {"code": "invalid_place_query"}})
    except (BotoCoreError, ClientError):
        return response(502, {"error": {"code": "place_provider_unavailable"}})
    items = []
    for row in result.get("ResultItems", []):
        item = {key: row[key] for key in ("Title", "Position") if key in row}
        address = row.get("Address") or {}
        item["Address"] = {key: address[key] for key in ("Label", "Locality", "District") if key in address}
        items.append(item)
    return response(200, {"ResultItems": items})


def dispatch(event, path, method):
    """Return a direct response or the internal path for an allowed request."""
    not_found = {"error": {"code": "route_not_available"}}
    if event.get("rawQueryString") or not path.startswith("/public/"):
        return response(404, not_found)
    route = path.removeprefix("/public")
    if method == "GET" and (route in READ or STATION.fullmatch(route)):
        return route
    if method == "POST" and route in WRITE:
        if not snapshot_owner(event):
            return response(400, {"error": {"code": "browser_session_required"}})
        return route
    if method == "POST" and route in PLACES:
        return places(route, event)
    return response(404, not_found)
