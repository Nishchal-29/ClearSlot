"""Deterministic explanations from scored windows and their provenance."""


def describe_window(window, metric, *, primary):
    place = ("the shared regional grid" if window.equivalent_location_ids else
             window.location_name or window.location_id)
    start = window.start_time_ist.strftime("%d %b %H:%M")
    end = window.end_time_ist.strftime("%d %b %H:%M")
    statistic = "aggregated upper uncertainty bound" if metric == "upper_bound" else "predicted average PM2.5"
    lead = "Lowest" if primary else "Alternative with"
    return f"{place}, {start}–{end} IST. {lead} {statistic} of {getattr(window, metric):.1f} µg/m³ in this ranking."


def describe_result(payload, ranking, comparison, reason):
    if ranking is None:
        return {
            "duration_exceeds_available_window": "The activity duration exceeds the time available.",
            "forecast_coverage_incomplete": "No activity window has complete hourly forecast coverage.",
            "conservative_bounds_unavailable": "Conservative ranking requires local forecasts with complete uncertainty bounds.",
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
