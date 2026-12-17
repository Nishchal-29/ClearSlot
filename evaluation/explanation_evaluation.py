"""Audit actual Nova Lite decisions over captured and explicitly synthetic contexts."""

import asyncio
import json
from pathlib import Path
from statistics import mean, median
from tempfile import TemporaryDirectory
from time import sleep

import boto3
from botocore.config import Config

from backend.recommendations import explanation_api as ai
from backend.recommendations.schemas import RecommendationResponse
from backend.storage import SQLite
from evaluation.recommendation_evaluation import OUTPUT, save
from infrastructure.aws_operator import PROFILE, REGION


def baseline(cases):
    return {row["name"]:RecommendationResponse.model_validate(row["response"])
            for row in cases["checks"] if row["http_status"]==200}


class RecordedProvider:
    def __init__(self, provider):
        self.provider=provider
        self.response=None

    def generate(self, context, config):
        self.response=self.provider.generate(context,config)
        return self.response


class Malformed:
    def generate(self,*args):
        return '{"summary":"Invented concentration 999"}',100,10


class Slow:
    def generate(self,*args):
        sleep(.15)
        return "{}",100,2


async def run():
    capture=json.loads((OUTPUT/"phase51_demo.json").read_text(encoding="utf8"))
    cases=baseline(capture)
    cfg=ai.settings().model_copy(update={"enabled":True})
    session=boto3.Session(profile_name=PROFILE,region_name=REGION)
    client=session.client("bedrock-runtime",config=Config(connect_timeout=1.5,read_timeout=8,
                          retries={"total_max_attempts":1}))
    provider=ai.Bedrock(client)
    fixtures=[
        ("clear_local","delhi_local",None),
        ("overlapping_ranges","delhi_local",lambda c:c.update(uncertainty_overlap=True)),
        ("high_peak","delhi_local",lambda c:c["selected"].update(peak_pm25=max(250,c["selected"]["peak_pm25"]))),
        ("stale_observations","no_feasible_window",lambda c:c.update(stale_observations=True)),
        ("weak_evidence","delhi_local",lambda c:c["selected"].update(min_evidence_score=.17,reliability="low")),
        ("regional_fallback","dhanbad_fallback",None),
        ("equivalent_grid","bengaluru_fallback",lambda c:c["selected"].update(shared_grid_venue_count=2)),
        ("incompatible_sources","mixed_venues",None),
        ("no_feasible_recommendation","no_feasible_window",None),
        ("missing_original_plan","delhi_local",lambda c:c.update(original_plan=None)),
        ("lower_upper_bound_higher_mean","delhi_local",None),
        ("malformed_response","delhi_local",None),
        ("provider_timeout","delhi_local",None),
    ]
    with TemporaryDirectory() as directory:
        repo=SQLite(Path(directory)/"phase51-evaluation.sqlite")
        slots=asyncio.Semaphore(3)

        async def audit(name,key,alter):
            local=cases[key]
            if name=="clear_local":
                local=local.model_copy(update={"uncertainty_overlap":False})
            selected_cfg=cfg.model_copy(update={"timeout_seconds":.03}) if name=="provider_timeout" else cfg
            ident=ai.token_urlsafe(32)
            context=ai.decision_trace(local,ident)
            synthetic=alter is not None or name in {"clear_local","lower_upper_bound_higher_mean"}
            if alter:
                alter(context)
            if name=="lower_upper_bound_higher_mean" and context["alternatives"]:
                alternative=next(iter(context["alternatives"].values()))
                winner=context["selected"]
                alt_upper=max(winner["mean_pm25"]+8,winner["upper_bound"]-12)
                alt_mean=min(winner["mean_pm25"]+5,alt_upper)
                alternative.update(mean_pm25=alt_mean,upper_bound=alt_upper,
                    mean_difference=alt_mean-winner["mean_pm25"],upper_difference=alt_upper-winner["upper_bound"])
            repo.put_recommendation_data(ai.SNAPSHOT,ident,{"owner":"evaluation","trace":context},
                                         int(ai.now_utc().timestamp())+1800)
            simulation=name in {"malformed_response","provider_timeout"}
            source=Malformed() if name=="malformed_response" else Slow() if name=="provider_timeout" else provider
            recording=RecordedProvider(source)
            async with slots:
                request=ai.ExplainRequest(recommendation_id=ident)
                result=await ai.explain(repo,"evaluation",request,selected_cfg,recording)
                cached=await ai.explain(repo,"evaluation",request,selected_cfg,recording)
            summary,factors,alternatives,limits,original=ai.rendered_facts(context,request.detail_level)
            grounded=(result.summary==summary and result.candidate_id==context["candidate_id"]
                and {item.factor:item.explanation for item in result.main_decision_factors}==factors
                and {item.candidate_id:item.comparison for item in result.alternative_comparisons}==alternatives
                and set(result.limitations)==set(limits.values()) and result.original_plan_insight==original)
            print(name,result.explanation_source,result.fallback_reason,result.latency_ms,flush=True)
            return dict(scenario=name,synthetic_context=synthetic,simulated_provider=simulation,
                grounded=grounded,cache_verified=cached.cache_hit,context=context,
                raw_model_output=recording.response[0] if recording.response else None,
                response=result.model_dump(mode="json"))

        checks=await asyncio.gather(*(audit(*fixture) for fixture in fixtures))
    actual=[row for row in checks if not row["simulated_provider"]]
    outcomes=[row["response"] for row in actual]
    observed=[r for r in outcomes if r["input_tokens"] is not None and r["output_tokens"] is not None]
    rates={"input_usd_per_million":.063,"output_usd_per_million":.252,
           "basis":"AWS public OnDemand price list for standard Nova Lite inference in Sydney.",
           "source":"https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/current/ap-southeast-2/index.json"}
    total_cost=sum((r["input_tokens"]*rates["input_usd_per_million"]
                    +r["output_tokens"]*rates["output_usd_per_million"])/1e6 for r in observed)
    metrics=dict(model=cfg.model_id,region=cfg.region,bedrock_attempts=len(actual),
        validated_bedrock_responses=sum(r["explanation_source"]=="amazon_bedrock" for r in outcomes),
        grounded_rendered_responses=sum(row["grounded"] for row in checks),total_cases=len(checks),
        model_fallback_count=sum(r["generation_status"]=="fallback" for r in outcomes),
        model_fallback_rate=mean(r["generation_status"]=="fallback" for r in outcomes),
        observed_ungrounded_model_output_count=sum(r["fallback_reason"]=="invalid_grounded_response" for r in outcomes),
        observed_model_output_count=sum(row["raw_model_output"] is not None for row in actual),
        median_latency_ms=median(r["latency_ms"] for r in outcomes),
        input_tokens=sum(r["input_tokens"] for r in observed),output_tokens=sum(r["output_tokens"] for r in observed),
        cache_verified=sum(row["cache_verified"] for row in checks),unit_price=rates,estimated_token_cost_usd=total_cost,
        method="Strict identity, fact IDs, required source limitations and exact numeric rendering against the server snapshot. "
               "Rejected raw outputs are replaced with deterministic explanations. Synthetic contexts and fault injections "
               "are identified separately. No second model was used as judge.")
    save(OUTPUT/"generative_ai_metrics.json",metrics)
    save(OUTPUT/"explanation_examples.json",checks)
    save(Path("reports/explanation_evaluation.json"),metrics | {"checks":checks})
    return int(not all(row["grounded"] and row["cache_verified"] for row in checks))


if __name__=="__main__":
    raise SystemExit(asyncio.run(run()))
