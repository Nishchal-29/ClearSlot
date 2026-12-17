"""Frozen-model spatial parameter selection and calibration for Phase 4.1."""

import argparse
from itertools import product
import json
from math import ceil
from pathlib import Path

import numpy as np
import pandas as pd

from backend.spatial.geo import haversine
from ML.models import load_bundle
from ML.features import build_origins
from evaluation.spatial_evaluation import ROOT, metric, station_predictions

METHODS = ("nearest_station","equal_weight","inverse_distance","exponential_distance",
           "distance_freshness","robust_weighted")
DISTANCES = (2,5,10,15,20)
FRESHNESS = (1,2,3,4)
THRESHOLDS = (.15,.25,.35,.50,.65)


def history_means(manifest):
    frame = pd.read_parquet("data/processed/north-india-2025-2026.parquet",
                            columns=["station_id","timestamp","pm25"])
    start,end = map(pd.Timestamp,manifest["partitions"]["train"])
    train = frame.loc[(frame.timestamp>=start)&(frame.timestamp<end)].copy()
    train["hour"] = train.timestamp.dt.tz_convert("Asia/Kolkata").dt.hour
    return train.groupby(["hour","station_id"]).pm25.mean().unstack()


def delayed_validation(natural, delays):
    history = pd.read_parquet("data/processed/north-india-2025-2026.parquet")
    labels = [f"actual_{lead}" for lead in range(1,7)]
    result = {delay:[] for delay in delays}
    for station,table in history.groupby("station_id"):
        frame = table.sort_values("timestamp").reset_index(drop=True)
        targets = natural[natural.station_id.eq(station)]
        if targets.empty:
            continue
        positions = np.flatnonzero(frame.timestamp.isin(targets.timestamp).to_numpy())
        for delay in delays:
            available = build_origins(frame,positions,outage=delay,scenario="delayed_arrival")
            result[delay].append(available.merge(targets[["timestamp",*labels]],on="timestamp",validate="one_to_one"))
    return {delay:pd.concat(parts,ignore_index=True) for delay,parts in result.items()}


def panel(scored, locations, donors, targets, historical):
    index = ["timestamp","valid_at","horizon_hours"]
    fields = ["actual","age_hours","persistence","q10","q50","q90"]
    grid = scored.pivot(index=index,columns="station_id",values=fields)
    valid = grid.index.get_level_values("valid_at")
    hours = valid.tz_convert("Asia/Kolkata").hour
    by_hour = historical.reindex(index=hours,columns=donors).to_numpy()
    donor_fields = [grid[k].reindex(columns=donors).to_numpy() for k in fields]
    result = []
    for target in sorted(targets):
        if target not in grid["actual"]:
            continue
        site = locations[target]
        distance = np.array([haversine(site["latitude"],site["longitude"],
                                       locations[d]["latitude"],locations[d]["longitude"]) for d in donors])
        select = (distance<=50)&(distance>=.05)&(np.array(donors)!=target)
        if not select.any():
            select = np.zeros(len(donors),dtype=bool)
            select[0] = True
            distance[0] = 500
        truth = grid["actual"][target].to_numpy()
        mask = np.isfinite(truth)
        indexes = np.flatnonzero(mask)
        measured,age,persistence,q10,q50,q90 = [data[mask][:,select] for data in donor_fields]
        locations_distance = np.broadcast_to(distance[select],age.shape).copy()
        spatial_density = int(sum((distance<=50)&(distance>=.05)))
        result.append((pd.DataFrame({"station":target,"issue":grid.index.get_level_values("timestamp")[mask],
                   "valid":valid[mask],"horizon":grid.index.get_level_values("horizon_hours")[mask].astype(int),
                   "actual":truth[mask],"density":spatial_density}),
                   (locations_distance,age,q10,q50,q90,persistence,by_hour[indexes][:,select],measured)))
    return result


def weighted(array, method, decay, freshness):
    distance,age,q10,q50,q90,*_ = array
    valid = np.isfinite(q50)&(age>=0)&(age<=6)&(distance<=50)
    raw = np.where(valid,np.exp(-distance/decay-np.where(valid,age,0)/freshness),0.)
    rank = -raw if method in ("distance_freshness","robust_weighted") else distance
    order = np.argsort(np.where(valid,rank,np.inf),axis=1,kind="stable")[:,:1 if method=="nearest_station" else 5]
    take = lambda x:np.take_along_axis(x,order,axis=1)
    raw,dist,ages,values = take(raw),take(distance),np.nan_to_num(take(age)),take(q50)
    mask = raw>0
    strongest = raw.max(axis=1)
    if method=="equal_weight":
        weights = mask.astype(float)
    elif method=="inverse_distance":
        weights = mask/np.maximum(dist,.05)
    elif method=="exponential_distance":
        weights = np.exp(-dist/decay)*mask
    elif method=="robust_weighted":
        # A row with no eligible donors is handled by the availability mask below.
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore",RuntimeWarning)
            center = np.nanmedian(np.where(mask,values,np.nan),axis=1)
        weights = np.where(mask,raw/(1+abs(values-center[:,None])/40),0)
    else:
        weights = raw.copy()
    total = weights.sum(axis=1)
    normal = np.divide(weights,total[:,None],out=np.zeros_like(weights),where=total[:,None]>0)
    aggregate = lambda x:np.sum(normal*np.where(mask,np.nan_to_num(x),0),axis=1)
    expected = aggregate(values)
    spread = np.sqrt(aggregate((values-expected[:,None])**2))
    weighted_distance = aggregate(dist)
    weighted_age = aggregate(ages)
    effective = np.divide(1,(normal**2).sum(axis=1),out=np.ones(len(normal)),where=total>0)
    score = np.sqrt(strongest)*np.exp(-np.maximum(0,weighted_age-2)/12)*(.7+.3*np.minimum(1,(effective-1)/2))/(1+spread/np.maximum(25,expected))
    has = total>0
    return dict(point=np.where(has,expected,np.nan),lo=np.maximum(0,aggregate(take(q10))-weighted_distance),
        hi=aggregate(take(q90))+weighted_distance,score=score,strongest=strongest,count=mask.sum(axis=1),
        effective=effective,age=np.where(has,weighted_age,np.nan),
        nearest=np.min(np.where(mask,dist,np.inf),axis=1),disagreement=spread,weights=normal,order=order)


def materialize(cases, policy, baselines=False):
    method,decay,freshness = policy
    result = []
    for frame, array in cases:
        out = weighted(array,method,decay,freshness)
        row = frame.assign(**{k:v for k,v in out.items() if k not in ("weights","order")})
        if baselines:
            for label,pick in [("nearest_ml","nearest_station"),("equal_ml","equal_weight"),("inverse_ml","inverse_distance")]:
                row[label] = weighted(array,pick,decay,freshness)["point"]
            nearest = weighted(array,"nearest_station",decay,freshness)
            for label,values in zip(("spatial_persistence","spatial_climatology","simultaneous_donor_observations"),array[5:]):
                use = np.take_along_axis(values,out["order"],axis=1)
                weights = out["weights"]*np.isfinite(use)
                total = weights.sum(axis=1)
                row[label] = np.divide((weights*np.nan_to_num(use)).sum(axis=1),total,
                                       out=np.full(len(row),np.nan),where=total>0)
            raw = np.take_along_axis(array[5],nearest["order"],axis=1)
            row["nearest_persistence"] = np.where(nearest["weights"][:,0]>0,raw[:,0],np.nan)
        result.append(row)
    return pd.concat(result,ignore_index=True)


def eligible(rows, threshold):
    return (rows.strongest>=.015)&(rows.score>=threshold)&rows.point.notna()


def without_nearest(cases):
    for frame, array in cases:
        distance,age,q10,q50,q90,*rest = array
        nearest = np.argmin(np.where(np.isfinite(q50)&(age<=6)&(distance<=50),distance,np.inf),axis=1)
        values = q50.copy()
        values[np.arange(len(frame)),nearest] = np.nan
        yield frame,(distance,age,q10,values,q90,*rest)


def calibrated(rows, q):
    result = rows.copy()
    pad = result.horizon.map(q).fillna(0)
    result["lower"] = (result.lo-pad).clip(lower=0)
    result["upper"] = result.hi+pad
    return result


def select_quantile(values):
    finite = np.sort(values[np.isfinite(values)])
    if not len(finite):
        return 0.
    rank = min(len(finite),ceil((len(finite)+1)*.80))
    return float(finite[rank-1])


def summarize(rows, threshold, padding, global_padding):
    rows = calibrated(rows,padding)
    mask = eligible(rows,threshold)
    rows["optimized_spatial_ml"] = rows.point.where(mask)
    rows["uncertainty_aware"] = rows.optimized_spatial_ml
    methods = [name for name in ("nearest_persistence","spatial_persistence","spatial_climatology","nearest_ml",
        "equal_ml","inverse_ml","optimized_spatial_ml","simultaneous_donor_observations") if name in rows]
    prospective = [name for name in methods if name!="simultaneous_donor_observations"]
    shared = rows.dropna(subset=prospective)
    ranges = {}
    for name,values in {"heuristic":{}, "global":{i:global_padding for i in range(1,7)}, "by_horizon":padding}.items():
        bounded = calibrated(rows,values)
        ranges[name] = metric(bounded,"uncertainty_aware")
    date = rows.valid.dt.tz_convert("Asia/Kolkata")
    pollution = np.where(rows.actual>=150,"at_least_150","below_150")
    group_columns = {"horizon":rows.horizon, "winter":np.where(date.dt.month.isin((11,12,1,2)),"winter","other"),
                     "pollution":pollution,"station":rows.station,
                     "density":pd.cut(rows.density,[-1,0,3,10,50]),
                     "distance":pd.cut(rows.nearest,[0,2,5,10,25,51],include_lowest=True),
                     "age":pd.cut(rows.age,[-1,1,2,4,6]), "contributors":rows["count"],
                     "evidence":pd.cut(rows.score,[0,.15,.35,.65,1],include_lowest=True)}
    reasons = {"no_compatible_forecast":int(rows.point.isna().sum()),
               "no_station_within_radius":int(rows.density.eq(0).sum()),
               "rejected_by_evidence":int((rows.point.notna()&~mask).sum()),"accepted":int(mask.sum())}
    risk = []
    for criterion in (0,*THRESHOLDS):
        trial = rows.copy()
        trial["uncertainty_aware"] = trial.point.where(eligible(trial,criterion))
        risk.append({"threshold":criterion,**metric(trial,"uncertainty_aware")})
    return {"methods_all_cases":{k:metric(rows,k) for k in methods},
            "methods_shared_cases":{k:metric(shared,k) for k in methods}, "intervals":ranges,
            "origins":rows.issue.nunique(),"targets":rows.station.nunique(),"rejections":reasons,"risk":risk,
            "groups":{name:[{"group":str(key),**metric(group,"uncertainty_aware")}
                            for key,group in rows.groupby(values,observed=True)] for name,values in group_columns.items()}}


def run(output, origins):
    output.mkdir(parents=True,exist_ok=True)
    manifest = json.loads((ROOT/"model_metadata.json").read_text())
    locations,held = manifest["stations"],set(manifest["spatial_holdout_stations"])
    historical = history_means(manifest)
    original = pd.read_parquet(origins,filters=[("split","in",["validation","calibration","test"])])
    natural = original[original.scenario.eq("natural")]
    natural = natural[natural.timestamp.dt.tz_convert("Asia/Kolkata").dt.hour.isin((6,18))]
    holdout = load_bundle(ROOT/"spatial_holdout.joblib")
    donors = sorted(holdout["stations"])
    def cases(frame,bundle,candidate_ids,target_ids):
        scored = station_predictions(frame,bundle)
        return panel(scored,locations,candidate_ids,target_ids,historical)
    validation_rows = natural[natural.split.eq("validation")]
    validation = cases(validation_rows,holdout,donors,held)
    delayed = delayed_validation(validation_rows,(2,4))
    for frame in delayed.values():
        validation += cases(frame,holdout,donors,held)
    previous_acceptance = float(eligible(materialize(validation,("distance_freshness",5,2)),.15).mean())
    grid = []
    parameters = [(name,5,2) for name in METHODS[:3]]
    parameters += [(METHODS[3],decay,2) for decay in DISTANCES]
    parameters += list(product(METHODS[4:],DISTANCES,FRESHNESS))
    for param in parameters:
        rows = materialize(validation,param)
        stats = metric(rows,"point")
        grid.append({"method":param[0],"distance_decay_km":param[1],"freshness_decay_hours":param[2],
                     "gate_availability":float(eligible(rows,.15).mean()),**stats})
    viable = [row for row in grid if row["availability"]>=.99*max(x["availability"] for x in grid)
              and row["gate_availability"]>=max(0,previous_acceptance-.02)]
    best = min(viable,key=lambda row:(row["mae"],row["rmse"]))
    policy = best["method"],best["distance_decay_km"],best["freshness_decay_hours"]
    valid = materialize(validation,policy)
    options = []
    for threshold in THRESHOLDS:
        cohort = valid.assign(accepted=valid.point.where(eligible(valid,threshold)))
        options.append({"threshold":threshold,**metric(cohort,"accepted")})
    minimum = options[0]["availability"]
    stable = [row for row in options if row["availability"]>=max(.90*minimum,.2) and row.get("mae") is not None]
    threshold = min(stable,key=lambda row:(row["mae"],-row["availability"]))["threshold"] if stable else .15
    calibration = materialize(cases(natural[natural.split.eq("calibration")],holdout,donors,held),policy)
    admitted = calibration.loc[eligible(calibration,threshold)].copy()
    residual = np.maximum.reduce([admitted.lo-admitted.actual,admitted.actual-admitted.hi,np.zeros(len(admitted))])
    admitted["residual"] = residual
    q_global = select_quantile(admitted.residual.to_numpy())
    admitted["distance_band"] = pd.cut(admitted.nearest,[0,2,5,10,25,51],include_lowest=True)
    q_distance = {str(k):select_quantile(v.residual.to_numpy()) for k,v in
                  admitted.groupby("distance_band",observed=True) if len(v)>=100}
    local_dates = admitted.valid.dt.tz_convert("Asia/Kolkata")
    admitted["season"] = np.where(local_dates.dt.month.isin((11,12,1,2)),"winter","other")
    q_season = {str(k):select_quantile(v.residual.to_numpy()) for k,v in admitted.groupby("season") if len(v)>=100}
    # Block maxima are an explicitly conservative sensitivity check for within-day dependence.
    day_peaks = admitted.groupby(local_dates.dt.floor("D")).residual.max()
    q_block = select_quantile(day_peaks.to_numpy()) if len(day_peaks)>=10 else q_global
    padding = {int(k):select_quantile(v.residual.to_numpy()) if len(v)>=100 else q_global
               for k,v in admitted.groupby("horizon")}
    for lead in range(1,7):
        padding.setdefault(lead,q_global)
    tests = {}
    test = natural[natural.split.eq("test")]
    for key,bundle,ids,wanted in [
        ("unseen_targets",holdout,donors,held),
        ("seen_targets",load_bundle(ROOT/"forecast.joblib"),sorted(locations),set(locations)-held),
    ]:
        inputs = cases(test,bundle,ids,wanted)
        rows = materialize(inputs,policy,True)
        tests[key] = summarize(rows,threshold,padding,q_global)
        tests[key]["nearest_station_failure"] = summarize(materialize(without_nearest(inputs),policy),
                                                          threshold,padding,q_global)["intervals"]["by_horizon"]
        season = pd.Series(np.where(rows.valid.dt.tz_convert("Asia/Kolkata").dt.month.isin((11,12,1,2)),
                                    "winter","other"),index=rows.index)
        distances = pd.cut(rows.nearest,[0,2,5,10,25,51],include_lowest=True).astype("str")
        for label,pad in (("distance_group",distances.map(q_distance).fillna(q_global)),
                          ("season_group",season.map(q_season).fillna(q_global)),
                          ("day_block_maximum",q_block)):
            alt = rows.assign(uncertainty_aware=rows.point.where(eligible(rows,threshold)),
                              lower=(rows.lo-pad).clip(lower=0),upper=rows.hi+pad)
            tests[key]["intervals"][label] = metric(alt,"uncertainty_aware")
        rows.to_csv(output/f"phase41_{key}_cases.csv",index=False)
    delays = {}
    matched = original[original.split.eq("test") & original.scenario.eq("delayed_arrival")]
    for delay in (0,1,2,4,6):
        cohort = matched[matched.injected_delay_hours.eq(delay)]
        rows = materialize(cases(cohort,holdout,donors,held),policy)
        delays[str(delay)] = summarize(rows,threshold,padding,q_global)
    release = dict(spatial_method=policy[0],distance_decay_km=policy[1],freshness_decay_hours=policy[2],
                   low_threshold=threshold,interval_padding=padding,calibration_version="spatial-conformal-v2")
    result = {"partitions":manifest["partitions"],"reused_test":"Phase 4 October–November benchmark was previously examined. It is a retrospective comparison, not a new independent test.",
        "availability_assumption":"Natural rows approximate historical release by measurement timestamp. Delay scenarios mask inputs before frozen feature reconstruction.",
        "selection":release,"parameter_grid":grid,"threshold_grid":options,
        "selection_protocol":"Pooled natural, two-hour and four-hour availability-masked earlier validation. Require gated availability within two percentage points of Phase 4 or better, then minimize prospective MAE.",
        "prior_policy_validation_availability":previous_acceptance,
        "calibration":{"accepted":len(admitted),"global":q_global,"by_horizon":padding,"target_coverage":.8,
                       "group_counts":admitted.groupby("horizon").size().to_dict(),
                       "distance":q_distance,"season":q_season,"day_block_maximum":q_block,"calibration_days":len(day_peaks)},
        "results":tests,"reporting_delay":delays,
        "regional_comparison":"No paired historical operational regional forecasts were established."}
    contents = json.dumps(result,indent=2,allow_nan=False)
    (output/"phase41_summary.json").write_text(contents,encoding="utf-8")
    Path("reports/spatial_evaluation_v2.json").write_text(contents,encoding="utf-8")
    for name,part in (("spatial_parameter_selection",{"grid":grid,"thresholds":options,"selected":release}),
                      ("uncertainty_calibration",result["calibration"]),
                      ("ml_contribution_evaluation",{k:{n:w[n] for n in ("methods_all_cases","methods_shared_cases")}
                                                     for k,w in tests.items()})):
        Path(f"reports/{name}.json").write_text(json.dumps(part,indent=2,allow_nan=False),encoding="utf-8")
    print(json.dumps(release,indent=2))


if __name__=="__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    run(Path("demo_assets/spatial"),ROOT/"origins-f330de5887711c22.parquet")
