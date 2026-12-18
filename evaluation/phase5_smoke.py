"""Capture Phase 5.1 recommendations and explanations before or after release."""

import argparse
from datetime import timedelta
import json
from pathlib import Path
from time import perf_counter

import boto3

from backend.recommendations.explanation_api import settings
from backend.recommendations.schemas import RecommendationResponse
from backend.schemas import hour, now_utc
from evaluation.recommendation_evaluation import OUTPUT, save
from evaluation.recommendation_smoke import local_sender, scenarios, ROUTE
from infrastructure.aws_operator import PROFILE, REGION, request_api, stack_outputs

EXPLAIN = ROUTE + "/explain"


def capture(send, issue, *, expect_bedrock):
    base = scenarios(issue)
    chosen = {key:base[key] for key in ("delhi_local","delhi_auto","dhanbad_fallback","bengaluru_fallback")}
    chosen["mixed_venues"] = base["delhi_auto"] | {
        "locations": [*base["delhi_auto"]["locations"], *base["dhanbad_fallback"]["locations"]]}
    chosen["no_feasible_window"] = base["delhi_local"] | {"duration_minutes":300,"original_plan":None}
    chosen["maximum_batch"] = base["maximum_batch"]
    checks = []
    for name,request in chosen.items():
        request = request | {"ranking_strategy":"balanced"}
        started=perf_counter()
        reply=send(request,ROUTE)
        row=dict(name=name,http_status=reply.status_code,request_id=reply.headers.get("x-request-id"),
                 request=request,response=reply.json(),latency_ms=round((perf_counter()-started)*1000,2),errors=[])
        checks.append(row)
        if reply.status_code!=200:
            row["errors"].append("recommendation_http_error")
            continue
        result=RecommendationResponse.model_validate(row["response"])
        winner=result.recommendation
        if name.startswith("delhi"):
            if (not winner or winner.forecast_source != "local_ml_estimate" or result.ranking_metric!="balanced_cost"
                or not winner.score_breakdown or not result.pareto_optimal_windows or not winner.unique_contributing_station_count
                or winner.score_breakdown.total != winner.ranking_score):
                row["errors"].append("incomplete_local_balanced_ranking")
        elif name.endswith("fallback"):
            if (not winner or winner.forecast_source!="regional_api_fallback" or winner.upper_bound is not None
                or winner.min_evidence_score is not None or result.effective_ranking_strategy!="lowest_predicted_pollution"):
                row["errors"].append("invalid_regional_downgrade")
        elif name=="mixed_venues" and (result.comparison_scope!="separate_rankings" or winner):
            row["errors"].append("unsupported_cross_source_winner")
        elif name=="no_feasible_window" and result.status!="no_feasible_window":
            row["errors"].append("unexpected_activity_window")
        elif name=="maximum_batch" and (result.evaluated_window_count!=50 or result.eligible_window_count!=50):
            row["errors"].append("incomplete_maximum_batch")
        if not result.recommendation_id:
            row["errors"].append("missing_snapshot")
            continue
        payload={"recommendation_id":result.recommendation_id,"detail_level":"detailed","language":"en"}
        explanation=send(payload,EXPLAIN)
        row["explanation"] = dict(request=payload,response=explanation.json(),http_status=explanation.status_code,
                                  request_id=explanation.headers.get("x-request-id"))
        answer=row["explanation"]["response"]
        if explanation.status_code!=200 or answer.get("candidate_id")!=(winner.candidate_id if winner else None):
            row["errors"].append("invalid_explanation")
        if expect_bedrock and (name.startswith("delhi") or name.endswith("fallback")) and (
            answer.get("explanation_source")!="amazon_bedrock"
        ):
            row["errors"].append("expected_grounded_bedrock")
        print(name,result.status,row["latency_ms"], answer.get("explanation_source"),row["errors"],flush=True)
    return checks


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployed",action="store_true")
    parser.add_argument("--output",type=Path,default=OUTPUT/"phase51_demo.json")
    args=parser.parse_args()
    session=boto3.Session(profile_name=PROFILE,region_name=REGION)
    now=now_utc()
    outputs=stack_outputs(session)
    if args.deployed:
        checks=capture(lambda payload,route:request_api(session,outputs["ApiBaseUrl"],route,json.dumps(payload)),
                       hour(now),expect_bedrock=True)
    else:
        with local_sender(session,outputs,now) as send:
            checks=capture(send,hour(now),expect_bedrock=settings().enabled)
    label="signed_deployed_api" if args.deployed else "local_api_using_live_aws_observations_and_open_meteo"
    save(args.output,dict(captured_at=now.isoformat(),verification=label,checks=checks))
    if not args.deployed:
        ranked={row["name"]:row["response"] for row in checks if row["http_status"]==200}
        save(OUTPUT/"candidate_comparison.json",{name:row["comparison_matrix"] for name,row in ranked.items()})
        save(OUTPUT/"ranking_breakdown.json",{name:[{
            "candidate_id":w["candidate_id"],"ranking_score":w["ranking_score"],"score_breakdown":w["score_breakdown"]}
            for w in row["comparison_matrix"]] for name,row in ranked.items()})
        save(OUTPUT/"pareto_front.json",{name:[{"source":group["forecast_source"],
            "windows":group["pareto_optimal_windows"],"tradeoff_choices":group["tradeoff_choices"]}
            for group in row["rankings"]] for name,row in ranked.items()})
    return int(any(row["errors"] for row in checks))


if __name__=="__main__":
    raise SystemExit(main())
