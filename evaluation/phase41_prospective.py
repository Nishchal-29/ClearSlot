"""Collect paired live forecasts and score them later against one monitoring site."""

import argparse
import json
from pathlib import Path

import httpx

from backend.schemas import now_utc,utc


def call(client, path, payload=None):
    response=client.post(path,json=payload) if payload is not None else client.get(path)
    response.raise_for_status()
    return response.json()


def collect(client, args):
    request={"location_id":args.station,"latitude":args.latitude,"longitude":args.longitude}
    if args.target:
        request["target_time"]=args.target
    # Batch capture forces both sources to use the same request clock and output grid.
    rows=call(client,"/api/v1/locations/forecast/batch",
              {"locations":[request|{"forecast_mode":mode} for mode in ("local_ml_only","regional_only")]})
    local,regional=rows
    observations={}
    for first,second in zip(local["forecasts"],regional["forecasts"],strict=True):
        if utc(first["valid_at"])!=utc(second["valid_at"]):
            raise ValueError("Comparison request produced different target timestamps")
        if first["source"]=="local_ml_estimate" and second["source"]=="regional_api_fallback":
            observations[first["valid_at"]]={"local_pm25":first["pm25"],"regional_pm25":second["pm25"],
                "donors":[item["station_id"] for item in first["contributing_stations"]]}
    path=args.journal
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("a",encoding="utf-8") as stream:
        stream.write(json.dumps({"station":args.station,"recorded_at":now_utc().isoformat(),
                                 "local":local,"regional":regional,"paired":observations})+"\n")
    return {"paired_timestamps":len(observations),"journal":str(path)}


def score(client,journal):
    predictions=[json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines() if line]
    errors={"local_pm25":[],"regional_pm25":[]}
    completed=set()
    for entry in predictions:
        station=entry["station"]
        for timestamp,values in entry["paired"].items():
            target=utc(timestamp)
            key=station,target
            if key in completed or target>=now_utc() or station in values["donors"]:
                continue
            route=f"/api/v1/stations/{station}/observations"
            response=client.get(route,params={"start_at":target.isoformat(),"end_at":target.isoformat(),"pollutant":"pm25"})
            response.raise_for_status()
            readings=response.json()["items"]
            if len(readings)!=1:
                continue
            completed.add(key)
            for name in errors:
                errors[name].append(abs(values[name]-readings[0]["value"]))
    return {"paired_observations":len(completed),"mae":{k:sum(v)/len(v) if v else None for k,v in errors.items()}}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base",default="http://127.0.0.1:8000")
    parser.add_argument("--journal",type=Path,default=Path("data/runtime/spatial_prospective.jsonl"))
    commands=parser.add_subparsers(dest="action",required=True)
    request=commands.add_parser("collect")
    request.add_argument("station",help="Monitoring site withheld from the local estimate for scoring")
    request.add_argument("latitude",type=float)
    request.add_argument("longitude",type=float)
    request.add_argument("--target")
    commands.add_parser("score")
    args=parser.parse_args()
    with httpx.Client(base_url=args.base,timeout=30) as client:
        result=collect(client,args) if args.action=="collect" else score(client,args.journal)
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
