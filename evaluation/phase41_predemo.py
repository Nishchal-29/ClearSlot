"""Verify the signed spatial API before a demo and capture live responses."""

import argparse
from datetime import timedelta
import json
from pathlib import Path
from time import perf_counter, sleep

import boto3

from backend.aws.repository import DynamoRepository
from backend.config import load_settings
from backend.schemas import IST, hour, now_utc, utc
from backend.spatial.schemas import LocationForecast
from infrastructure.aws_operator import PROFILE, REGION, STACK, request_api, stack_outputs

VENUES = (
    ("anand-vihar", "Anand Vihar demo venue", 28.647, 77.315, "local_ml_only", "local_ml_estimate"),
    ("rk-puram", "R K Puram demo venue", 28.566, 77.176, "local_ml_only", "local_ml_estimate"),
    ("dhanbad", "IIT (ISM) Dhanbad", 23.814, 86.441, "auto", "regional_api_fallback"),
    ("bengaluru", "Bengaluru demo venue", 12.976, 77.599, "auto", "regional_api_fallback"),
)


def run(session):
    outputs = stack_outputs(session)
    base = outputs["ApiBaseUrl"]
    cfg = session.client("cloudformation").describe_stacks(StackName=STACK)["Stacks"][0]
    params = {item["ParameterKey"]:item["ParameterValue"] for item in cfg["Parameters"]}
    now = now_utc()
    issue = hour(now)
    target = issue+timedelta(hours=2)
    ready_response = request_api(session,base,"/ready")
    ready_response.raise_for_status()
    ready = ready_response.json()
    model = ready["model_version"]
    digest = load_settings().artifact_sha256
    scheduler = session.client("scheduler")
    schedule_states = {
        kind: scheduler.get_schedule(Name=outputs[key],GroupName=outputs["ScheduleGroup"])["State"]
        for kind,key in (("ingestion","IngestionScheduleName"),("forecast","ForecastScheduleName"))
    }
    repo = DynamoRepository(session.client("dynamodb"),stations=outputs["StationDirectory"],
        observations=outputs["ObservationTable"],forecasts=outputs["ForecastTable"],jobs=outputs["JobTable"])
    cohort = []
    forecast_ids = params["Cohort"].split(",")
    ingestion_ids = (params.get("IngestionCohort") or params["Cohort"]).split(",")
    for ident in dict.fromkeys(ingestion_ids + forecast_ids):
        station = repo.station(ident)
        if not station or "pm25" not in station.sensors:
            cohort.append({"station_id":ident,"status":"missing_station_or_sensor"})
            continue
        history = repo.history(ident,issue-timedelta(hours=72),issue,as_of=issue,pollutant="pm25")
        valid = [row for row in history if row.sensor_id==station.sensors["pm25"] and
                 row.observed_at==hour(row.observed_at) and "provider_flag" not in row.quality_flags]
        latest = max(valid,key=lambda row:row.observed_at,default=None)
        age = (now-latest.observed_at).total_seconds()/3600 if latest else None
        forecast = repo.latest_forecast(ident,model,digest,issue,issue-timedelta(hours=6))
        cohort.append({"station_id":ident,"latitude":station.latitude,"longitude":station.longitude,
            "scheduled_ingestion":ident in ingestion_ids,"scheduled_forecast":ident in forecast_ids,
            "usable_pm25_rows_at_issue":len(valid),"latest_observed_at":latest.observed_at.isoformat() if latest else None,
            "latest_available_at":latest.available_at.isoformat() if latest else None,
            "freshness_hours":age,"within_six_hours":age is not None and age<=6,
            "last_ingestion_at":station.last_fetch_at.isoformat() if station.last_fetch_at else None,
            "model_applicability":forecast.data_quality.geographical_applicability if forecast else None,
            "current_issue_forecast":bool(forecast and forecast.forecast_issue_at==issue),
            "latest_forecast_issue":forecast.forecast_issue_at.isoformat() if forecast else None,
            "active_model_forecast":bool(forecast and any(point.valid_at>now for point in forecast.forecasts))})
    results = []
    for key,label,lat,lon,mode,expected in VENUES:
        payload = {"location_id":key,"location_name":label,"latitude":lat,"longitude":lon,
                   "forecast_mode":mode,"target_time":target.astimezone(IST).isoformat()}
        sleep(.55)
        began = perf_counter()
        response = request_api(session,base,"/api/v1/locations/forecast",json.dumps(payload))
        latency = (perf_counter()-began)*1000
        try:
            decoded = response.json()
        except ValueError:
            decoded = response.text
        errors = []
        if response.status_code != 200:
            errors.append(f"http_{response.status_code}")
        else:
            value = LocationForecast.model_validate(decoded)
            point = value.forecasts[0] if len(value.forecasts)==1 else None
            if not point or point.valid_at!=target:
                errors.append("unexpected_target")
            elif point.source!=expected or point.pm25 is None:
                errors.append(point.reason or "unexpected_forecast_source")
            elif expected=="local_ml_estimate":
                donors = point.contributing_stations
                if (point.model_version!=model or not donors
                    or not point.lower_bound<=point.pm25<=point.upper_bound
                    or abs(sum(c.normalized_weight for c in donors)-1)>1e-7
                    or any(utc(c.forecast_issue_at)+timedelta(hours=c.horizon_hours)!=point.valid_at
                           or c.observation_age_hours>6 for c in donors)):
                    errors.append("invalid_local_model_provenance")
                else:
                    weighted = 0.
                    for donor in donors:
                        stored = repo.forecast(donor.station_id,model,digest,donor.forecast_issue_at,"live")
                        matching = next((hourly for hourly in stored.forecasts if hourly.valid_at==point.valid_at),None) if stored else None
                        station = repo.station(donor.station_id)
                        history = (repo.history(donor.station_id,donor.observed_at,donor.observed_at,
                                   as_of=donor.forecast_issue_at,pollutant="pm25") if station else [])
                        usable = any(reading.sensor_id==station.sensors.get("pm25") and
                                     reading.available_at<=donor.forecast_issue_at for reading in history) if station else False
                        if matching is None or not usable:
                            errors.append(f"unverified_donor_{donor.station_id}")
                        else:
                            weighted += matching.q50*donor.normalized_weight
                    if abs(weighted-point.pm25)>1e-7:
                        errors.append("station_weights_do_not_reproduce_estimate")
            elif value.regional is None or point.lower_bound is not None or point.upper_bound is not None:
                errors.append("invalid_regional_provenance")
        results.append({"venue_id":key,"request_path":"/api/v1/locations/forecast",
            "request":payload,"http_status":response.status_code,
            "request_id":response.headers.get("x-request-id"),"latency_ms":round(latency,2),
            "expected_source":expected,"passed":not errors,"errors":errors,"response":decoded})
    return {"checked_at":now.isoformat(),"issue_ist":issue.astimezone(IST).isoformat(),
            "target_ist":target.astimezone(IST).isoformat(),"ready":ready,
            "api_image_uri":params.get("ApiImageUri"),"schedule_states":schedule_states,"cohort":cohort,
            "checks":results,"passed":ready.get("status")=="ok" and all(row["passed"] for row in results)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=Path("reports/phase41_deployed_demo.json"))
    args = parser.parse_args()
    session=boto3.Session(profile_name=PROFILE,region_name=REGION)
    report=run(session)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2,ensure_ascii=True),encoding="utf-8")
    for row in report["checks"]:
        body=row["response"]
        print(row["venue_id"],row["http_status"],body.get("source") if isinstance(body,dict) else "unavailable",
              row["latency_ms"],"ms",row["errors"])
    print(args.output)
    return 0 if report["passed"] else 1


if __name__=="__main__":
    raise SystemExit(main())
