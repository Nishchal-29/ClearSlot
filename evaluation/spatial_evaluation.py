"""Evaluate spatial forecasts at withheld monitoring stations.

Run python -m evaluation.spatial_evaluation from the project root.
"""

import argparse
import json
from math import fsum
from pathlib import Path

import numpy as np
import pandas as pd

from backend.spatial.config import load_spatial
from backend.spatial.geo import haversine
from backend.spatial.interpolation import Signal, estimate, raw_weight
from ML.models import load_bundle
from ML.training import apply_calibration, expand_leads, raw_quantiles, supported

ROOT = Path("artifacts/north-india-2025-2026")
METHODS = ("nearest", "equal", "idw", "distance_freshness", "uncertainty_aware")


def station_predictions(origins, bundle):
    rows = expand_leads(origins, labels=True)
    retained = ["station_id","timestamp","valid_at","horizon_hours","actual","age_hours","persistence"]
    outcome = rows[retained].copy()
    outcome[["q10","q50","q90"]] = np.nan
    eligible = rows.loc[supported(rows,bundle["settings"])]
    if not eligible.empty:
        raw,_ = raw_quantiles(eligible,bundle)
        outcome.loc[eligible.index,["q10","q50","q90"]] = apply_calibration(eligible,raw,bundle["calibration"])
    return outcome


def cases(scored, stations, targets, settings):
    neighbors = {
        key: {other: distance for other, place in stations.items() if other != key
              and .05 <= (distance := haversine(site["latitude"],site["longitude"],
                          place["latitude"],place["longitude"])) <= settings.search_radius_km}
        for key,site in stations.items() if key in targets
    }
    for (issue, target_time, lead), group in scored.groupby(["timestamp","valid_at","horizon_hours"], sort=True):
        if (target_time-issue).total_seconds()!=int(lead)*3600:
            raise ValueError("Invalid forecast timestamp alignment")
        values = {row.station_id:row for row in group.itertuples(index=False)}
        for key in sorted(targets & values.keys()):
            truth = values[key].actual
            if not np.isfinite(truth):
                continue
            pool = [Signal(site,distance,values[site].age_hours,0,values[site].q10,values[site].q50,values[site].q90)
                    for site,distance in neighbors[key].items() if site in values
                    and 0<=values[site].age_hours<=settings.max_observation_age_hours
                    and np.isfinite(values[site].q50)]
            selected = sorted(pool,key=lambda x:(-raw_weight(x,settings),x.distance,x.key))[:settings.max_contributing_stations]
            row = dict(station=key, issue=issue.isoformat(), valid_at=target_time.isoformat(), horizon=int(lead),
                       actual=float(truth), station_count=len(selected))
            if selected:
                closest = sorted(pool,key=lambda x:(x.distance,x.key))[:settings.max_contributing_stations]
                nearest = closest[0]
                idw = [1/max(.05,s.distance) for s in closest]
                weights = [raw_weight(s,settings) for s in selected]
                predictions = dict(nearest=nearest.q50,equal=float(np.mean([s.q50 for s in closest])),
                    idw=float(np.average([s.q50 for s in closest],weights=idw)),
                    distance_freshness=float(np.average([s.q50 for s in selected],weights=weights)))
                scored_point = estimate(selected,settings)
                row.update(nearest_distance=nearest.distance,freshness=nearest.age,**predictions)
                if scored_point:
                    mean,lo,hi,spread,score,weighted = scored_point
                    row.update(score=score,spread=spread)
                    if score>=settings.low_threshold:
                        margin = settings.distance_margin_per_km * fsum(s.distance*w for s,_,w in weighted)
                        row.update(uncertainty_aware=mean,lower=lo,upper=hi,
                                   base_lower=fsum(s.q10*w for s,_,w in weighted)-margin,
                                   base_upper=fsum(s.q90*w for s,_,w in weighted)+margin)
            yield row


def metric(rows, method):
    used = rows.dropna(subset=[method])
    errors = used[method]-used.actual
    result = {"cases":len(rows),"predictions":len(used),"availability":len(used)/len(rows) if len(rows) else None,
              "abstention":1-len(used)/len(rows) if len(rows) else None}
    if len(used):
        result.update(mae=float(errors.abs().mean()),rmse=float(np.sqrt((errors**2).mean())),bias=float(errors.mean()))
        if method=="uncertainty_aware":
            result.update(coverage=float(used.actual.between(used.lower,used.upper).mean()),
                          width=float((used.upper-used.lower).mean()))
    return result


def describe(rows):
    gated = rows.dropna(subset=["uncertainty_aware"])
    categories = {
        "horizon":rows.horizon,
        "nearest_km":pd.cut(rows.nearest_distance,[-1,2,5,10,25,51]),
        "freshness_hours":pd.cut(rows.freshness,[-1,1,2,4,6]),
        "station_count":rows.station_count,
        "evidence":pd.cut(rows.score,[0,.15,.35,.65,1],include_lowest=True),
    }
    return {
        "methods":{method:metric(rows,method) for method in METHODS},
        "same_cases_as_gated_method":{method:metric(gated,method) for method in METHODS},
        "groups":{name:[{"group":str(key),**metric(frame,"uncertainty_aware")}
                        for key,frame in rows.groupby(groups,observed=True)] for name,groups in categories.items()},
        "stations":int(rows.station.nunique()),
    }


def run(origins_path, output):
    settings = load_spatial("configs/spatial.yaml")
    manifest = json.loads((ROOT/"model_metadata.json").read_text())
    stations = manifest["stations"]
    held = set(manifest["spatial_holdout_stations"])
    origins = pd.read_parquet(origins_path,filters=[("scenario","==","natural"),("split","in",["calibration","test"])])
    # IST 06:00 and 18:00 captures daytime and evening origins. All leads stay in their original partition.
    origins = origins.loc[origins.timestamp.dt.tz_convert("Asia/Kolkata").dt.hour.isin((6,18))]
    results = {}
    chosen = settings.disagreement_multiplier
    output.mkdir(parents=True,exist_ok=True)
    for scenario,artifact,targets in [
        ("unseen_targets","spatial_holdout.joblib",held),
        ("seen_targets","forecast.joblib",set(stations)-held),
    ]:
        bundle = load_bundle(ROOT/artifact)
        candidates = set(bundle["stations"])
        for split in ("calibration","test"):
            scoped = origins.loc[origins.split.eq(split) & origins.station_id.isin(candidates|targets)]
            scored = station_predictions(scoped,bundle)
            # Held-out target rows contribute truth only, leaving the entire held-out group outside contributor supply.
            scored.loc[~scored.station_id.isin(candidates),["q10","q50","q90"]] = np.nan
            policy = settings.model_copy(update={"disagreement_multiplier":chosen})
            rows = pd.DataFrame.from_records(cases(scored,stations,targets,policy))
            if split=="calibration":
                valid = rows.dropna(subset=["uncertainty_aware"])
                sensitivity = []
                for multiplier in (0.,.5,1.,1.5,2.):
                    shift = multiplier*valid.spread
                    lower = (valid.base_lower-shift).clip(lower=0)
                    upper = valid.base_upper+shift
                    sensitivity.append({"multiplier":multiplier,"coverage":float(valid.actual.between(lower,upper).mean()),
                                        "width":float((upper-lower).mean())})
                results[scenario] = {"calibration":describe(rows),"interval_sensitivity":sensitivity}
                if scenario == "unseen_targets":
                    passing = [row for row in sensitivity if row["coverage"] >= .8]
                    chosen = (min(passing,key=lambda row:row["width"]) if passing else
                              max(sensitivity,key=lambda row:row["coverage"]))["multiplier"]
            else:
                results[scenario]["test"] = describe(rows)
                rows.to_csv(output/f"{scenario}_cases.csv",index=False)
    geometry = [{"station_id":key,**site,"held_out":key in held,
                 "nearest_km":min(ds),"neighbors_50km":sum(distance<=50 for distance in ds)}
                for key,site in stations.items()
                if (ds:=[haversine(site["latitude"],site["longitude"],other["latitude"],other["longitude"])
                         for name,other in stations.items() if name!=key])]
    pd.DataFrame(geometry).to_csv(output/"stations.csv",index=False)
    summary = {"method":"leave-one-location-out within 50 km",
               "origins":"06:00 and 18:00 IST, six leads",
               "availability_assumption":"Historical natural-scenario causal features use measurement timestamps as availability proxies. Actual provider arrival timestamps were unavailable.",
               "tuning_partition":"Choose the narrowest range at or above 80% empirical coverage on the unseen-target calibration partition, or the highest coverage if none reaches it.",
               "validation_selected_disagreement_multiplier":chosen,
               "seen_target_limitation":"Production bundle previously trained on evaluation stations. Their forecasts are excluded from their own spatial estimates.",
               "unseen_target_protocol":"Spatial bundle excludes the entire held-out target group from training and contributor forecasts.",
               "partitions":manifest["partitions"],"results":results}
    document = json.dumps(summary,indent=2,allow_nan=False)
    (output/"summary.json").write_text(document,encoding="utf-8")
    report = Path("reports/spatial_evaluation.json")
    report.parent.mkdir(parents=True,exist_ok=True)
    report.write_text(document,encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origins",type=Path,default=ROOT/"origins-f330de5887711c22.parquet")
    parser.add_argument("--output",type=Path,default=Path("demo_assets/spatial"))
    args = parser.parse_args()
    run(args.origins,args.output)


if __name__=="__main__":
    main()
