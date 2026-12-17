"""Compare Phase 5.1 decisions on fixed, causally reconstructed spatial panels."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations, product
import json
from math import isfinite
from statistics import mean, median

import numpy as np
import pandas as pd

from backend.recommendations.multi_criteria import decomposed_quality, load_decision_policy
from backend.recommendations.windows import candidate_grids, integrate
from backend.spatial.config import load_spatial
from backend.spatial.geo import haversine
from evaluation.recommendation_evaluation import OUTPUT, ROOT, SIZES, persistence_table, save
from evaluation.spatial_evaluation import station_predictions
from evaluation.spatial_optimization import delayed_validation, panel, weighted, without_nearest
from ML.models import load_bundle
from pathlib import Path

LEADS = tuple(range(1,7))
NAMES = ("earliest", "persistence", "lowest_predicted_pollution", "conservative",
         "balanced_composite", "balanced_decomposed", "oracle")


@dataclass(frozen=True)
class Window:
    station: str
    lead: int
    truth: float
    truth_peak: float
    prediction: float
    peak: float
    ceiling: float
    width: float
    evidence: float
    quality: float
    persistence: float
    distance: float
    age: float

    def weighted(self, p, u, q, *, decomposed=False):
        return self.prediction + p*(self.peak-self.prediction) + u*self.width + q*(
            self.quality if decomposed else 1-self.evidence)


def enrich(panels, spatial):
    ranking = spatial.spatial_method, spatial.distance_decay_km, spatial.freshness_decay_hours
    frames = []
    for frame,array in panels:
        out = weighted(array,*ranking)
        distances,ages = [np.take_along_axis(a,out["order"],axis=1) for a in array[:2]]
        out["distance"] = np.sum(np.where(out["weights"]>0,distances,0)*out["weights"],axis=1)
        out["max_age"] = np.max(np.where(out["weights"]>0,np.nan_to_num(ages),0),axis=1)
        frames.append(frame.assign(**{k:v for k,v in out.items() if k not in ("weights","order")}))
    return pd.concat(frames,ignore_index=True)


def slab(rows, persistence, venues, spatial, policy):
    result = []
    for issue, series in rows.groupby("issue",sort=True):
        timeline = defaultdict(dict)
        for point in series.itertuples(index=False):
            timeline[point.station][point.horizon] = point
        for duration in SIZES:
            pool = []
            for station, points in timeline.items():
                for grid in candidate_grids(LEADS,duration):
                    if not all(lead in points for lead in grid):
                        continue
                    ordinates = [points[lead] for lead in grid]
                    if not all(isfinite(row.point) and row.strongest>=spatial.minimum_raw_weight
                               and row.score>=spatial.low_threshold for row in ordinates):
                        continue
                    truth = [row.actual for row in ordinates]
                    median_values = [row.point for row in ordinates]
                    low = integrate([max(0,row.lo-spatial.interval_padding.get(row.horizon,0)) for row in ordinates])/duration
                    hi = integrate([row.hi+spatial.interval_padding.get(row.horizon,0) for row in ordinates])/duration
                    center = integrate(median_values)/duration
                    if not 0 <= low <= center <= hi:
                        continue
                    distance = mean(row.distance for row in ordinates)
                    age = max(row.max_age for row in ordinates)
                    quality = decomposed_quality(age,distance,mean(row.effective for row in ordinates),
                                                 policy.monitoring_quality)
                    pool.append(Window(station,grid[0],integrate(truth)/duration,max(truth),center,max(median_values),
                        hi,hi-low,min(row.score for row in ordinates),quality,
                        persistence.get((issue,station),float("nan")),distance,age))
            for anchor, nearby in venues.items():
                for count in SIZES:
                    ids = nearby[:count]
                    result.append(((issue,duration,anchor,count),[row for row in pool if row.station in ids]))
    return dict(result)


def statistics(requests, objective, *, rank=True):
    actual, peak, regrets, base, improvement, ratios = [], [], [], [], [], []
    correct = pairs = constraint_count = 0
    picks = {}
    for key, all_rows in requests.items():
        _,duration,_,_ = key
        rows = [row for row in all_rows if isfinite(row.persistence)]
        if not rows:
            continue
        win = min(rows,key=lambda w:(objective(w),w.peak,-w.evidence,w.lead,w.station))
        baseline = min(rows,key=lambda w:(w.persistence,w.lead,w.station))
        oracle = min(rows,key=lambda w:w.truth)
        picks[key] = (win.station,win.lead)
        actual.append(win.truth); peak.append(win.truth_peak); base.append(baseline.truth)
        regrets.append(win.truth-oracle.truth); improvement.append(win.truth<baseline.truth)
        if baseline.truth > 0:
            ratios.append(100*(baseline.truth-win.truth)/baseline.truth)
        constraint_count += int(1<=win.lead and win.lead+duration<=6)
        if rank:
            for left,right in combinations(rows,2):
                observed = left.truth-right.truth
                if observed:
                    p,q = objective(left),objective(right)
                    correct += .5 if p==q else float((p<q)==(observed<0))
                    pairs += 1
    n = len(picks)
    p90 = float(np.quantile(regrets,.9)) if n else None
    return dict(requests=len(requests), matched=n, recommendation_availability=n/len(requests) if requests else None,
                ml_window_availability=sum(bool(rows) for rows in requests.values())/len(requests) if requests else None,
                mean_actual_pm25=mean(actual) if n else None, median_actual_pm25=median(actual) if n else None,
                mean_actual_peak_pm25=mean(peak) if n else None, mean_regret=mean(regrets) if n else None,
                median_regret=median(regrets) if n else None, p90_regret=p90,
                worst_decile_mean_regret=mean(sorted(regrets)[-max(1,int(np.ceil(n*.1))):]) if n else None,
                pairwise_ranking_accuracy=correct/pairs if pairs else None,
                constraint_satisfaction_rate=constraint_count/n if n else None,
                percentage_improving_over_persistence=100*mean(improvement) if n else None,
                cohort_reduction_percent=100*(sum(base)-sum(actual))/sum(base) if sum(base) else None,
                mean_paired_reduction_percent=mean(ratios) if ratios else None,
                median_paired_reduction_percent=median(ratios) if ratios else None),picks,regrets


def run():
    policy = load_decision_policy()
    spatial = load_spatial("configs/spatial.yaml")
    weights = policy.balanced
    default = tuple(weights.model_dump().values())
    manifest = json.loads((ROOT/"model_metadata.json").read_text())
    sites, held = manifest["stations"],set(manifest["spatial_holdout_stations"])
    bundle = load_bundle(ROOT/"spatial_holdout.joblib")
    donors = sorted(bundle["stations"])
    assert not held.intersection(donors)
    cohorts = {i:[i,*sorted(held-{i}, key=lambda j:(haversine(sites[i]["latitude"],sites[i]["longitude"],
               sites[j]["latitude"],sites[j]["longitude"]),j))][:3] for i in sorted(held)}
    origins = pd.read_parquet(ROOT/"origins-f330de5887711c22.parquet",
                              filters=[("split","in",["validation","test"]),("scenario","==","natural")])
    origins = origins.loc[origins.timestamp.dt.tz_convert("Asia/Kolkata").dt.hour.isin((6,18))]
    # The persistence baseline needs no model outputs or future donor readings.
    persistence = persistence_table(pd.DatetimeIndex(sorted(origins.timestamp.unique())),sites,held,spatial)
    historical = pd.DataFrame(index=range(24),columns=donors,dtype=float)

    def inputs(frame):
        return panel(station_predictions(frame,bundle),sites,donors,held,historical)

    def requests(panels):
        return slab(enrich(panels,spatial),persistence,cohorts,spatial,policy)

    validation_origins = origins.loc[origins.split.eq("validation")]
    validation = requests(inputs(validation_origins))
    selected_validation = statistics(validation,lambda w:w.weighted(*default))[0]
    search = []
    for p,u,q in product((0,.1,.25,.5),(0,.1,.25,.5),(0,10,20,40)):
        m,_,_ = statistics(validation,lambda w:w.weighted(p,u,q),rank=False)
        search.append(dict(peak=p,uncertainty=u,evidence=q,**m))
    decomp_validation = statistics(validation,lambda w:w.weighted(*default,decomposed=True))[0]
    natural_test = inputs(origins.loc[origins.split.eq("test")])
    benchmark = requests(natural_test)
    objectives = dict(zip(NAMES,(lambda w:(w.lead,w.station),lambda w:(w.persistence,w.lead,w.station),
        lambda w:w.prediction, lambda w:w.ceiling,lambda w:w.weighted(*default),
        lambda w:w.weighted(*default,decomposed=True),lambda w:w.truth)))
    results, picks, regret = {},{},{}
    for label,objective in objectives.items():
        results[label],picks[label],regret[label] = statistics(benchmark,objective)
    reference = picks["balanced_composite"]
    missing = requests(without_nearest(natural_test))
    delayed = delayed_validation(validation_origins,(2,4))
    method = objectives["balanced_composite"]
    ablations = {name:statistics(benchmark,objective)[0] for name,objective in (
        ("mean_only", objectives["lowest_predicted_pollution"]),("mean_peak",lambda w:w.weighted(default[0],0,0)),
        ("mean_peak_uncertainty",lambda w:w.weighted(default[0],default[1],0)),
        ("composite",method),("decomposed",objectives["balanced_decomposed"]))}
    missing_metrics, missing_picks,_ = statistics(missing,method)
    shared = reference.keys() & missing_picks.keys()
    stress = dict(
        nearest_donor_removed=missing_metrics | {"common_requests":len(shared),
            "selection_stability":mean(reference[k]==missing_picks[k] for k in shared) if shared else None},
        validation_delay_hours={str(delay):statistics(requests(inputs(frame)),method)[0] for delay,frame in delayed.items()},
        uncertainty_width_scale={str(scale):statistics(benchmark,lambda w:w.weighted(
            default[0],default[1]*scale,default[2]))[0] for scale in (.5,1,1.5,2)},
        distance_bands={name:statistics({key:[w for w in rows if low<=w.distance<high]
            for key,rows in benchmark.items()},method)[0] for name,low,high in (
                ("under_5_km",0,5),("5_to_15_km",5,15),("15_km_plus",15,100))},
        observation_age_bands={name:statistics({key:[w for w in rows if low<=w.age<high]
            for key,rows in benchmark.items()},method)[0] for name,low,high in (
                ("under_2_hours",0,2),("2_to_4_hours",2,4),("4_hours_plus",4,7))},
        duration_hours={str(n):statistics({key:rows for key,rows in benchmark.items() if key[1]==n},method)[0] for n in SIZES})
    report = dict(protocol="Previously examined October–November benchmark. Replayed frozen spatial holdout model "
        "with every held-out site excluded from donors. Complete observations and common predictions define matched "
        "populations. Earlier chronological validation is used for the coefficient grid and delay experiments.",
        policy=policy.model_dump(), results=results, regret_distributions=regret, stress=stress,
        validation_default=selected_validation, validation_decomposed=decomp_validation)
    save(Path("reports/multi_criteria_evaluation.json"),report)
    save(Path("reports/ranking_ablation.json"),{"ablation":ablations,"stress":stress})
    save(OUTPUT/"strategy_comparison.json",{"protocol":report["protocol"],"results":results})
    save(OUTPUT/"ranking_sensitivity.json",{"selected":weights.model_dump(),
        "selection_rule":"Minimize mean regret on earlier validation among settings with all three penalties active",
        "initial_weights":{"peak_penalty_weight":.25,"uncertainty_penalty_weight":.25,"evidence_penalty_scale":20},
        "validation_grid":search,
                                           "uncertainty_width_scale":stress["uncertainty_width_scale"]})
    save(OUTPUT/"ablation_results.json",{"ablation":ablations,"stress":stress})
    print(json.dumps({name:(row["matched"],row["mean_regret"],row["cohort_reduction_percent"])
                      for name,row in results.items()}))


if __name__=="__main__":
    run()
