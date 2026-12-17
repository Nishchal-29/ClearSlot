"""Generate complete windows and integrate timestamp-indexed concentration estimates."""

from math import fsum, isfinite
from uuid import NAMESPACE_URL, uuid5

from backend.schemas import IST

from .schemas import ActivityWindow, RejectedWindow
from .multi_criteria import summarize_monitoring

def candidate_grids(targets, duration_hours):
    for index in range(len(targets) - duration_hours):
        yield targets[index:index + duration_hours + 1]


def integrate(values):
    """Trapezoidal PM2.5 concentration-time integral for consecutive hourly samples."""
    return fsum((left + right) / 2 for left, right in zip(values, values[1:]))


def times(location_id, start, end):
    return dict(location_id=location_id, start_time=start, end_time=end,
                start_time_ist=start.astimezone(IST), end_time_ist=end.astimezone(IST))


def score_window(series, grid, points):
    window = times(series.location_id, grid[0], grid[-1])
    selected = [points.get(target) for target in grid]
    covered = [p is not None and p.pm25 is not None and isfinite(p.pm25) and p.pm25 >= 0
               and p.source != "insufficient_evidence" for p in selected]
    if not all(covered):
        intervals = sum(a and b for a, b in zip(covered, covered[1:]))
        details = sorted({(point.reason or point.fallback_reason or "unusable_forecast") if point
                          else "missing_forecast_timestamp" for point, ok in zip(selected, covered) if not ok})
        return RejectedWindow(**window, reason="forecast_unavailable", details=details,
                              missing_targets=[time for time, ok in zip(grid, covered) if not ok],
                              forecast_completeness=intervals / (len(grid) - 1),
                              explanation="This window requires a usable forecast at every hourly timestamp.")

    duration = len(grid) - 1
    values = [p.pm25 for p in selected]
    total = integrate(values)
    sources = {p.source for p in selected}
    local = [p for p in selected if p.source == "local_ml_estimate"]
    versions = {p.model_version for p in local}
    bounds = len(local) == len(selected) and all(
        p.lower_bound is not None and p.upper_bound is not None
        and isfinite(p.lower_bound) and isfinite(p.upper_bound)
        and 0 <= p.lower_bound <= p.pm25 <= p.upper_bound for p in local
    )
    weakest = min(local, key=lambda p: p.evidence_score, default=None)
    mean_pm25 = total / duration
    lower = min(mean_pm25, integrate([p.lower_bound for p in local]) / duration) if bounds else None
    upper = max(mean_pm25, integrate([p.upper_bound for p in local]) / duration) if bounds else None
    return ActivityWindow(
        **window, location_name=series.location_name, mean_pm25=mean_pm25, peak_pm25=max(values),
        candidate_id=uuid5(NAMESPACE_URL, repr((series.location_id, grid[0], grid[-1]))).hex,
        minimum_pm25=min(values), peak_deviation_from_mean=max(values)-mean_pm25,
        cumulative_exposure=total, lower_bound=lower, upper_bound=upper,
        uncertainty_width=upper-lower if bounds else None,
        upper_uncertainty_gap=upper-mean_pm25 if bounds else None,
        lower_uncertainty_gap=mean_pm25-lower if bounds else None,
        min_evidence_score=weakest.evidence_score if weakest else None,
        mean_evidence_score=fsum(p.evidence_score for p in local) / len(local) if local else None,
        reliability=weakest.reliability if weakest else None,
        **summarize_monitoring(local, series.requested_at),
        forecast_source=next(iter(sources)) if len(sources) == 1 else "mixed",
        model_version=next(iter(versions)) if len(versions) == 1 else None,
        forecast_issue_times=sorted({p.forecast_issue_at for p in local if p.forecast_issue_at is not None}),
    )
