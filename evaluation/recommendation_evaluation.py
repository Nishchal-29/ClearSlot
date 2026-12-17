"""Retrospective decision evaluation on the existing October–November spatial benchmark."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
import json
from math import exp, fsum, isfinite
from pathlib import Path
from statistics import mean, median

import pandas as pd

from backend.recommendations.windows import candidate_grids, integrate
from backend.spatial.config import load_spatial
from backend.spatial.geo import haversine
from evaluation.spatial_evaluation import ROOT

CASES = Path("demo_assets/spatial/phase41_unseen_targets_cases.csv")
OUTPUT = Path("demo_assets/recommendations")
DATA = "data/processed/north-india-2025-2026.parquet"
SIZES = (1, 2, 3)
BASELINES = ("earliest_feasible", "original_plan", "spatial_persistence", "offline_oracle")


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, allow_nan=False, ensure_ascii=True), encoding="utf-8")


@dataclass(frozen=True)
class Candidate:
    station: str
    lead: int
    actual: float
    actual_peak: float
    ml: float | None
    ml_peak: float | None
    persistence: float | None
    evidence: float | None


def persistence_table(issues, stations, targets, policy):
    """Use only donor PM2.5 available by origin under the historical availability proxy."""
    donors = sorted(set(stations) - targets)
    history = pd.read_parquet(DATA, columns=["station_id", "timestamp", "pm25"],
                              filters=[("station_id", "in", donors)])
    history = history.dropna(subset=["pm25"]).sort_values("timestamp")
    nearest = {key: [(donor, distance) for donor in donors if .05 <= (distance := haversine(
        stations[key]["latitude"], stations[key]["longitude"],
        stations[donor]["latitude"], stations[donor]["longitude"])) <= policy.search_radius_km]
        for key in targets}
    samples = {}
    for donor, group in history.groupby("station_id"):
        sampled = group.set_index("timestamp").reindex(issues, method="ffill")
        last = pd.Series(group.timestamp.array, index=group.timestamp).reindex(issues, method="ffill")
        samples[donor] = dict(zip(issues, zip(sampled.pm25, (issues - last).dt.total_seconds() / 3600)))
    result = {}
    for issue in issues:
        for venue, neighbors in nearest.items():
            weighted = []
            for donor, distance in neighbors:
                if donor not in samples:
                    continue
                concentration, age = samples[donor][issue]
                if isfinite(concentration) and 0 <= age <= policy.max_observation_age_hours:
                    weight = exp(-distance / policy.distance_decay_km - age / policy.freshness_decay_hours)
                    weighted.append((weight, donor, concentration))
            chosen = sorted(weighted, key=lambda row: (-row[0], row[1]))[:policy.max_contributing_stations]
            weights = fsum(row[0] for row in chosen)
            if weights:
                result[issue, venue] = fsum(w * value for w, _, value in chosen) / weights
    return result


def build_candidates(rows, duration, persistence, policy):
    for station, points in rows.items():
        for grid in candidate_grids(tuple(range(1, 7)), duration):
            if not all(lead in points for lead in grid):
                continue
            selected = [points[lead] for lead in grid]
            truth = [row.actual for row in selected]
            ml = [row.point for row in selected]
            usable = all(isfinite(row.point) and row.strongest >= policy.minimum_raw_weight
                         and row.score >= policy.low_threshold for row in selected)
            yield Candidate(station, grid[0], integrate(truth) / duration, max(truth),
                            integrate(ml) / duration if usable else None, max(ml) if usable else None,
                            persistence.get(station), min(row.score for row in selected) if usable else None)


def pair_accuracy(candidates):
    agree = total = 0
    for left, right in combinations(candidates, 2):
        actual = left.actual - right.actual
        if actual == 0:
            continue
        predicted = left.ml - right.ml
        agree += .5 if predicted == 0 else float((actual > 0) == (predicted > 0))
        total += 1
    return agree, total


def outcome(candidates, anchor, duration):
    original = next((row for row in candidates if row.station == anchor and row.lead == 1), None)
    shared = [row for row in candidates if row.ml is not None and row.persistence is not None]
    if not shared:
        return None
    earliest = min(shared, key=lambda row: (row.lead, row.station))
    if original not in shared:
        original = None
    persistence = min(shared, key=lambda row: (row.persistence, row.lead, row.station))
    oracle = min(shared, key=lambda row: (row.actual, row.actual_peak, row.lead, row.station))
    ml = min(shared, key=lambda row: (row.ml, row.ml_peak, -row.evidence, row.lead, row.station))
    agrees, pairs = pair_accuracy(shared)
    return dict(ml=ml, earliest_feasible=earliest, original_plan=original, spatial_persistence=persistence,
                offline_oracle=oracle, duration=duration, shared_windows=len(shared), agrees=agrees, pairs=pairs,
                high_pollution=bool(earliest.actual >= 150))


def summarize(cases):
    evaluated = [case["result"] for case in cases if case["result"]]
    ml_only = [case for case in cases if case["model_available"]]
    potential = sum(case["potential"] for case in cases)
    truth = sum(case["truth_windows"] for case in cases)
    ml_windows = sum(case["ml_windows"] for case in cases)
    shared = sum(result["shared_windows"] for result in evaluated)
    ratios = lambda values: mean(values) if values else None
    regrets = [row["ml"].actual - row["offline_oracle"].actual for row in evaluated]
    pairs = sum(row["pairs"] for row in evaluated)
    comparisons = {}
    for name in BASELINES:
        paired = [(row["ml"], row[name]) for row in evaluated if row[name] is not None]
        relative = [(base.actual - chosen.actual) * 100 / base.actual for chosen, base in paired if base.actual > 0]
        baseline_total = fsum(base.actual for _, base in paired)
        total_gain = fsum(base.actual - chosen.actual for chosen, base in paired)
        comparisons[name] = dict(
            paired_requests=len(paired), average_actual_pm25=ratios([base.actual for _, base in paired]),
            recommended_actual_pm25=ratios([chosen.actual for chosen, _ in paired]),
            cohort_actual_reduction_percent=100 * total_gain / baseline_total if baseline_total else None,
            mean_actual_reduction_percent=ratios(relative),
            median_actual_reduction_percent=median(relative) if relative else None,
            median_actual_reduction_ug_m3=median(base.actual - chosen.actual for chosen, base in paired) if paired else None,
            percent_improving=ratios([100 * (chosen.actual < base.actual) for chosen, base in paired]),
            mean_peak_reduction_ug_m3=ratios([base.actual_peak - chosen.actual_peak for chosen, base in paired]),
        )
    return dict(requests=len(cases), matched_requests=len(evaluated), potential_windows=potential,
                windows_with_truth=truth, windows_with_ml=ml_windows, matched_windows=shared,
                recommendation_availability=len(ml_only) / len(cases) if cases else None,
                matched_availability=len(evaluated) / len(cases) if cases else None,
                forecast_window_coverage=ml_windows / truth if truth else None,
                forecast_window_rejection_rate=1 - ml_windows / truth if truth else None,
                constraint_satisfaction_rate=ratios([float(row["ml"].lead >= 1 and
                    row["ml"].lead + row["duration"] <= 6 and row["ml"].station in case["venues"])
                    for case in cases if (row := case["result"])]),
                actual_pm25_mean=ratios([row["ml"].actual for row in evaluated]),
                actual_peak_mean=ratios([row["ml"].actual_peak for row in evaluated]),
                mean_regret=ratios(regrets), median_regret=median(regrets) if regrets else None,
                ranking_pair_accuracy=sum(row["agrees"] for row in evaluated) / pairs if pairs else None,
                comparisons=comparisons)


def run():
    policy = load_spatial("configs/spatial.yaml")
    manifest = json.loads((ROOT / "model_metadata.json").read_text(encoding="utf-8"))
    stations = manifest["stations"]
    targets = set(manifest["spatial_holdout_stations"])
    rows = pd.read_csv(CASES, parse_dates=["issue", "valid"])
    if not set(rows.station).issubset(targets) or not ((rows.valid - rows.issue).dt.total_seconds() / 3600 == rows.horizon).all():
        raise ValueError("Unexpected target stations or alignment in the spatial benchmark")
    issues = pd.DatetimeIndex(sorted(rows.issue.unique()))
    persistence = persistence_table(issues, stations, targets, policy)
    venues = {}
    for anchor in sorted(targets):
        site = stations[anchor]
        nearest = sorted(targets - {anchor}, key=lambda key: (haversine(site["latitude"], site["longitude"],
            stations[key]["latitude"], stations[key]["longitude"]), key))
        venues[anchor] = [anchor, *nearest][:max(SIZES)]
    cases = []
    for issue, group in rows.groupby("issue"):
        points = defaultdict(dict)
        for row in group.itertuples(index=False):
            points[row.station][row.horizon] = row
        persistent = {target: persistence.get((issue, target)) for target in targets}
        for duration in SIZES:
            pool = list(build_candidates(points, duration, persistent, policy))
            for anchor, locations in venues.items():
                for count in SIZES:
                    selected = locations[:count]
                    candidates = [row for row in pool if row.station in selected]
                    available = sum(row.ml is not None for row in candidates)
                    cases.append(dict(issue=issue, venues=selected, venue_count=count, duration=duration,
                                      potential=count * (6 - duration), truth_windows=len(candidates),
                                      ml_windows=available, model_available=bool(available),
                                      result=outcome(candidates, anchor, duration)))
    duration_groups = {str(i): summarize([row for row in cases if row["duration"] == i]) for i in SIZES}
    venue_groups = {str(i): summarize([row for row in cases if row["venue_count"] == i]) for i in SIZES}
    report = dict(
        evaluation_type="retrospective_reuse_of_phase41_benchmark",
        benchmark=str(CASES.as_posix()), issue_count=len(issues), date_range=[str(issues[0]), str(issues[-1])],
        target_stations=sorted(targets),
        protocol="Frozen geographical holdout results. All held-out stations are excluded from donor supply. "
                 "No recommendation tuning or independent test claim. Station readings proxy venue concentrations. "
                 "Requests use a fixed anchor and its nearest held-out neighbors. The original plan is anchor at lead 1. "
                 "Paired results use identical complete truth, eligible ML and available persistence windows. "
                 "Persistence uses the last available donor readings weighted by distance and age without ML. "
                 "Historical measurements use observation time as an availability proxy. The oracle uses future truth offline. "
                 "High-pollution strata use the earliest matched window's observed mean of at least 150 ug/m3.",
        overall=summarize(cases), by_duration_hours=duration_groups, by_candidate_venue_count=venue_groups,
        by_high_pollution={"at_least_150": summarize([c for c in cases if c["result"] and c["result"]["high_pollution"]]),
                           "below_150": summarize([c for c in cases if c["result"] and not c["result"]["high_pollution"]])},
        by_selected_start_lead={str(i): summarize([c for c in cases if c["result"] and c["result"]["ml"].lead == i])
                                for i in range(1, 6)},
    )
    save(Path("reports/recommendation_evaluation.json"), report)
    save(OUTPUT / "baseline_comparison.json", report["overall"]["comparisons"])
    save(OUTPUT / "duration_analysis.json", duration_groups)
    save(OUTPUT / "regret_analysis.json", [
        {"issue": case["issue"].isoformat(), "anchor_station": case["venues"][0],
         "duration_hours": case["duration"], "venue_count": case["venue_count"],
         "regret_ug_m3": case["result"]["ml"].actual - case["result"]["offline_oracle"].actual}
        for case in cases if case["result"]
    ])
    print(json.dumps({k: report["overall"][k] for k in ("requests", "matched_requests", "actual_pm25_mean",
                     "mean_regret", "median_regret", "ranking_pair_accuracy")}))


if __name__ == "__main__":
    run()
