"""Source-compatible deterministic ranking and original-plan comparison."""

from collections import defaultdict
from .multi_criteria import cost_breakdown, decomposed_quality, pareto_indices
from .schemas import OriginalComparison, Ranking

LOCAL = "local_ml_estimate"
REGIONAL = "regional_api_fallback"
MIXED = "mixed"


def order(window, metric):
    return (getattr(window, metric), window.peak_pm25, -window.forecast_completeness,
            -(window.min_evidence_score or 0), window.start_time, window.location_id)


def group_key(window, series, points):
    regional = series.regional
    provider = (regional.provider, regional.model, regional.resolution_km) if regional else ()
    if window.forecast_source == LOCAL:
        versions = sorted({point.model_version or "unknown" for at, point in points.items()
                           if window.start_time <= at <= window.end_time})
        return (LOCAL, *versions)
    if window.forecast_source == REGIONAL:
        return (REGIONAL, *provider)
    pattern = tuple((point.source, point.model_version) for at, point in sorted(points.items())
                    if window.start_time <= at <= window.end_time)
    return (MIXED, window.location_id, provider, pattern)


def grid_key(series):
    regional = series.regional
    if regional:
        return regional.grid_latitude, regional.grid_longitude
    return (series.location_id,)


def collapse_equivalent_grids(windows, series):
    buckets = defaultdict(list)
    for window in windows:
        buckets[grid_key(series[window.location_id]), window.start_time].append(window)
    candidates = []
    for members in buckets.values():
        ordered = sorted(members, key=lambda row: row.location_id)
        representative = ordered[0]
        if len(ordered) > 1:
            representative = representative.model_copy(update={
                "equivalent_location_ids": [row.location_id for row in ordered],
            })
        candidates.append(representative)
    return candidates


def overlap(left, right):
    if left.lower_bound is None or right.lower_bound is None:
        return None
    width = min(left.upper_bound - left.lower_bound, right.upper_bound - right.lower_bound)
    shared = min(left.upper_bound, right.upper_bound) - max(left.lower_bound, right.lower_bound)
    return shared >= width / 2


def compare_original(plan, original, key, recommendation, best_key, series):
    if plan is None:
        return None
    if original is None:
        return OriginalComparison(original_plan=plan, status="original_unavailable", reason="missing_original_forecast")
    result = dict(original_plan=plan, original_mean_pm25=original.mean_pm25)
    if recommendation is None:
        return OriginalComparison(**result, status="recommendation_unavailable", reason="no_single_recommendation")
    if key != best_key or original.forecast_source == MIXED:
        return OriginalComparison(**result, status="comparison_limited", reason="incompatible_forecast_sources")
    if (original.forecast_source == REGIONAL and original.start_time == recommendation.start_time
        and original.location_id != recommendation.location_id
        and grid_key(series[original.location_id]) == grid_key(series[recommendation.location_id])):
        return OriginalComparison(**result, status="comparison_limited", reason="same_regional_grid_and_window")
    reduction = original.mean_pm25 - recommendation.mean_pm25
    return OriginalComparison(**result, status="comparable", absolute_reduction=reduction,
                              predicted_reduction_percent=reduction / original.mean_pm25 * 100
                              if original.mean_pm25 else None,
                              reason=None if original.mean_pm25 else "zero_original_concentration")


def decision_features(window, policy):
    missing = []
    if window.uncertainty_width is None:
        missing.append("uncertainty_bounds")
    if window.forecast_source != LOCAL or window.min_evidence_score is None:
        missing.append("local_monitoring_evidence")
    window.missing_decision_criteria = missing
    if window.forecast_source == LOCAL:
        window.decomposed_quality_deficit = decomposed_quality(
            window.max_observation_age_hours, window.weighted_mean_station_distance_km,
            window.mean_effective_station_count, policy.monitoring_quality)
        window.score_breakdown = cost_breakdown(window.mean_pm25, window.peak_pm25, window.lower_bound,
            window.upper_bound, None if window.min_evidence_score is None else 1-window.min_evidence_score,
            policy.balanced)
        if window.score_breakdown:
            window.ranking_weights = policy.balanced
            window.balanced_cost = window.score_breakdown.total


def rank_group(windows, metric, strategy, series, top_k, policy, requested):
    from .explanations import describe_window

    source = windows[0].forecast_source
    candidates = collapse_equivalent_grids(windows, series) if source == REGIONAL else windows
    ranked = sorted(candidates, key=lambda window: order(window, metric))
    comparisons = [overlap(ranked[0], other) for other in ranked[1:]]
    has_overlap = any(value is True for value in comparisons)
    evaluated_bounds = any(value is not None for value in comparisons)
    strength = ("equivalent_grid" if ranked[0].equivalent_location_ids else "overlapping_bounds" if has_overlap
                else "nonoverlapping_bounds" if evaluated_bounds else "single_window" if len(ranked) == 1
                else "point_estimate_only")
    warnings = []
    if source == REGIONAL:
        warnings.append("regional_grid_estimates_do_not_resolve_ground_level_differences")
    if source == MIXED:
        warnings.append("mixed_source_windows_are_ranked_only_with_the_same_venue_and_source_pattern")
    if has_overlap:
        warnings.append("heuristic_uncertainty_bounds_overlap")
    if requested != strategy:
        warnings.append("balanced_criteria_unavailable_point_estimate_ranking_used")
    objectives = [(row.mean_pm25,row.peak_pm25,row.uncertainty_width,1-row.min_evidence_score)
                  if source == LOCAL and row.score_breakdown else None if source == LOCAL
                  else (row.mean_pm25,row.peak_pm25) for row in ranked]
    front = pareto_indices(objectives) if policy.pareto_enabled else set()
    choices = [row.model_copy(update={"ranking_score": getattr(row, metric),
                     "is_pareto_optimal": index in front if policy.pareto_enabled and objectives[index] else None,
                     "explanation": describe_window(row, metric, primary=index == 0)})
               for index, row in enumerate(ranked)]
    tradeoffs = {}
    for label, field, direction in (("lowest_pollution","mean_pm25",1),
            ("lowest_uncertainty_upper_bound","upper_bound",1),
            ("strongest_monitoring_evidence","min_evidence_score",-1),
            ("balanced_recommendation","balanced_cost",1)):
        if label != "lowest_pollution" and source != LOCAL:
            continue
        available = [row for row in choices if getattr(row,field) is not None]
        if available:
            tradeoffs[label] = min(available, key=lambda row: (direction*getattr(row,field),
                row.peak_pm25,row.start_time,row.location_id)).candidate_id
    return Ranking(forecast_source=source, ranking_metric=metric, ranking_strategy_used=strategy,
                   comparison_strength=strength, uncertainty_overlap=has_overlap if evaluated_bounds else None,
                   ranking_warnings=warnings, recommendation=choices[0], alternatives=choices[1:top_k+1],
                   eligible_window_count=len(windows), comparison_matrix=choices,
                   pareto_optimal_windows=[row for row in choices if row.is_pareto_optimal],
                   tradeoff_choices=tradeoffs, requested_ranking_strategy=requested,
                   effective_ranking_strategy=strategy,
                   missing_decision_criteria=sorted({item for row in choices for item in row.missing_decision_criteria}))
