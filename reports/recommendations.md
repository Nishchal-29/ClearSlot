# Phase 5.1 multi-criteria recommendations

## API and policy

Request `ranking_strategy: balanced` on `POST /api/v1/recommendations`. The dashboard should use this strategy when monitoring quality and uncertainty matter. Requests that omit the field still use `lowest_predicted_pollution`. The response includes a score breakdown, every eligible candidate, rejected windows, Pareto-optimal windows and candidate IDs for the lowest-mean, lowest-upper-bound, strongest-evidence and balanced choices. The regional strategy uses mean PM2.5 and reports missing local criteria. Same-grid venues share a time choice. Incompatible source groups are ranked independently. [OpenAPI contract](phase51_openapi.json)

The balanced score adds penalties for peak deviation, heuristic uncertainty width and the lowest local evidence across the window to the predicted mean. The policy lives in `configs/recommendations.yaml`. On the earlier July–August validation partition, the lowest mean regret among combinations with all three penalties active used weights **0.50, 0.50 and 10.0**, with validation mean regret of 10.83 µg/m³. The initial 0.25, 0.25 and 20.0 configuration gave 11.74 µg/m³. Some zero-evidence-penalty settings had lower regret. The active criteria constraint keeps the dashboard objective responsive to monitoring evidence. The composite formulation remains the serving policy because it uses the same evidence signal as the spatial eligibility gate and includes factors such as forecast disagreement and geographical applicability. The decomposed formulation, which avoids double-counting the composite, is available in the evaluation and returned as a diagnostic score.

Window mean, bounds and cumulative exposure use hourly trapezoids. The minimum and peak are extrema over timestamp points. Local donor ages and distances are measured at spatial forecast time. Weight each donor by its hourly normalized contribution, then take the arithmetic mean or maximum across usable local timestamp points. The unweighted mean age pools individual point-donor contributions. The nearest distance and maximum age are donor extrema. Effective station counts use the reciprocal of the squared-weight sum at each timestamp. The reported count statistics are the minimum and arithmetic mean across points. Forecast age is the elapsed time since the oldest contributing forecast origin. Regional provenance remains available in the hourly forecasts, even when local monitoring fields are null. Evidence is a heuristic, and the ranking cost has no direct concentration or probability interpretation.

## Explanation API

`POST /api/v1/recommendations/explain` accepts `recommendation_id`, `detail_level` (`brief` or `detailed`) and `language: en`. Retrieve the ID from the recommendation response. Snapshots are immutable and expire logically after 30 minutes. In AWS, the API binds them to the API Gateway IAM principal and its signing session. Locally, the high-entropy identifier is a capability on the localhost API. DynamoDB reuses the existing job table with distinct partition keys and TTL. SQLite uses a table in the existing local database.

The Nova Lite prompt receives bounded decision facts without venue labels or other caller-authored text. It can order supported factors, alternatives and limitations. The API checks the recommendation and alternate IDs and every required limitation, and renders all numbers from the snapshot. It uses a deterministic explanation when inference is disabled, times out, is denied or returns unverified facts. Clients can distinguish these cases using `explanation_source` and `fallback_reason`. Normal response metadata includes model, prompt version, latency, tokens and cache status. Cache misses have a short exclusive generation lease. Successful responses are cached within the snapshot lifetime. Provider calls occur in the explanation request only.

```powershell
$request = @{ recommendation_id = $result.recommendation_id; detail_level = 'detailed'; language = 'en' }
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/recommendations/explain' -Method Post `
    -ContentType 'application/json' -Body ($request | ConvertTo-Json)
```

Local default is deterministic. For a local Bedrock test, install the AWS requirements, use the browser-authenticated `clear-air-window` profile, and set `AWS_PROFILE=clear-air-window` and `BEDROCK_ENABLED=true` in the local process environment. The demo and evaluation scripts use the existing named profile directly.

## Comparative results

The geographical holdout replay reuses the previously examined October–November data. The ten held-out sites serve as venue proxies and do not supply donor measurements. Station observation timestamps proxy availability. All strategies below use 6,434 matched requests from 9,810 planned requests.

| Metric | Phase 5 mean-only | Phase 5.1 balanced composite | Balanced decomposed |
|---|---:|---:|---:|
| Recommendation availability | 65.6% | 65.6% | 65.6% |
| Pairwise ordering accuracy | 60.3% | 58.3% | 58.4% |
| Mean regret vs. offline oracle (µg/m³) | 21.43 | 23.17 | 22.87 |
| Median regret (µg/m³) | 0.83 | 3.25 | 3.23 |
| Reduction in cohort mean vs. persistence | 6.0% | 4.8% | 5.0% |
| Constraint satisfaction | 100% | 100% | 100% |

The balanced objectives trade some pollution-only decision quality for an explicit preference for narrower ranges and stronger evidence. The mean-only strategy remains useful when predicted concentration is the primary objective. The evaluation also includes earliest feasible, upper-bound, persistence and oracle baseline metrics, paired percentage reductions, worst-decile regret, coefficient sensitivity and donor-loss, delay, distance and freshness stress scenarios. The results are retrospective. [Strategy evaluation](multi_criteria_evaluation.json) · [Ablations](ranking_ablation.json)

## Verification evidence

All **69 automated tests** passed, including a Mangum and DynamoDB round-trip that exercised snapshot owner mismatch. The Linux amd64 build `clear-air-window:phase51-verified` reproduced all 18 frozen North India quantiles exactly. Its image ID is `sha256:5c33582abb394a31695430927a3214000bf032713c21085abdde76e610412b52`. Seven local API scenarios passed with genuine AWS observations and Open-Meteo responses. The regional five-venue, 12-timestamp request ranked 50 windows in 0.96 seconds locally. With injected delays at every spatial stage, a five-venue request with SQLite snapshot persistence returned partial success in 22.43 seconds. It preserved 16 complete windows. Process RSS was 198 MiB before and 202 MiB after that local request. [Recorded local API responses](../demo_assets/recommendations/phase51_demo.json)

Nova Lite returned a valid grounded selection in **10 of 11 genuine Sydney calls**. The service replaced one invalid mixed-source response and two simulated provider failures with deterministic explanations. All 13 rendered responses matched the stored facts and all 13 cache checks passed. Median provider-path latency was 1.27 seconds. Thirty-minute snapshots consumed 20,261 input and 2,103 output tokens in this evaluation, estimated at US$0.00181. A manual review confirmed the Delhi explanation preserved its predicted 6.09% original-plan difference and the Dhanbad explanation identified its regional grid and omitted unsupported local bounds. The fault-injected timeout preserved the candidate ID and returned the same numeric values. [Explanation evaluation](explanation_evaluation.json)

[Executed optimization notebook](../notebooks/19_multi_criteria_optimization.ipynb) · [Executed explanation notebook](../notebooks/20_generative_explanation_analysis.ipynb)

## AWS release review and costs

The existing stack `clear-air-window-dev` is in `ap-southeast-2`. Preflight found the Phase 4.1 image and a FREE project plan and verified an in-Region `Converse` call to `amazon.nova-lite-v1:0`. Keep the existing 1,536 MiB, 28-second API Lambda and its AWS_IAM proxy route. The proposed deployment is limited to the following.

- Publish the verified Linux image to the existing private ECR repository `clear-air-window-dev`. Check that the manifest configuration matches the verified local image ID.
- Change `ApiImageUri` to the verified immutable digest and set `BedrockModelId=amazon.nova-lite-v1:0`. Update the existing API Lambda environment for Bedrock in Sydney.
- Add `bedrock:InvokeModel` to the existing API execution role on `arn:aws:bedrock:ap-southeast-2::foundation-model/amazon.nova-lite-v1:0` only.
- Add `dynamodb:GetItem` and `dynamodb:PutItem` to the same role for the existing job-run table with `dynamodb:LeadingKeys` restricted to `recommendation_snapshot` and `recommendation_explanation`.
- Review the CloudFormation preview for in-place modifications to `ApiFunction`, `ApiRole`, and SAM integration reference reevaluation before execution. Reuse all existing parameter values besides the two named above. Preserve both worker images, the five-station ingestion cohort, the three-station forecast cohort and existing data.

Sydney standard on-demand Nova Lite prices were US$0.063 per million input tokens and US$0.252 per million output tokens in the AWS Price List. At 2,000 input and 200 output tokens, 1,000 uncached explanations would cost about US$0.18 for Bedrock. At two billed seconds each, their Lambda and HTTP API requests add about US$0.05 before allowances. This excludes DynamoDB reads and writes, CloudWatch logs, ECR storage and provider charges. Check project spend in AWS Settings under Billing. [Nova Lite model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-lite.html) · [Sydney price list](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/current/ap-southeast-2/index.json) · [Lambda pricing](https://aws.amazon.com/lambda/pricing/)

After approval, verify `UPDATE_COMPLETE`, unchanged worker configuration and schedule payloads, signed readiness and existing forecast routes. Then run the pre-demo verifier and signed recommendation smoke. Save the exact requests, responses and matching CloudWatch request IDs. For rollback, use the pre-release CloudFormation template and parameters with `ApiImageUri` set to `120507589655.dkr.ecr.ap-southeast-2.amazonaws.com/clear-air-window-dev@sha256:06d1e46bc7d5b4782cc6603448d8ca06649f4ad42c0cb43de722d97bf7de0d57`. Keep the existing ingestion and forecast cohorts.

The release saved the pre-update template as `data/runtime/phase51-rollback-template.json` and the original parameters as `data/runtime/phase51-before-release.json`. For a rollback change set, pass the decoded original template and its recorded parameters. The former template has no `BedrockModelId` parameter. Review the resulting change set for API-only changes, execute it, wait for completion and rerun `evaluation.phase41_predemo`. Recommendation snapshot rows use TTL and can expire in the existing table after the rollback.

## Deployed results

CloudFormation reached `UPDATE_COMPLETE` on December 17, 2026 with change set `phase51-release-20261217-082359`. The active ECR digest is `sha256:935937815218d7a13d154df0e8dc74a6216a44df048afc6349b228d589dac305`. Validation checked both worker image digests, both complete schedule configurations, the live IAM policy, signed readiness and unauthorized access. The latest worker audits at verification recorded five successful ingestion polls at 13:50 IST and three successful forecasts at 13:05 IST. The four signed Phase 4.1 forecast checks and the Phase 5.1 analytics endpoint passed. [AWS deployment evidence](phase51_aws_deployment.json)

Seven signed recommendation scenarios passed. For the December 17 Delhi cricket example, the balanced decision selected Anand Vihar from **15:00 to 17:00 IST** at **133.14 µg/m³** predicted mean PM2.5. The selected ranking cost was **208.71**, with three Pareto-optimal windows in the comparison group. The original plan had a predicted mean of 137.51 µg/m³, giving a predicted reduction of **3.18%**. Dhanbad and Bengaluru used Open-Meteo regional fallback, with mean-only ranking and null local evidence and bounds. Six deployed explanation responses passed grounded Nova Lite validation. The mixed-source response correctly used the deterministic fallback. The repeated signed Delhi explanation hit the cache.

The matched CloudWatch events cover all 14 initial requests. The five-venue recommendation finished in 5.02 seconds with 50 eligible windows. The seven Nova Lite attempts used 11,021 input and 1,297 output tokens, estimated at **US$0.00102** at Sydney list prices. [Signed requests, full responses, and CloudWatch events](phase51_deployed_demo.json)

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m evaluation.multi_criteria_evaluation
.\.venv\Scripts\python.exe -m evaluation.phase41_predemo --output data/runtime/phase51-phase41-predemo.json
.\.venv\Scripts\python.exe -m evaluation.phase51_smoke
.\.venv\Scripts\python.exe -m evaluation.explanation_evaluation
.\.venv\Scripts\python.exe -m evaluation.phase51_notebooks
.\.venv\Scripts\python.exe -m evaluation.phase51_smoke --deployed --output reports/phase51_deployed_demo.json
```

The frontend analytics endpoint `GET /api/v1/analytics/recommendations` reads only precomputed files. The generated visualization files follow the repository's `demo_assets/` convention. The analysis scripts regenerate them before building the image. The signed deployed smoke requires the approved AWS release.
