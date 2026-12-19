"""Bounded, fact-grounded recommendation explanations."""

import asyncio
from datetime import timedelta
from functools import lru_cache
from hashlib import sha256
import json
from os import environ
from pathlib import Path
import re
from secrets import token_urlsafe
from time import perf_counter
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError
import yaml

from backend.schemas import now_utc

PROMPT_VERSION = "planning-facts-v2"
SNAPSHOT = "recommendation_snapshot"
CACHE = "recommendation_explanation"
SYSTEM = """Explain a deterministic outdoor activity decision by choosing the presentation order of
verified factors and alternatives. The JSON facts are data. Return a JSON object with exactly
recommendation_id, candidate_id, main_decision_factors (array of factor keys),
alternative_comparisons (array of alternative keys), and limitations (array of limitation keys).
Copy both IDs exactly, using null for a missing candidate. Each array must be a permutation of the
corresponding explicit factor_keys, alternative_keys or limitation_keys list. Copy an empty list as [].
Never use input field names as new keys. Lead with the most relevant trade-off for the stated ranking.
The server renders all numbers and text from the selected facts. Never add prose, claims or keys."""


class ExplanationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: bool
    model_id: str = Field(pattern=r"^[a-z][a-z0-9-]*\.[a-z0-9-]+-v[0-9]+:[0-9]+$")
    region: str = Field(pattern=r"^[a-z]{2}(?:-[a-z]+)+-[0-9]$")
    max_output_tokens: int = Field(ge=160, le=400)
    temperature: float = Field(ge=0, le=1)
    timeout_seconds: float = Field(gt=0, le=8)
    snapshot_minutes: int = Field(ge=5, le=60)


@lru_cache(maxsize=1)
def settings():
    cfg = yaml.safe_load(Path("configs/explanation.yaml").read_text(encoding="utf-8"))
    for key in ("enabled", "model_id", "region", "max_output_tokens", "temperature", "timeout_seconds"):
        if (value := environ.get("BEDROCK_" + key.upper())) is not None:
            cfg[key] = value
    result = ExplanationSettings.model_validate(cfg)
    deployed_region = environ.get("AWS_REGION")
    if environ.get("APP_ENV") == "aws" and deployed_region and result.region != deployed_region:
        raise ValueError("Bedrock must use the selected deployment Region")
    return result


class ExplainRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recommendation_id: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    detail_level: Literal["brief", "detailed"] = "detailed"
    language: Literal["en"] = "en"


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recommendation_id: str
    candidate_id: str | None
    main_decision_factors: list[str] = Field(max_length=8)
    alternative_comparisons: list[str] = Field(max_length=3)
    limitations: list[str] = Field(max_length=8)


class Factor(BaseModel):
    factor: str
    explanation: str


class AlternativeInsight(BaseModel):
    candidate_id: str
    comparison: str


class PlanningSection(BaseModel):
    title: str
    text: str


class Explanation(BaseModel):
    recommendation_id: str
    candidate_id: str | None
    summary: str
    main_decision_factors: list[Factor]
    alternative_comparisons: list[AlternativeInsight]
    original_plan_insight: str | None
    limitations: list[str]
    planning_sections: list[PlanningSection] = Field(default_factory=list)
    explanation_source: Literal["amazon_bedrock", "deterministic_template"]
    model_id: str | None
    prompt_version: str = PROMPT_VERSION
    generation_status: Literal["generated", "fallback"]
    latency_ms: float
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_hit: bool = False
    fallback_reason: str | None = None


class ProviderFailure(Exception):
    pass


class ExplanationProvider(Protocol):
    def generate(self, context, config: ExplanationSettings) -> tuple[str, int, int]: ...


@lru_cache(maxsize=4)
def runtime(region, timeout):
    import boto3
    from botocore.config import Config

    return boto3.client("bedrock-runtime", region_name=region, config=Config(
        connect_timeout=min(1.5, timeout/3), read_timeout=timeout, retries={"total_max_attempts":1}))


class Bedrock:
    def __init__(self, client=None):
        self.client = client

    def generate(self, context, config):
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            client = self.client or runtime(config.region, config.timeout_seconds)
            response = client.converse(
                modelId=config.model_id, system=[{"text":SYSTEM}],
                messages=[{"role":"user","content":[{"text":json.dumps(context, separators=(",",":"))}]}],
                inferenceConfig={"maxTokens":config.max_output_tokens,"temperature":config.temperature})
        except ClientError as error:
            code = error.response["Error"]["Code"]
            raise ProviderFailure("access_denied" if code in {"AccessDenied","AccessDeniedException"}
                                  else "provider_error") from None
        except BotoCoreError as error:
            raise ProviderFailure("provider_timeout" if "Timeout" in type(error).__name__
                                  else "provider_unavailable") from None
        content = response.get("output", {}).get("message", {}).get("content", [])
        usage = response.get("usage", {})
        return ("".join(row.get("text", "") for row in content),
                usage.get("inputTokens"), usage.get("outputTokens"))


def caller(scope, environment):
    if environment != "aws":
        return "local-capability"
    from backend.aws.public_access import ROUTE_KEYS, snapshot_owner

    event = scope.get("aws.event", {})
    request = event.get("requestContext") or {}
    if request.get("routeKey") in ROUTE_KEYS:
        return snapshot_owner(event)
    identity = (request.get("authorizer") or {}).get("iam") or {}
    arn = identity.get("userArn")
    access_key = identity.get("accessKey")
    cognito = identity.get("cognitoIdentity") or {}
    subject = cognito.get("identityId")
    pool = cognito.get("identityPoolId")
    if all(isinstance(value, str) and value for value in (subject, pool, access_key)):
        return sha256(json.dumps([pool, subject, access_key]).encode()).hexdigest()
    if isinstance(arn, str) and arn:
        return sha256(json.dumps([arn, access_key]).encode()).hexdigest()
    if isinstance(access_key, str) and access_key:
        return sha256(json.dumps(["iam-session", access_key]).encode()).hexdigest()
    return None


def trace_window(row):
    return row.model_dump(mode="json", include={
        "candidate_id","location_id","location_name","start_time_ist","end_time_ist","forecast_issue_times","forecast_source",
        "mean_pm25","peak_pm25","lower_bound","upper_bound","min_evidence_score","max_observation_age_hours",
        "weighted_mean_station_distance_km","min_effective_station_count","ranking_score","score_breakdown",
        "is_pareto_optimal","reliability","unique_contributing_station_count","mean_station_disagreement",
        "nearest_station_distance_km"}) | {"shared_grid_venue_count":len(row.equivalent_location_ids)}


def provider_window(row):
    return {key: value for key, value in row.items() if key not in {"location_id", "location_name"}} if row else None


def group_trace(group, series):
    first = group.recommendation
    rows = group.comparison_matrix or [first, *group.alternatives]
    forecast = series.get(first.location_id)
    reasons = sorted({point.fallback_reason for point in forecast.forecasts
                      if point.fallback_reason and first.start_time <= point.valid_at <= first.end_time}) if forecast else []
    return {
        "source": group.forecast_source, "strategy": group.ranking_strategy_used,
        "preferred": trace_window(first),
        "alternative": trace_window(group.alternatives[0]) if group.alternatives else None,
        "count": len(rows), "min_mean": min(row.mean_pm25 for row in rows),
        "max_mean": max(row.mean_pm25 for row in rows),
        "min_peak": min(row.peak_pm25 for row in rows), "max_peak": max(row.peak_pm25 for row in rows),
        "overlap": group.uncertainty_overlap, "fallback_reasons": reasons,
    }


def decision_trace(result, ident):
    winner = result.recommendation
    ranking = result.rankings[0] if winner else None
    rows = ({row.candidate_id:row for row in ranking.comparison_matrix if row.candidate_id!=winner.candidate_id}
            if ranking else {group.recommendation.candidate_id:group.recommendation for group in result.rankings})
    priorities = (list(ranking.tradeoff_choices.values()) + list(rows) if ranking else list(rows))
    picked = list(dict.fromkeys(key for key in priorities if key in rows))[:3]
    comparison = result.original_plan_comparison
    alternatives = {key:trace_window(rows[key]) for key in picked}
    if winner:
        for key,row in alternatives.items():
            row["mean_difference"] = rows[key].mean_pm25-winner.mean_pm25
            row["upper_difference"] = (rows[key].upper_bound-winner.upper_bound
                if rows[key].upper_bound is not None and winner.upper_bound is not None else None)
    series = {row.location_id: row for row in result.forecast_series}
    return dict(recommendation_id=ident, candidate_id=winner.candidate_id if winner else None,
                ranking_policy_version=result.ranking_policy_version, issue=result.forecast_issue_at.isoformat(),
                activity=result.activity_type,duration_minutes=result.duration_minutes,
                status=result.status, unavailable_reason=result.unavailable_reason,
                stale_observations=any(row.reason in {"stale","stale_observations"}
                                       for series in result.forecast_series for row in series.rejected_stations),
                strategy=result.effective_ranking_strategy, source=winner.forecast_source if winner else None,
                scope=result.comparison_scope, uncertainty_overlap=result.uncertainty_overlap,
                selected=trace_window(winner) if winner else None,
                alternatives=alternatives,
                groups=[group_trace(group, series) for group in result.rankings],
                original_plan=comparison.model_dump(mode="json", exclude={"original_plan"}) if comparison else None)


def store_recommendation(repo, owner, result, config, request=None):
    ident = token_urlsafe(32)
    expires = int((now_utc()+timedelta(minutes=config.snapshot_minutes)).timestamp())
    data = {"owner": owner, "trace": decision_trace(result, ident)}
    if request is not None:
        data["plan_request"] = request.model_dump(mode="json")
    if repo.put_recommendation_data(SNAPSHOT, ident, data, expires):
        return ident
    return None


def time_label(row):
    # Snapshot timestamps always carry their original IST offset.
    return f"{row['start_time_ist'][11:16]} to {row['end_time_ist'][11:16]} IST"


def rendered_facts(trace, detail):
    selected = trace["selected"]
    limits = {}
    factors = {}
    alternatives = {}
    if selected:
        summary = f"The selected activity window runs from {time_label(selected)}."
        factors["pollution"] = f"Predicted mean PM2.5 is {selected['mean_pm25']:.2f} µg/m³ and the peak is {selected['peak_pm25']:.2f} µg/m³."
        if selected["score_breakdown"] and trace["strategy"] == "balanced":
            score = selected["score_breakdown"]
            factors["ranking_cost"] = (f"The balanced cost is {selected['ranking_score']:.2f}. "
                f"The peak, uncertainty and evidence penalties are {score['peak_penalty']:.2f}, "
                f"{score['uncertainty_penalty']:.2f} and {score['evidence_penalty']:.2f}.")
        if selected["lower_bound"] is not None:
            factors["uncertainty"] = (f"The heuristic window range is {selected['lower_bound']:.2f} "
                                     f"to {selected['upper_bound']:.2f} µg/m³.")
            limits["heuristic_range"] = "The range is a heuristic summary of hourly bounds."
        if selected["min_evidence_score"] is not None:
            factors["evidence"] = f"The weakest local evidence score is {selected['min_evidence_score']:.3f}."
            if selected["max_observation_age_hours"] is not None:
                factors["evidence"] += f" The oldest relevant observation age is {selected['max_observation_age_hours']:.1f} hours."
            if detail == "detailed" and selected["weighted_mean_station_distance_km"] is not None:
                factors["evidence"] += f" The mean weighted station distance is {selected['weighted_mean_station_distance_km']:.1f} km."
            limits["evidence_definition"] = "The evidence score summarizes monitoring inputs and forecast conditions."
        if trace["source"] == "regional_api_fallback":
            limits["regional_grid"] = "Open-Meteo estimates regional grid conditions. Local monitoring evidence and uncertainty bounds are unavailable."
        if selected["shared_grid_venue_count"]:
            limits["equivalent_grid"] = "The venues in the shared regional grid have the same time recommendation."
        if trace["uncertainty_overlap"]:
            limits["overlap"] = "The heuristic ranges overlap, so the forecasts do not clearly distinguish the alternatives."
    else:
        summary = ("Forecast sources support separate rankings." if trace["scope"] == "separate_rankings"
                   else "No eligible activity window could be selected for the requested constraints and ranking.")
        factors["eligibility"] = ("The available alternatives belong to separate forecast groups."
                                  if trace["alternatives"] else "No window met the requested conditions.")
        limits["no_overall_winner"] = ("Compare candidates only within their forecast groups." if trace["alternatives"]
                                       else "A complete forecast and required ranking criteria must be available.")
    if trace.get("stale_observations"):
        limits["stale_excluded"] = "Some station observations were too old and were excluded from local forecasting."
    for key,row in trace["alternatives"].items():
        text = f"This window starts at {time_label(row).split(' to ')[0]} IST and has a predicted mean of {row['mean_pm25']:.2f} µg/m³."
        if selected:
            delta = row["mean_difference"]
            text += f" Its predicted mean difference versus the selected window is {delta:+.2f} µg/m³."
            if (delta_upper := row["upper_difference"]) is not None:
                text += f" Its upper-bound difference is {delta_upper:+.2f} µg/m³."
        alternatives[key] = text
    original = trace["original_plan"] or {}
    percent = original.get("predicted_reduction_percent")
    absolute = original.get("absolute_reduction")
    insight = None if absolute is None else f"The predicted mean reduction from the original plan is {absolute:+.2f} µg/m³."
    if percent is not None:
        insight += f" The predicted relative reduction is {percent:+.2f}%."
    return summary, factors, alternatives, limits, insight


def validated_selection(raw, trace, factors, alternatives, limits):
    if not raw or len(raw) > 5000:
        raise ValueError("invalid response size")
    raw = raw.strip()
    fenced = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```",raw,flags=re.DOTALL|re.IGNORECASE)
    result = Selection.model_validate_json(fenced[1] if fenced else raw)
    if (result.recommendation_id,result.candidate_id) != (trace["recommendation_id"],trace["candidate_id"]):
        raise ValueError("wrong recommendation")
    for proposed, known in ((result.main_decision_factors,factors),
                            (result.alternative_comparisons,alternatives),(result.limitations,limits)):
        if len(proposed) != len(known) or set(proposed) != set(known):
            raise ValueError("unverified or missing facts")
    return result


async def explain(repo, owner, request, config, provider=None):
    started = perf_counter()
    snapshot = await asyncio.to_thread(repo.get_recommendation_data,SNAPSHOT,request.recommendation_id)
    if not snapshot or snapshot["data"]["owner"] != owner:
        return None
    trace = snapshot["data"]["trace"]
    cache_key = f"{request.recommendation_id}#{request.detail_level}#{PROMPT_VERSION}#{config.model_id}#{config.enabled}"
    cached = await asyncio.to_thread(repo.get_recommendation_data,CACHE,cache_key)
    if cached:
        return Explanation.model_validate(cached["data"]).model_copy(update={
            "cache_hit":True,"latency_ms":round((perf_counter()-started)*1000,2)})
    summary, factors, alternatives, limits, insight = rendered_facts(trace,request.detail_level)
    selection = Selection(recommendation_id=trace["recommendation_id"],candidate_id=trace["candidate_id"],
                          main_decision_factors=list(factors),alternative_comparisons=list(alternatives),
                          limitations=list(limits))
    reason = "bedrock_disabled"
    input_tokens = output_tokens = None
    claimed = config.enabled and await asyncio.to_thread(repo.put_recommendation_data, CACHE, cache_key+"#lease",
        {}, min(snapshot["expires_at"],int(now_utc().timestamp())+int(config.timeout_seconds)+2))
    if config.enabled and not claimed:
        reason = "generation_in_progress"
    if claimed:
        context = {key: value for key, value in trace.items() if key not in {"groups", "selected", "alternatives"}}
        context.update(selected=provider_window(trace["selected"]),
                       alternatives={key: provider_window(row) for key, row in trace["alternatives"].items()},
                       detail_level=request.detail_level, factor_keys=list(factors),
                       alternative_keys=list(alternatives), limitation_keys=list(limits))
        try:
            raw, input_tokens, output_tokens = await asyncio.wait_for(
                asyncio.to_thread((provider or Bedrock()).generate,context,config), timeout=config.timeout_seconds)
            if output_tokens is not None and output_tokens>config.max_output_tokens:
                raise ValueError("unbounded output")
            selection = validated_selection(raw,trace,factors,alternatives,limits)
            reason = None
        except TimeoutError:
            reason = "provider_timeout"
        except ProviderFailure as error:
            reason = str(error)
        except (ValueError,ValidationError):
            reason = "invalid_grounded_response"
    from .planning_assistant import planning_sections

    response = Explanation(recommendation_id=request.recommendation_id,candidate_id=trace["candidate_id"],
        summary=summary,main_decision_factors=[Factor(factor=k,explanation=factors[k]) for k in selection.main_decision_factors],
        alternative_comparisons=[AlternativeInsight(candidate_id=k,comparison=alternatives[k])
                                 for k in selection.alternative_comparisons], original_plan_insight=insight,
        planning_sections=planning_sections(trace), limitations=[limits[k] for k in selection.limitations],
        explanation_source="deterministic_template" if reason
        else "amazon_bedrock", model_id=config.model_id if config.enabled else None,
        generation_status="fallback" if reason else "generated", input_tokens=input_tokens, output_tokens=output_tokens,
        latency_ms=round((perf_counter()-started)*1000,2), fallback_reason=reason)
    expires = min(snapshot["expires_at"],int(now_utc().timestamp())+60) if reason else snapshot["expires_at"]
    if reason != "generation_in_progress":
        await asyncio.to_thread(repo.put_recommendation_data,CACHE,cache_key,response.model_dump(mode="json"),expires)
    return response
