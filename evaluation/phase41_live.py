"""Inspect the scheduled cohort and run Phase 4.1 locally on genuine AWS readings.

Only read deployed resources. A temporary SQLite repository holds the selected
point-in-time measurements while the local frozen model computes new results.
"""

import argparse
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
from backend.schemas import hour, now_utc, utc
from infrastructure.aws_operator import PROFILE, REGION, STACK, stack_outputs

VENUES = (
    ("anand", "Anand Vihar practice venue", 28.647, 77.315),
    ("rk-puram", "R K Puram practice venue", 28.566, 77.176),
    ("delhi-midpoint", "East Delhi comparison venue", 28.626, 77.282),
)


def verify(output, prewarm_db=None):
    session = boto3.Session(profile_name=PROFILE,region_name=REGION)
    stack = session.client("cloudformation").describe_stacks(StackName=STACK)["Stacks"][0]
    parameters = {entry["ParameterKey"]:entry["ParameterValue"] for entry in stack["Parameters"]}
    cohort = parameters["Cohort"].split(",")
    outputs = stack_outputs(session)
    routes = session.client("apigatewayv2").get_routes(ApiId=outputs["ApiBaseUrl"].split("//")[-1].split(".")[0])["Items"]
    cloud = DynamoRepository(session.client("dynamodb"),stations=outputs["StationDirectory"],
                              observations=outputs["ObservationTable"],forecasts=outputs["ForecastTable"],
                              jobs=outputs["JobTable"])
    settings = load_settings()
    model = ModelService(settings)
    now = now_utc()
    issue = hour(now)
    reports = []
    regional_checks = []
    prewarm_checks = []
    with TemporaryDirectory() as temp:
        local_settings = settings.model_copy(update={"sqlite_path":Path(temp)/"live-replay.sqlite","api_key":SecretStr("")})
        def factory(config):
            return build_services(config,model=model,clock=lambda:now)
        with TestClient(create_app(local_settings,service_factory=factory)) as client:
            service = client.app.state.services
            for station_id in cohort:
                station = cloud.station(station_id)
                if station is None:
                    reports.append({"station_id":station_id,"reason":"missing_station"})
                    continue
                last_72 = issue-timedelta(hours=72)
                records = cloud.history(station_id,last_72,issue,as_of=issue)
                service.repo.put_station(station)
                service.repo.add_observations(records)
                forecast,_ = service.generate(station_id,issue,"live")
                deployed = cloud.latest_forecast(station_id,model.version,model.digest,issue,issue-timedelta(days=1))
                recent = cloud.latest(station_id,"pm25",station.sensors["pm25"],end=now)
                matching = deployed and deployed.forecast_issue_at==issue and forecast.forecasts==deployed.forecasts
                reports.append({"station_id":station_id,"latitude":station.latitude,"longitude":station.longitude,
                    "latest_reported":recent.observed_at.isoformat() if recent else None,
                    "latest_available":recent.available_at.isoformat() if recent else None,
                    "last_successful_ingestion":utc(station.last_fetch_at).isoformat() if station.last_fetch_at else None,
                    "admissible_pm25_rows":sum(row.pollutant=="pm25" for row in records),
                    "model_applicability":model.applicable(station.latitude,station.longitude)[0],
                    "feature_inference_status":forecast.status,
                    "latest_deployed_forecast_issue":deployed.forecast_issue_at.isoformat() if deployed else None,
                    "same_issue_quantiles_match_deployed":bool(matching)})
            venue_results = []
            for name,label,lat,lon in VENUES:
                started = perf_counter()
                values = {"location_id":name,"location_name":label,"latitude":lat,"longitude":lon,
                          "forecast_mode":"local_ml_only","horizon_hours":3}
                response = client.post("/api/v1/locations/forecast",json=values)
                response.raise_for_status()
                result = response.json()
                points = result["forecasts"]
                venue_results.append({"venue":name,"http":response.status_code,"source":result["source"],
                    "status":result["status"],"latency_ms":round((perf_counter()-started)*1000,2),
                    "model_version":result["model_version"],"forecasts":points,
                    "station_rejections":result["rejected_stations"]})
                for point in points:
                    if point["pm25"] is None:
                        continue
                    total = 0.
                    for contributor in point["contributing_stations"]:
                        donor = service.repo.forecast(contributor["station_id"],model.version,model.digest,
                                                      utc(contributor["forecast_issue_at"]),"live")
                        expected = next(item.q50 for item in donor.forecasts if item.valid_at==utc(point["valid_at"]))
                        total += expected*contributor["normalized_weight"]
                    assert abs(total-point["pm25"])<1e-7
            target = (issue+timedelta(hours=2)).isoformat()
            example = {"location_id":"exact","latitude":28.647,"longitude":77.315,"forecast_mode":"local_ml_only"}
            exact = client.post("/api/v1/locations/forecast",json=example|{"target_time":target})
            exact.raise_for_status()
            assert exact.json()["forecasts"][0]["horizon_hours"]==2
            interval = client.post("/api/v1/locations/forecast",
                                   json=example|{"start_time":target,"end_time":(issue+timedelta(hours=4)).isoformat()})
            interval.raise_for_status()
            assert len(interval.json()["forecasts"])==3
            for label,lat,lon,mode,lead in (
                ("Dhanbad",23.814,86.441,"auto",2),("Bengaluru",12.976,77.599,"regional_only",2),
                ("Delhi beyond ML horizon",28.647,77.315,"auto",8),
                ("Delhi beyond ML horizon",28.647,77.315,"local_ml_only",8),
            ):
                started = perf_counter()
                response = client.post("/api/v1/locations/forecast",json={
                    "location_id":label,"latitude":lat,"longitude":lon,"forecast_mode":mode,
                    "target_time":(issue+timedelta(hours=lead)).isoformat()})
                response.raise_for_status()
                value = response.json()
                regional_checks.append({"venue":label,"mode":mode,"latency_ms":round((perf_counter()-started)*1000,2),
                    "status":value["status"],"source":value["source"],"forecast":value["forecasts"][0]})
        if prewarm_db and prewarm_db.is_file():
            import sqlite3
            copy = Path(temp)/"prewarm.sqlite"
            original = sqlite3.connect(prewarm_db.resolve().as_uri()+"?mode=ro",uri=True)
            mirror = sqlite3.connect(copy)
            try:
                original.backup(mirror)
            finally:
                original.close()
                mirror.close()
            with TestClient(create_app(local_settings.model_copy(update={"sqlite_path":copy}),
                                       service_factory=factory)) as client:
                for station in client.app.state.services.repo.stations():
                    response = client.post("/api/v1/locations/forecast",json={
                        "location_id":station.station_id,"latitude":station.latitude,"longitude":station.longitude,
                        "horizon_hours":1,"forecast_mode":"local_ml_only"})
                    response.raise_for_status()
                    value = response.json()
                    prewarm_checks.append({"station":station.station_id,"status":value["status"],
                                           "reason":value["forecasts"][0]["reason"]})
    result = {"verification":"Local frozen-model recomputation using genuine existing AWS measurements with original availability timestamps",
              "captured_at":now.isoformat(),"issue":issue.isoformat(),"stack":stack["StackStatus"],
              "schedule_state":parameters["ScheduleState"],"api_spatial_image_configured":bool(parameters.get("ApiImageUri")),
              "routes":[[row["RouteKey"],row["AuthorizationType"]] for row in routes],
              "stations":reports,"locally_verified_venues":venue_results,
              "regional_and_horizon_checks":regional_checks,"new_station_onboarding":prewarm_checks,
              "exact_target_api_status":exact.json()["status"],"range_api_status":interval.json()["status"]}
    output.write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in result.items() if k!="locally_verified_venues"},indent=2))
    for row in venue_results:
        print(row["venue"],row["status"],row["source"],row["latency_ms"])


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=Path("reports/live_inference_verification.json"))
    parser.add_argument("--prewarm-db",type=Path)
    args = parser.parse_args()
    verify(args.output,args.prewarm_db)
