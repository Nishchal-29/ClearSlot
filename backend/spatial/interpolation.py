"""Shared deterministic estimator for serving and historical evaluation."""

from dataclasses import dataclass
from math import exp, fsum, sqrt
from statistics import median


@dataclass(frozen=True)
class Signal:
    key: str
    distance: float
    age: float
    issue_age: float
    q10: float
    q50: float
    q90: float
    applicability: str = "in_domain"


def raw_weight(signal, settings):
    return exp(-signal.distance / settings.distance_decay_km - signal.age / settings.freshness_decay_hours)


def category(score, settings):
    if score >= settings.high_threshold:
        return "high"
    if score >= settings.moderate_threshold:
        return "moderate"
    if score >= settings.low_threshold:
        return "low"
    return "insufficient_evidence"


def estimate(signals, settings):
    method = settings.spatial_method
    if method in ("nearest_station","equal_weight","inverse_distance","exponential_distance"):
        ordered = sorted(signals, key=lambda s: (s.distance,s.issue_age,s.key))
    else:
        ordered = sorted(signals, key=lambda s: (-raw_weight(s, settings), s.issue_age, s.distance, s.key))
    selected = ordered[:settings.max_contributing_stations]
    if method == "nearest_station":
        selected = selected[:1]
    raw = [raw_weight(s, settings) for s in selected]
    if not raw or max(raw) < settings.minimum_raw_weight:
        return None
    if method == "equal_weight":
        influence = [1.] * len(raw)
    elif method == "inverse_distance":
        influence = [1/max(.05,s.distance) for s in selected]
    elif method == "exponential_distance":
        influence = [exp(-s.distance/settings.distance_decay_km) for s in selected]
    elif method == "robust_weighted":
        center = median(s.q50 for s in selected)
        influence = [w/(1+abs(s.q50-center)/40) for s,w in zip(selected,raw)]
    else:
        influence = raw
    total = fsum(influence)
    weights = [w / total for w in influence]
    mean = fsum(w*s.q50 for w,s in zip(weights, selected))
    disagreement = sqrt(fsum(w*(s.q50-mean)**2 for w,s in zip(weights, selected)))
    distance = fsum(w*s.distance for w,s in zip(weights, selected))
    age = fsum(w*s.age for w,s in zip(weights, selected))
    issue_age = fsum(w*s.issue_age for w,s in zip(weights, selected))
    applicability = fsum(w*(1 if s.applicability == "in_domain" else .7) for w,s in zip(weights, selected))
    effective = 1 / fsum(w*w for w in weights)
    score = min(1., sqrt(max(raw)) * exp(-issue_age/6)
                * exp(-max(0, age-settings.preferred_observation_age_hours)/12)
                * (.7 + .3*min(1, (effective-1)/2)) * applicability
                / (1 + disagreement/max(25, mean)))
    margin = settings.disagreement_multiplier*disagreement + settings.distance_margin_per_km*distance
    lower = max(0., min(mean, fsum(w*s.q10 for w,s in zip(weights, selected))-margin))
    upper = max(mean, fsum(w*s.q90 for w,s in zip(weights, selected))+margin)
    return mean, lower, upper, disagreement, score, list(zip(selected, raw, weights))


def evidence_features(contributions, spread, lead):
    return dict(
        nearest_station_distance_km=min(item.distance_km for item in contributions),
        weighted_mean_distance_km=fsum(item.distance_km*item.normalized_weight for item in contributions),
        maximum_raw_station_weight=max(item.raw_weight for item in contributions),
        mean_observation_age_hours=fsum(item.observation_age_hours for item in contributions)/len(contributions),
        forecast_age_hours=max(item.horizon_hours-lead for item in contributions),
        contributing_station_count=len(contributions),
        effective_station_count=1/fsum(item.normalized_weight**2 for item in contributions),
        weighted_prediction_disagreement=spread,
        forecast_horizon_hours=lead,
        geographical_applicability=("in_domain" if all(item.geographical_applicability=="in_domain"
                                                        for item in contributions) else "near_coverage"),
    )
