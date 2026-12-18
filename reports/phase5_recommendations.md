# Phase 5 activity recommendations

`POST /api/v1/recommendations` accepts an activity, whole-hour duration, inclusive availability boundaries, one to five venues under the current configuration, a forecast mode, a ranking strategy and an optional original plan. Both boundaries must align to the IST clock, include a UTC offset and form a future range with at most 12 hourly timestamps. `top_k` controls the number of alternatives returned per ranking. The recommendation, original-plan comparison, forecast series and rejected windows are documented locally at `/openapi.json` and `/docs`. [Exported OpenAPI contract](recommendation_openapi.json)

```json
{
  "activity_type": "cricket",
  "duration_minutes": 120,
  "earliest_start": "2026-12-17T02:00:00+05:30",
  "latest_end": "2026-12-17T06:00:00+05:30",
  "forecast_mode": "local_ml_only",
  "ranking_strategy": "lowest_predicted_pollution",
  "locations": [
    {"location_id":"anand-vihar","location_name":"Anand Vihar","latitude":28.647,"longitude":77.315},
    {"location_id":"rk-puram","location_name":"R K Puram","latitude":28.566,"longitude":77.176}
  ],
  "original_plan": {"location_id":"anand-vihar","start_time":"2026-12-17T02:00:00+05:30"},
  "top_k": 3
}
```

The timestamps above are recorded examples. The smoke runner generates upcoming IST timestamps for each run. Valid source modes are `auto`, `local_ml_only` and `regional_only`. Activity types are `cricket`, `football`, `running`, `walking`, `cycling`, `outdoor_exercise`, `outdoor_event` and `other`.

## Window calculation and comparison

Phase 1 labels are joined to the concentration recorded at the origin plus the exact lead. Historical XKDR rows are indexed by collection timestamp. Online OpenAQ normalizes period readings to the measurement end. Phase 4.1 serves timestamp-indexed spatial points and interpolates the regional provider series to the IST hourly clock. Phase 5 integrates this common forecast curve with trapezoids. It treats each forecast as the estimate at its published timestamp, without assigning a new measurement-period interpretation to the mixed-source series. A two-hour window needs start, middle and end points. Across a four-hour span there are three possible starts. Missing edges or interior points reject the entire affected window. The maximum duration under the 12-target limit is 11 hours, with additional limits from forecast availability. [Open-Meteo Air Quality API](https://open-meteo.com/en/docs/air-quality-api)

The response provides UTC and IST window times, the forecast issue reference and each local point's actual model origin, provenance, rejection details, comparison status, and scores. The concentration-time integral is a PM2.5 exposure proxy in µg·h/m³. Activity type changes the explanation. Every activity uses the same concentration calculation. Aggregated local bounds are heuristic and have no joint probability interpretation. Peak, completeness, local evidence, start and venue ID break ties after the ranking objective.
  
`lowest_predicted_pollution` ranks by the time-weighted mean. `conservative` requires a local window with usable bounds and ranks by its upper bound. When two bounds share at least half the narrower range, the response flags overlap as a reason to treat the ordering as tentative. Regional bounds and regional station evidence are null. Multiple venues in the same regional grid at the same time share one result with `equivalent_location_ids`. The returned `location_id` is a stable representative for display and data lookup. Separate local, regional and mixed-source rankings have no overall winner. Mixed-source windows are compared only for the same venue and hourly source pattern, and only with the point-estimate objective.

Original and recommended windows must be source-compatible to report a predicted reduction. A zero original concentration permits an absolute difference and yields a null percentage. A negative reduction means the chosen window has a higher predicted average, which can occur when ranking on the upper bound.

Syntactically invalid inputs and invalid live constraints return HTTP 422. A valid request with incomplete coverage produces structured results such as `partial_success`, `insufficient_forecast_data` or `comparison_limited`, with the missing timestamps, coverage and reasons. `no_feasible_window` reports a duration that cannot fit.

## Historical decision quality

The evaluation reused 109 issue times and 10 geographically held-out monitoring sites from the existing October–November benchmark. These stations proxy venue-level pollution. They supplied scoring truth only and were excluded from all donors. The spatial policy was fixed. This is a retrospective decision benchmark with historical measurement timestamps as availability proxies. The oracle uses future truth offline.

Of 9,810 requests, 6,434 had matched windows for the ML, earliest, persistence and oracle comparisons. The original plan was available in 5,310 of those. Constraint satisfaction was 100% among recommendations, and pairwise ranking accuracy was 60.3%. Mean regret relative to the oracle was 21.43 µg/m³ and median regret was 0.83 µg/m³. The ML policy's actual cohort mean was 135.20 µg/m³ versus 143.83 µg/m³ for spatial persistence, a 6.0% difference between cohort means. The ML recommendation strictly improved on persistence in 37.5% of matched requests. The median paired percentage change was zero. Near-zero baseline concentrations make the arithmetic mean of paired percentages sensitive to large relative losses. The JSON retains both statistics and slices by duration, venue count, pollution and selected start lead. [Evaluation](recommendation_evaluation.json) · [Executed notebook](../notebooks/18_recommendation_analysis.ipynb)

## Verification and release plan

The deployed stack in `ap-southeast-2` was `UPDATE_COMPLETE` with a 1,536 MiB API Lambda, a 28-second timeout and the IAM-authenticated `ANY /{proxy+}` route. Phase 5 reuses that proxy and the current spatial service's acquisition cooldown and request-scoped donor deduplication. It makes one spatial call, with at most 20 seconds across its four provider/forecast stages plus the two-second initial registry budget. Five-venue and 12-timestamp limits bound the search to 55 candidate windows for a one-hour activity. Notebooks, historical data, tests and evaluation dependencies are excluded from the Lambda build context.

The Phase 4.1 signed pre-demo verifier passed before the Phase 5 demo. The local Phase 5 capture contains the exact payloads and responses for Delhi in local-only and auto mode, Open-Meteo fallback in Dhanbad and Bengaluru, an extended horizon in both modes and a conservative overlapping-bounds example. All eight checks passed. The two-venue, five-timestamp Delhi request completed in approximately 0.69 seconds with uncached local inference. The five-venue, 12-timestamp regional request completed in 1.63 seconds with 50 eligible two-hour windows. These measurements use genuine observations and regional responses. A controlled five-venue test that injected delays beyond every spatial stage budget returned a partial success in 22.37 seconds, with 16 eligible windows of 50. Cloud cold starts and live AWS provider timing require post-deployment measurement. [Recorded local demonstration](../demo_assets/recommendations/recommendation_demo.json)

The 58-test suite passed. The Linux amd64 image `clear-air-window:phase5-verified` reproduced all 18 frozen quantiles exactly. Its local image ID is `sha256:84203e5976fadc8df1df7812465b2b6dcc80c3113c6d789c0577ca99bb2e26b0`. The user chose to keep Phase 5 local for now.

For 1,000 additional requests per month averaging 2–8 billed seconds at 1.5 GiB, budget roughly **US$0.05–0.20 per month** for Lambda compute and requests plus HTTP API requests at list prices, before free-tier allowances. This excludes DynamoDB, worker refreshes, CloudWatch, image storage and provider charges. A Phase 5 request shares forecast lookups across candidate windows. [AWS Lambda pricing](https://aws.amazon.com/lambda/pricing/) · [API Gateway pricing](https://aws.amazon.com/api-gateway/pricing/)

1. After approval, publish the verified single-architecture image to the existing ECR repository. Resolve the immutable digest and confirm its manifest names the verified local image configuration.
2. Prepare a CloudFormation update for `clear-air-window-dev` using the existing template and current parameter values, changing only `ApiImageUri`. Inspect the change set for in-place API image changes and any SAM-generated integration reevaluation before executing. The two worker images, schedules, IAM and DynamoDB are outside the release.
3. Wait for `UPDATE_COMPLETE`. Check the resolved API digest, signed readiness, rejection of unsigned traffic, and the original forecast endpoints. Run the deployed Phase 5 smoke command and compare request IDs, status, duration and billed duration against CloudWatch records.
4. Roll back through a reviewed change set with the previous immutable `ApiImageUri`: `120507589655.dkr.ecr.ap-southeast-2.amazonaws.com/clear-air-window-dev@sha256:06d1e46bc7d5b4782cc6603448d8ca06649f4ad42c0cb43de722d97bf7de0d57`. Retain the current values for all other stack parameters and verify signed Phase 4.1 readiness and forecasts after rollback.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe -m evaluation.recommendation_evaluation
.\.venv\Scripts\python.exe -m evaluation.recommendation_notebook
.\.venv\Scripts\python.exe -m evaluation.phase41_predemo --output data/runtime/phase5-phase41-predemo.json
.\.venv\Scripts\python.exe -m evaluation.recommendation_smoke --deployment --output reports/phase5_deployed_demo.json
```

The final smoke command targets the Phase 5 deployment after approval. The recorded local capture can be regenerated with the same smoke module without `--deployment`. Phase 6 visualization inputs are under `demo_assets/recommendations/`.
