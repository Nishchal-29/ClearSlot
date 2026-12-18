"""Resolve one spatial batch and optimize over the resulting hourly arrays."""

from collections import defaultdict
from time import perf_counter

from backend.schemas import IST, hour, utc
from backend.spatial.schemas import LocationRequest

from .explanations import describe_result
from .multi_criteria import load_decision_policy
from .ranking import LOCAL, MIXED, REGIONAL, compare_original, decision_features, group_key, rank_group
from .schemas import RecommendationResponse, RejectedWindow
from .windows import candidate_grids, score_window, times


async def recommend(payload, spatial):
    started = perf_counter()
    decision = load_decision_policy()
    now = utc(spatial.services.clock())
    issue = hour(now)
    policy = spatial.settings
    if len(payload.locations) > policy.batch_size:
        raise ValueError("Location request exceeds the configured batch limit")
    temporal = payload.temporal()
    targets = temporal.targets(now, min(12, policy.maximum_target_count), policy.max_forecast_horizon_hours)
    grids = list(candidate_grids(targets, payload.duration_minutes // 60))
    if grids:
        requests = [LocationRequest(**venue.model_dump(), **temporal.model_dump()) for venue in payload.locations]
        forecasts = await spatial.batch(requests, now=now)
        series = {row.location_id: row for row in forecasts}
    else:
        series = {}

    groups = defaultdict(list)
    rejected = []
    warnings = set()
    original = original_key = None
    plan = payload.original_plan
    metric = "upper_bound" if payload.ranking_strategy == "conservative" else "mean_pm25"
    for forecast in series.values():
        warnings.update(forecast.warnings)
        by_time = {utc(point.valid_at): point for point in forecast.forecasts}
        for grid in grids:
            window = score_window(forecast, grid, by_time)
            if isinstance(window, RejectedWindow):
                rejected.append(window)
                continue
            key = group_key(window, forecast, by_time)
            if plan and plan.location_id == window.location_id and plan.start_time == window.start_time:
                original, original_key = window, key
            decision_features(window, decision)
            if metric == "upper_bound" and (window.forecast_source != LOCAL or window.upper_bound is None):
                rejected.append(RejectedWindow(
                    **times(window.location_id, window.start_time, window.end_time), forecast_completeness=1,
                    reason="source_incompatible" if window.forecast_source != LOCAL else "ranking_metric_unavailable",
                    details=[window.forecast_source],
                    explanation="Conservative ranking requires local ML estimates with bounds at every timestamp.",
                ))
                continue
            if payload.ranking_strategy == "balanced" and window.forecast_source == LOCAL and window.balanced_cost is None:
                rejected.append(RejectedWindow(**times(window.location_id, window.start_time, window.end_time),
                    forecast_completeness=1, reason="ranking_metric_unavailable",
                    details=window.missing_decision_criteria or ["invalid_balanced_inputs"],
                    explanation="Balanced local ranking requires valid uncertainty bounds and monitoring evidence."))
                continue
            groups[key].append(window)

    rankings = []
    for key, windows in groups.items():
        strategy = payload.ranking_strategy
        if strategy == "balanced":
            strategy = "balanced" if key[0] == LOCAL else "lowest_predicted_pollution"
        objective = "balanced_cost" if strategy == "balanced" else metric
        ranked = rank_group(windows, objective, strategy, series, payload.top_k, decision, payload.ranking_strategy)
        ranked.original_plan_comparison = compare_original(plan, original, original_key, ranked.recommendation, key, series)
        rankings.append(ranked)
        warnings.update(ranked.ranking_warnings)
    overall = rankings[0] if len(rankings) == 1 and rankings[0].forecast_source != MIXED else None
    unavailable = None
    scope = "unavailable"
    if overall:
        scope = ("comparable_local_forecasts" if overall.forecast_source == LOCAL else
                 "comparable_regional_forecasts")
        status = "partial_success" if rejected else "success"
    elif rankings:
        status, scope, unavailable = "comparison_limited", "separate_rankings", "separate_forecast_source_rankings"
        warnings.add("no_cross_source_winner")
    elif not grids:
        status, unavailable = "no_feasible_window", "duration_exceeds_available_window"
    elif any(row.reason != "forecast_unavailable" for row in rejected):
        status, unavailable = "comparison_limited", ("balanced_criteria_unavailable" if
            payload.ranking_strategy == "balanced" else "conservative_bounds_unavailable")
    else:
        status, unavailable = "insufficient_forecast_data", "forecast_coverage_incomplete"
    comparison = (overall.original_plan_comparison if overall else
                  compare_original(plan, original, original_key, None, None, series))
    return RecommendationResponse(
        status=status, comparison_scope=scope, activity_type=payload.activity_type,
        duration_minutes=payload.duration_minutes, forecast_mode=payload.forecast_mode,
        ranking_strategy=payload.ranking_strategy, ranking_strategy_used=overall.ranking_strategy_used if overall else None,
        ranking_metric=overall.ranking_metric if overall else None,
        comparison_strength=overall.comparison_strength if overall else None,
        uncertainty_overlap=overall.uncertainty_overlap if overall else None,
        earliest_start=payload.earliest_start, latest_end=payload.latest_end,
        earliest_start_ist=payload.earliest_start.astimezone(IST), latest_end_ist=payload.latest_end.astimezone(IST),
        requested_at=now, forecast_issue_at=issue, generated_at=utc(spatial.services.clock()),
        recommendation=overall.recommendation if overall else None,
        alternatives=overall.alternatives if overall else [], rankings=rankings,
        original_plan_comparison=comparison, forecast_series=list(series.values()),
        evaluated_window_count=len(grids) * len(payload.locations),
        eligible_window_count=sum(map(len, groups.values())), rejected_windows=rejected, warnings=sorted(warnings),
        unavailable_reason=unavailable, explanation=describe_result(payload, overall, comparison, unavailable),
        processing_ms=round((perf_counter() - started) * 1000, 2),
        ranking_policy_version=decision.version, preferred_ranking_strategy=decision.preferred_strategy,
        requested_ranking_strategy=payload.ranking_strategy,
        effective_ranking_strategy=overall.ranking_strategy_used if overall else None,
        comparison_limitations=sorted({item for group in rankings for item in group.ranking_warnings}
                                      | ({"no_cross_source_winner"} if rankings and not overall else set())),
        missing_decision_criteria=sorted({item for group in rankings for item in group.missing_decision_criteria}
            | {item for row in rejected if row.reason == "ranking_metric_unavailable" for item in row.details}),
        comparison_matrix=[row for group in rankings for row in group.comparison_matrix],
        pareto_optimal_windows=[row for group in rankings for row in group.pareto_optimal_windows],
    )
