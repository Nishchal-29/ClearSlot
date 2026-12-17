"""Export the authoritative API schemas and verified frontend demo assets."""

import base64
import json
from math import isfinite
from pathlib import Path
import struct

from backend.app import create_app

FRONT = Path("frontend")
ASSETS = Path("demo_assets")
REPORTS = Path("reports")
ROUTES = (
    "/ready", "/api/v1/recommendations", "/api/v1/recommendations/explain", "/api/v1/locations/forecast",
    "/api/v1/locations/forecast/batch", "/api/v1/stations/{station_id}", "/api/v1/analytics/summary",
    "/api/v1/analytics/spatial", "/api/v1/analytics/recommendations",
)
PRIVATE = {"recommendation_id","request_id","cloudwatch","log_stream","aws_account_id","trace"}


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def save(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,separators=(",",":"),allow_nan=False,ensure_ascii=True)+"\n",encoding="utf8")


def sanitize(data):
    if isinstance(data,list):
        return [sanitize(item) for item in data]
    if isinstance(data,dict):
        return {key:sanitize(value) for key,value in data.items() if key not in PRIVATE}
    return data


def contract():
    document=create_app().openapi()
    paths={key:document["paths"][key] for key in ROUTES}
    all_defs=document["components"]["schemas"]
    used={}

    def visit(value):
        if isinstance(value,dict):
            ref=value.get("$ref","")
            prefix="#/components/schemas/"
            if ref.startswith(prefix) and (key:=ref.removeprefix(prefix)) not in used:
                used[key]=all_defs[key]
                visit(used[key])
            for child in value.values():
                visit(child)
        elif isinstance(value,list):
            for child in value:
                visit(child)

    visit(paths)
    return {key:document[key] for key in ("openapi","info")} | {
        "paths":paths,"components":{"schemas":dict(sorted(used.items()))}}


def examples():
    capture=read(REPORTS/"phase51_deployed_demo.json")
    if capture["verification"]!="signed_deployed_api":
        raise ValueError("Only verified deployed evidence may be exported")
    keep={"delhi_local","dhanbad_fallback","bengaluru_fallback","mixed_venues","no_feasible_window"}
    return {"captured_at":capture["captured_at"],"source":"verified_deployed_replay","scenarios":[
        {"name":row["name"],"request":sanitize(row["request"]),"result":sanitize(row["response"]),
         "explanation":sanitize(row["explanation"]["response"])}
        for row in capture["checks"] if row["name"] in keep and row["http_status"]==200 and not row["errors"]]}


def ordinates(trace):
    values=trace["y"]
    if isinstance(values,list):
        return values
    kind={"f4":"f","f8":"d"}[values["dtype"]]
    return [v[0] for v in struct.iter_unpack("<"+kind,base64.b64decode(values["bdata"]))]


def analytics():
    charts=read(ASSETS/"charts"/"forecast_replay.json")
    sample={}
    for trace in charts["data"][:6]:
        if trace["name"] in {"Q50","Observed later","Persistence"}:
            for at,value in zip(trace["x"],ordinates(trace),strict=True):
                sample.setdefault(at[:19]+"Z",{})[trace["name"]]=value if value is not None and isfinite(value) else None
    metrics={name:read(ASSETS/"metrics"/f"{name}.json")["data"] for name in (
        "dataset_summary","performance_by_horizon","unseen_station_results","calibration_results")}
    model=read(ASSETS/"metrics"/"model_summary.json")["data"]
    geo=read(ASSETS/"maps"/"training_stations.geojson")
    model={key:model[key] for key in ("model_version","feature_count","horizons","nominal_coverage","weather_mode")}
    model["training_stations"]=[{"name":f["properties"]["station_name"],"latitude":f["geometry"]["coordinates"][1],
                                 "longitude":f["geometry"]["coordinates"][0]} for f in geo["features"]]
    spatial=read(REPORTS/"spatial_evaluation_v2.json")
    result=spatial["results"]["unseen_targets"]
    model_eval=read(REPORTS/"multi_criteria_evaluation.json")
    return {"metrics":metrics,"model":model,"sample":[{"time":at,**row} for at,row in sorted(sample.items())],
        "spatial":{"benchmark":spatial["reused_test"],"availability_assumption":spatial["availability_assumption"],
                   "overall":result["methods_all_cases"],"matched":result["methods_shared_cases"],
                   "intervals":result["intervals"],
                   "groups":{key:result["groups"].get(key,[]) for key in ("distance","age","evidence")},
                   "prior":read(ASSETS/"spatial"/"phase41_matched_comparison.json")},
        "recommendations":{"protocol":model_eval["protocol"],"results":model_eval["results"],"stress":model_eval["stress"]},
        "ablation":read(REPORTS/"ranking_ablation.json")["ablation"],
        "generative":read(ASSETS/"recommendations"/"generative_ai_metrics.json")}


if __name__=="__main__":
    save(FRONT/"docs"/"phase6-openapi.json",contract())
    save(FRONT/"public"/"recorded-demo.json",examples())
    save(FRONT/"public"/"model-insights.json",analytics())
