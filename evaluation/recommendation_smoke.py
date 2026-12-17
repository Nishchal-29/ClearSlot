"""Capture signed deployed requests or local recommendations using genuine AWS observations."""

import argparse
from contextlib import contextmanager
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import boto3
from fastapi.testclient import TestClient
from pydantic import SecretStr

from backend.app import build_services, create_app
from backend.aws.repository import DynamoRepository
from backend.config import load_settings
from backend.model import ModelService
from backend.recommendations.schemas import RecommendationResponse
from backend.schemas import IST, hour, now_utc
from infrastructure.aws_operator import PROFILE, REGION, STACK, request_api, stack_outputs

ROUTE = "/api/v1/recommendations"
DELHI = [
    {"location_id": "anand-vihar", "location_name": "Anand Vihar", "latitude": 28.647, "longitude": 77.315},
    {"location_id": "rk-puram", "location_name": "R K Puram", "latitude": 28.566, "longitude": 77.176},
]
DHANBAD = {"location_id": "dhanbad", "location_name": "Dhanbad", "latitude": 23.814, "longitude": 86.441}
BENGALURU = {"location_id": "bengaluru", "location_name": "Bengaluru", "latitude": 12.976, "longitude": 77.599}
MUMBAI = {"location_id": "mumbai", "location_name": "Mumbai", "latitude": 19.076, "longitude": 72.878}


def scenarios(issue):
    def time(lead):
        return (issue + timedelta(hours=lead)).astimezone(IST).isoformat()

    base = dict(activity_type="cricket", duration_minutes=120, top_k=10,
                earliest_start=time(1), latest_end=time(5))
    original = {"location_id": "anand-vihar", "start_time": time(1)}
    extended = dict(earliest_start=time(8), latest_end=time(12), locations=DELHI[:1])
    return {
        "delhi_local": base | dict(locations=DELHI, forecast_mode="local_ml_only", original_plan=original),
        "delhi_auto": base | dict(locations=DELHI, forecast_mode="auto", original_plan=original),
        "dhanbad_fallback": base | dict(locations=[DHANBAD], activity_type="walking"),
        "bengaluru_fallback": base | dict(locations=[BENGALURU], activity_type="cycling"),
        "extended_auto": base | extended,
        "extended_local_only": base | extended | dict(forecast_mode="local_ml_only"),
        "conservative": base | dict(locations=DELHI, forecast_mode="local_ml_only", ranking_strategy="conservative"),
        "maximum_batch": base | dict(locations=[*DELHI, DHANBAD, BENGALURU, MUMBAI],
                                     latest_end=time(12), forecast_mode="regional_only"),
    }


@contextmanager
def local_sender(session, outputs, now):
    settings = load_settings()
    model = ModelService(settings)
    cloud = DynamoRepository(session.client("dynamodb"), stations=outputs["StationDirectory"],
                             observations=outputs["ObservationTable"], forecasts=outputs["ForecastTable"],
                             jobs=outputs["JobTable"])
    params = session.client("cloudformation").describe_stacks(StackName=STACK)["Stacks"][0]["Parameters"]
    values = {pair["ParameterKey"]: pair["ParameterValue"] for pair in params}
    station_ids = (values.get("IngestionCohort") or values["Cohort"]).split(",")
    issue = hour(now)
    with TemporaryDirectory() as temp:
        local = settings.model_copy(update={"sqlite_path": Path(temp) / "recommendation-smoke.sqlite",
                                            "api_key": SecretStr("")})
        with TestClient(create_app(local, service_factory=lambda config: build_services(
                config, clock=lambda: now, model=model))) as client:
            repository = client.app.state.services.repo
            for key in station_ids:
                station = cloud.station(key)
                if station:
                    repository.put_station(station)
                    repository.add_observations(cloud.history(
                        key, issue - timedelta(hours=72), issue, as_of=issue))
            yield lambda payload, route=ROUTE: client.post(route, json=payload)


def validate(name, response):
    errors = []
    if response.status_code != 200:
        return [f"http_{response.status_code}"]
    result = RecommendationResponse.model_validate(response.json())
    if name == "extended_local_only":
        if result.status != "insufficient_forecast_data" or any(
            "unsupported_forecast_horizon" not in window.details for window in result.rejected_windows
        ):
            errors.append("expected_unsupported_local_horizon")
        return errors
    selected = result.recommendation
    expected = ("regional_api_fallback" if name.endswith("fallback") or name in {"extended_auto", "maximum_batch"}
                else "local_ml_estimate")
    if selected is None or selected.forecast_source != expected:
        return ["expected_" + expected]
    if selected.forecast_completeness != 1 or result.eligible_window_count < 2:
        errors.append("missing_complete_candidate_windows")
    if name == "maximum_batch" and (result.evaluated_window_count != 50 or result.eligible_window_count != 50):
        errors.append("incomplete_maximum_batch")
    points = [point for series in result.forecast_series if series.location_id == selected.location_id
              for point in series.forecasts if selected.start_time <= point.valid_at <= selected.end_time]
    if expected == "local_ml_estimate":
        if not points or any(not point.contributing_stations or point.model_version != "north-india-pm25-v2"
                             for point in points):
            errors.append("missing_trained_model_provenance")
    elif selected.lower_bound is not None or selected.upper_bound is not None or not any(
        series.regional and series.regional.provider == "Open-Meteo" for series in result.forecast_series
    ):
        errors.append("invalid_regional_provenance")
    if name == "conservative" and (result.ranking_metric != "upper_bound" or not result.uncertainty_overlap):
        errors.append("expected_overlapping_uncertainty")
    return errors


def capture(send, issue):
    items = []
    for name, payload in scenarios(issue).items():
        began = perf_counter()
        reply = send(payload)
        errors = validate(name, reply)
        items.append(dict(scenario=name, path=ROUTE, request=payload, http_status=reply.status_code,
                          request_id=reply.headers.get("X-Request-ID"), elapsed_ms=round((perf_counter()-began)*1000, 2),
                          errors=errors, response=reply.json()))
        result = items[-1]["response"]
        print(name, reply.status_code, result.get("status"), items[-1]["elapsed_ms"], "ms", errors, flush=True)
    return items


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment", action="store_true", help="Send signed requests to the deployed API.")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    session = boto3.Session(profile_name=PROFILE, region_name=REGION)
    outputs = stack_outputs(session)
    now = now_utc()
    if args.deployment:
        base = outputs["ApiBaseUrl"]
        checks = capture(lambda payload: request_api(session, base, ROUTE, json.dumps(payload)), hour(now))
    else:
        with local_sender(session, outputs, now) as sender:
            checks = capture(sender, hour(now))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(dict(
        verification="signed_deployed_api" if args.deployment else "local_api_on_live_aws_observations_and_open_meteo",
        captured_at=now.isoformat(), issue=hour(now).isoformat(), checks=checks), indent=2), encoding="utf-8")
    return int(any(row["errors"] for row in checks))


if __name__ == "__main__":
    raise SystemExit(main())
