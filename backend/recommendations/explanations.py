"""Deterministic explanations from scored windows and their provenance."""


def describe_window(window, metric, *, primary):
    place = ("the shared regional grid" if window.equivalent_location_ids else
             window.location_name or window.location_id)
    start = window.start_time_ist.strftime("%d %b %H:%M")
    end = window.end_time_ist.strftime("%d %b %H:%M")
    statistic = {"upper_bound":"aggregated upper uncertainty bound", "balanced_cost":"balanced ranking cost",
                 "mean_pm25":"predicted average PM2.5"}[metric]
    lead = "Lowest" if primary else "Alternative with"
    units = "" if metric == "balanced_cost" else " µg/m³"
    return f"{place}, {start}–{end} IST. {lead} {statistic} of {getattr(window, metric):.1f}{units} in this ranking."


def describe_result(payload, ranking, comparison, reason):
    if ranking is None:
        return {
            "duration_exceeds_available_window": "The activity duration exceeds the time available.",
            "forecast_coverage_incomplete": "No activity window has complete hourly forecast coverage.",
            "conservative_bounds_unavailable": "Conservative ranking requires local forecasts with complete uncertainty bounds.",
            "balanced_criteria_unavailable": "Balanced local ranking requires complete uncertainty bounds and monitoring evidence.",
            "separate_forecast_source_rankings": "The available forecasts support separate rankings for different sources or source patterns.",
        }[reason]
    activity = payload.activity_type.replace("_", " ")
    parts = [f"{payload.duration_minutes}-minute {activity} window. {ranking.recommendation.explanation}"]
    if ranking.forecast_source == "regional_api_fallback":
        parts.append("The estimate represents a regional model grid. Venues in the same grid share the time recommendation.")
    if ranking.uncertainty_overlap:
        parts.append("The heuristic bounds overlap with another window. The forecasts do not clearly distinguish the alternatives.")
    if comparison and comparison.predicted_reduction_percent is not None:
        reduction = comparison.predicted_reduction_percent
        direction = "lower" if reduction >= 0 else "higher"
        parts.append(f"Predicted mean PM2.5 is {abs(reduction):.1f}% {direction} than the original plan.")
    return " ".join(parts)
