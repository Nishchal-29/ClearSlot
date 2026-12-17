"""Project-scoped commands for approved AWS operations and read-only API checks."""

import argparse
from contextlib import closing
import getpass
import json
from pathlib import Path
import sys
from time import sleep
from urllib.parse import urlsplit

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import dotenv_values
import httpx

from backend.schemas import ForecastView, ObservationPage


REGION = "ap-southeast-2"
PROFILE = "clear-air-window"
STACK = "clear-air-window-dev"
SECRET_NAME = "clear-air-window/dev/openaq"


def create_secret(session, use_dotenv):
    secret = (dotenv_values(Path(".env"), encoding="utf-8-sig").get("OPENAQ_API_KEY")
              if use_dotenv else getpass.getpass("OpenAQ API key: "))
    if not secret or not secret.strip() or any(char.isspace() for char in secret.strip()):
        raise ValueError("Supply a nonempty OpenAQ key")
    result = session.client("secretsmanager").create_secret(
        Name=SECRET_NAME, Description="OpenAQ credential for Clear Air Window dev",
        SecretString=json.dumps({"OPENAQ_API_KEY": secret.strip()}),
        Tags=[{"Key": "Project", "Value": "clear-air-window"}, {"Key": "Environment", "Value": "dev"}],
    )
    print(result["ARN"])


def stack_outputs(session):
    stack = session.client("cloudformation").describe_stacks(StackName=STACK)["Stacks"][0]
    return {entry["OutputKey"]: entry["OutputValue"] for entry in stack.get("Outputs", [])}


def request_api(session, base, route, payload=None, *, signed=True):
    if not route.startswith("/") or route.startswith("//") or any(char in route for char in "\r\n"):
        raise ValueError("Use a project API route beginning with /")
    address = urlsplit(base)
    if address.scheme != "https" or not address.hostname.endswith(f".execute-api.{REGION}.amazonaws.com"):
        raise ValueError("Stack output does not identify a Sydney execute-api endpoint")
    url = base.rstrip("/") + route
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    body = json.dumps(json.loads(payload), separators=(",", ":")).encode() if payload is not None else None
    request = AWSRequest(method="POST" if body is not None else "GET", url=url, headers=headers, data=body)
    if signed:
        SigV4Auth(session.get_credentials().get_frozen_credentials(), "execute-api", REGION).add_auth(request)
    return httpx.request(request.method, request.url, headers=dict(request.headers), content=body,
                         timeout=35, follow_redirects=False)


def api(session, route, payload):
    response = request_api(session, stack_outputs(session)["ApiBaseUrl"], route, payload)
    print(f"HTTP {response.status_code}")
    print(response.text)
    return int(not response.is_success)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def smoke(session, station_id, *, schedules_enabled, expect_forecast):
    outputs = stack_outputs(session)
    for name in ("IngestionLambda", "ForecastLambda", "ApiLambda"):
        function = session.client("lambda").get_function_configuration(FunctionName=outputs[name])
        require(function.get("State") == "Active", f"{name} is not active")
    for name in ("StationDirectory", "ObservationTable", "ForecastTable", "JobTable"):
        table = session.client("dynamodb").describe_table(TableName=outputs[name])["Table"]
        require(table["TableStatus"] == "ACTIVE", f"{name} is not active")
    scheduler = session.client("scheduler")
    for name in ("IngestionScheduleName", "ForecastScheduleName"):
        schedule = scheduler.get_schedule(Name=outputs[name], GroupName=outputs["ScheduleGroup"])
        require(schedule["State"] == ("ENABLED" if schedules_enabled else "DISABLED"), f"{name} state differs")
        require(schedule["ScheduleExpressionTimezone"] == "Asia/Kolkata", f"{name} timezone differs")
    base = outputs["ApiBaseUrl"]

    def check(route, expected=200, payload=None, *, signed=True):
        # Keep sequential calls under the project API's default throttle.
        sleep(0.55)
        response = request_api(session, base, route, payload, signed=signed)
        require(response.status_code == expected, f"{route} returned {response.status_code}, expected {expected}")
        return response.json()

    check("/health", 403, signed=False)
    check("/health")
    health = check("/ready")
    require(health["repository_available"] and health["model_loaded"] and health["provider_configured"],
            "Cloud readiness checks failed")
    check("/api/v1/analytics/summary")
    charts = check("/api/v1/analytics/catalogue")["charts"]
    require(bool(charts), "Analytics catalogue is empty")
    check(f"/api/v1/analytics/charts/{charts[0]}")
    check("/api/v1/stations?limit=5")
    metadata = check(f"/api/v1/stations/{station_id}")
    check(f"/api/v1/stations/nearby?latitude={metadata['latitude']}&longitude={metadata['longitude']}&limit=2")
    check("/api/v1/forecasts/replay", 404, json.dumps({
        "station_ids": [station_id], "issue_at": "2026-01-01T00:30:00Z",
    }))
    observed = ObservationPage.model_validate(check(f"/api/v1/stations/{station_id}/observations?pollutant=pm25&limit=3"))
    require(bool(observed.items), f"{station_id} has no recent PM2.5 observations")
    for item in observed.items:
        require(item.observed_at <= item.first_seen_at <= item.available_at and item.first_seen_at <= item.ingested_at,
                "PM2.5 observation has inconsistent availability timestamps")
    request = {"station_ids": [station_id, "openaq:99999999999999"]}
    batch = check("/api/v1/forecasts/batch", payload=json.dumps(request))
    forecast, unknown = [ForecastView.model_validate(item) for item in batch]
    require(unknown.forecast.status == "unknown_station", "Batch did not preserve the unknown station result")
    if expect_forecast:
        require(forecast.forecast.status == "ok" and len(forecast.forecast.forecasts) == 6,
                f"Expected six horizons for {station_id}, got {forecast.forecast.status}")
        cached = ForecastView.model_validate(check(f"/api/v1/stations/{station_id}/forecast"))
        require(cached.cache_hit and cached.forecast.forecast_issue_at == forecast.forecast.forecast_issue_at
                and cached.forecast.forecasts == forecast.forecast.forecasts, "Issued forecast was not reused")
    print(json.dumps({"api": base, "station_id": station_id, "pm25_observations_checked": len(observed.items),
                      "last_pm25_at": observed.items[0].observed_at.isoformat(),
                      "forecast_status": forecast.forecast.status, "forecast_cache_verified": expect_forecast,
                      "schedules_enabled": schedules_enabled}, indent=2))
    return 0


def invoke(session, job, event):
    output = stack_outputs(session)
    function = output["IngestionLambda" if job == "ingestion" else "ForecastLambda"]
    with closing(session.client("lambda", config=Config(read_timeout=430, retries={"total_max_attempts": 1}))) as client:
        response = client.invoke(FunctionName=function, InvocationType="RequestResponse",
                                 Payload=json.dumps(json.loads(event)).encode())
        with response["Payload"] as payload:
            result = json.load(payload)
    if response.get("FunctionError"):
        print(json.dumps({"function_error": response["FunctionError"], "type": result.get("errorType")}))
        return 1
    print(json.dumps(result, indent=2))
    return int(result.get("status") == "invalid_input")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    secrets = commands.add_parser("create-openaq-secret")
    secrets.add_argument("--from-dotenv", action="store_true")
    requests = commands.add_parser("api")
    requests.add_argument("route")
    requests.add_argument("--json")
    run = commands.add_parser("invoke")
    run.add_argument("job", choices=["ingestion", "forecast"])
    run.add_argument("event")
    verify = commands.add_parser("smoke")
    verify.add_argument("--station", default="openaq:235")
    verify.add_argument("--schedules-enabled", action="store_true")
    verify.add_argument("--expect-forecast", action="store_true")
    args = parser.parse_args()
    session = boto3.Session(profile_name=PROFILE, region_name=REGION)
    try:
        if args.command == "create-openaq-secret":
            create_secret(session, args.from_dotenv)
        elif args.command == "api":
            return api(session, args.route, args.json)
        elif args.command == "smoke":
            return smoke(session, args.station, schedules_enabled=args.schedules_enabled,
                         expect_forecast=args.expect_forecast)
        else:
            return invoke(session, args.job, args.event)
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (BotoCoreError, ClientError, httpx.HTTPError, ValueError, KeyError) as error:
        # Avoid printing SDK request/response details, particularly during secret creation.
        code = error.response["Error"]["Code"] if isinstance(error, ClientError) else type(error).__name__
        print(code, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
