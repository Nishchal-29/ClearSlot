# Phase 4.1 time-aware spatial PM2.5

## Request and response

Use `POST /api/v1/locations/forecast` or `POST /api/v1/locations/forecast/batch`. A location needs an ID and coordinates. The name is optional. With no time fields, the API requests the next six IST forecast hours. Supply one of `horizon_hours`, `target_time`, or `start_time` with `end_time`. Ranges include both endpoints. Explicit timestamps require an offset and alignment to an IST hour, and must be strictly in the future. The configurable range size is 12 targets. Use a shared time pattern and mode on the batch, or specify them per item.

```powershell
$body = @{
    location_id = 'ground_001'
    latitude = 28.647
    longitude = 77.315
    target_time = '2026-12-16T23:00:00+05:30'
    forecast_mode = 'local_ml_only'
} | ConvertTo-Json -Compress
Invoke-RestMethod http://127.0.0.1:8000/api/v1/locations/forecast -Method Post -ContentType application/json -Body $body
```

Use an upcoming hour when rerunning the example. Start the local server with `python -m uvicorn backend.app:app` and open `/docs` for Swagger. The API preserves the six-hour station model limit relative to the **station forecast issue**. A requested timestamp outside that span can use regional forecasts up to 48 hours away when the mode and provider permit it.

| Mode | Behavior |
| --- | --- |
| `auto` | Prefer eligible local estimates and fill missing hours with regional forecasts when available. |
| `local_ml_only` | Use the frozen local model and return a structured reason when it cannot serve the requested hour. |
| `regional_only` | Request regional forecasts and skip spatial station selection and inference. |

An hourly point identifies its source, reason, issue, valid time in UTC and IST, model version, contributing stations and evidence. Each donor reports observation time, observation age at the shared issue, its actual lead and cache status. If donors have different issues, the point reports the newest contributing issue and each donor retains its own. Mixed responses use the top-level source `mixed`. Regional hours report retrieval and grid metadata with null bounds. The score describes data evidence. Its relationship to prediction error is nonmonotonic in the evaluated cohorts.

## Acquisition and verification

The existing inference engine checks available history and model eligibility first. The call can request a refresh for at most two stations per batch. The existing ingestion service uses its configured 72-hour bootstrap window and the frozen features use the 25-slot model lookback. Locally, the request waits up to three seconds for bounded refresh. For sustained local prewarming, use the command below. AWS can enqueue the existing ingestion Lambda and return a pending or fallback response. DynamoDB conditionally reserves refreshes per station for 15 minutes. The worker retains its shared OpenAQ rate limit and stable duplicate-job checks. Measurements become eligible only at a forecast issue after their real availability. [Lambda asynchronous invocation](https://docs.aws.amazon.com/lambda/latest/dg/invocation-async.html)

```powershell
python -m evaluation.phase41_prewarm 28.62 77.24 --limit 2 --location-id 6929 --location-id 8118 --ingest --db data/runtime/phase41-prewarm.sqlite
python -m evaluation.phase41_live --prewarm-db data/runtime/phase41-prewarm.sqlite
python -m unittest discover -s tests -q
```

The live verifier reads Sydney station history at the cutoff, preserves measurement availability, and recomputes forecasts in a temporary SQLite repository with the frozen model. It verifies donor weights and compares station quantiles against the deployed worker when the issue matches. Deployment smoke checks are a separate step after release approval.

The existing cohort is `openaq:235`, `openaq:17` and `openaq:6952`. At the initial audit all three were feature-eligible. Anand Vihar and R K Puram provide two independently reporting Delhi donors. Sirsa remains part of the current regional cohort. The live report records coordinates, ingestion timestamps, recent row counts and forecast issues. [Live inference verification](live_inference_verification.json)

For the five-station ingestion proposal, a check at the 23:00 IST issue on December 16, 2026 found 59 usable PM2.5 rows at `openaq:6929` (Major Dhyan Chand National Stadium) and 70 at `openaq:8118` (New Delhi). Their latest observations were approximately three hours and one hour old, respectively. Both stations were in the model domain and produced all six horizons in local model checks. At the current twice-hourly cadence, polling their three sensors adds approximately six OpenAQ sensor requests per hour. [Ingestion cohort review](phase41_cohort_review.json)

After approval, the existing ingestion Lambda registered both stations. A DynamoDB read verified 61 usable PM2.5 rows for `openaq:6929`, with a latest observation at 23:00 IST on December 16, and 70 for `openaq:8118`, with a latest observation at 00:00 IST on December 17. At the freshness check both measurements were under two hours old. CloudFormation then applied `phase41-ingestion-cohort-review-20261216-173121` in place and reached `UPDATE_COMPLETE`. The change set touched only the ingestion schedule target.

The first expanded automatic run, scheduled for 00:50 IST on December 17, succeeded for all five stations. The DynamoDB job audit, station fetch timestamps, and matching CloudWatch logs confirm both new stations were polled successfully. The worker deduplicated 14 readings from `openaq:6929` across two sensors and six readings from `openaq:8118`; each was already stored at bootstrap. The forecast schedule matched its pre-deployment configuration and still targets the original three stations at five minutes past each hour. [Cohort activation and scheduled-run evidence](phase41_cohort_activation.json)

The post-activation pre-demo run passed all four signed checks for the 02:00 IST target on December 17. Anand Vihar and R K Puram returned local ML estimates. Dhanbad and Bengaluru returned regional fallback forecasts. The verifier used a 00:00 IST issue cutoff, so the new stations' readings, which first became available after 00:44 IST, were excluded from the issue-time history for that run. Their fresh observations and automatic fetch timestamps are recorded in the activation evidence. [Post-activation demo responses](phase41_predemo_after_cohort.json)

## Evaluation and model selection

```powershell
python -m evaluation.spatial_optimization
```

The search compared six weighting methods and the requested distance and freshness grids on the chronological validation partition. It used natural observations and reconstructed two- and four-hour reporting delays. Candidate policies had to stay within two percentage points of the original policy's gated validation availability. Robust distance and freshness weighting selected 5 km and 2 hours. It downweights donor medians that disagree strongly with the other donors. The retrospective final comparison reuses the previously examined October–November period and the geographic holdout. Natural features use measurement timestamps as proxies for unavailable historical arrival timestamps. Controlled delays mask readings before constructing frozen features.

| Metric | Phase 4 | Phase 4.1 |
| --- | ---: | ---: |
| Unseen MAE (µg/m³) | 44.65 | 43.95 |
| Unseen RMSE (µg/m³) | 69.36 | 68.64 |
| Seen MAE (µg/m³) | 42.22 | 42.15 |
| Unseen local forecast availability | 61.3% | 61.4% |
| Seen local forecast availability | 10.9% | 10.9% |
| Unseen interval coverage | 74.9% | 75.4% |
| Seen interval coverage | 69.3% | 69.9% |
| Unseen mean interval width (µg/m³) | 120.95 | 119.56 |
| Local live ML verification | 0 of 4 | 3 of 3 on a separate live-observation venue sample |

There were 5,921 unseen and 23,109 seen target-hour cases in each retrospective population. The methods both accepted 3,599 identical unseen cases, with MAE 44.76 in Phase 4 and 43.95 in Phase 4.1. On 2,489 identical seen cases, MAE was 42.16 and 42.12. On 3,637 comparable unseen cases in Phase 4.1, spatial persistence had MAE 51.20, nearest-station ML 46.97, inverse-distance ML 45.48 and optimized ML 43.95. The simultaneous-observation diagnostic reached MAE 39.07 and uses information available only for offline diagnosis. Equal-weight ML still led the comparable seen subset at MAE 40.95 versus 42.15 for the selected policy.

The gate accepted 14.6%, 10.9%, 7.6%, 0% and 0% of the matched reporting-delay cases at 0, 1, 2, 4 and 6 hours. Stricter evidence thresholds did not consistently reduce held-out error. The calibration partition selected zero global and per-lead padding, so the deployed conformal step leaves the underlying ranges at their fitted width. The 80% nominal target was missed on the reused benchmark. Distance-group padding achieved 77.5% unseen coverage with a 123.7 µg/m³ mean range. A conservative daily maximum residual experiment reached 96.4% with a 242.6 µg/m³ mean range. Seasonal calibration had samples for the non-winter group only. These results are retrospective and retain dependence between neighboring stations and time slots.

The release-policy live check used the 21:00 IST issue on 16 December 2026. Anand Vihar, R K Puram and the East Delhi comparison venue all returned genuine `local_ml_only` estimates with two contributors. Measured local HTTP request times were 396, 398 and 314 ms. The explicit-hour and inclusive-range checks succeeded. Dhanbad and Bengaluru returned regional estimates in 1.81 and 1.51 seconds. Delhi at lead eight returned a regional value in `auto` and `unsupported_horizon` in local-only mode. Both newly prewarmed stations returned `forecast_pending` for the elapsed issue. Regression tests exercised provider timeouts using controlled responses.

At 22:01 IST, the same prewarmed histories supported the 22:00 issue. The local API generated a two-station ML estimate at each newly prewarmed location and reused the station forecasts on the second request. Their latest admissible records had become available at 21:12:46 and 21:12:50 IST. This follow-up used the actual next hour and preserved the original retrieval times. [Live verification details](live_inference_verification.json)

No paired archived operational Open-Meteo forecasts were established. To see future paired forecasts, run `python -m evaluation.phase41_prospective collect <verification-station-id> <latitude> <longitude>` against a local server. The command records exact target timestamps, both modes and donor identifiers. The matching `score` command uses actual observations once available and skips cases where the verification station contributed to the local estimate.

[Full evaluation](spatial_evaluation_v2.json) · [Parameter selection](spatial_parameter_selection.json) · [Uncertainty calibration](uncertainty_calibration.json) · [ML baselines](ml_contribution_evaluation.json)

## AWS release and rollback

The selected Region is Sydney (`ap-southeast-2`). The Phase 4.1 release sets `ApiImageUri` for the IAM-authenticated API and grants its role `lambda:InvokeFunction` on the existing ingestion function alone. Runtime memory is 1.5 GiB with a 28-second timeout and two reserved API executions. Discovery, forecasting, regional and bootstrap stages have 20 combined configured seconds, plus up to two seconds for the initial registry lookup.

The local image is `clear-air-window:phase41-local`, with Linux image ID `sha256:9681b44b188141bff43ee4290d26dbecd8aed77300183661f522d81e488f161c`. Frozen replay matched all 18 quantiles exactly. SAM lint passed. Before the browser sign-in refresh, CloudFormation rejected the previews with `The security token included in the request is invalid` even though the read-only stack and STS checks succeeded.

The browser-based `aws login --profile clear-air-window` refresh resolved the CloudFormation token error using the existing project role. ECR verified that the published release digest `sha256:06d1e46bc7d5b4782cc6603448d8ca06649f4ad42c0cb43de722d97bf7de0d57` resolves to the replay-tested image. CloudFormation applied `phase41-release-20261216-172634` and reached `UPDATE_COMPLETE`. The plan updated the API image, its environment and its role in place, and reevaluated the HTTP API integration. Validation confirmed the API still uses AWS_IAM, unsigned readiness returns 403, signed readiness and spatial analytics return 200, and the added invoke permission targets the existing ingestion Lambda ARN alone. The worker image digests and three-station cohort were verified after the update.

All four signed live requests returned HTTP 200 for the December 17, 2026 00:00 IST target. Anand Vihar (`28.647, 77.315`) and R K Puram (`28.566, 77.176`) returned `local_ml_estimate`. Dhanbad (`23.814, 86.441`) and Bengaluru (`12.976, 77.599`) returned `regional_api_fallback`. The saved evidence includes the exact payloads, full responses, station contributions, DynamoDB checks of the local estimates, and matching CloudWatch request IDs for all four calls. [Live demonstration evidence](phase41_deployed_demo.json)

Run `python -m evaluation.phase41_predemo --output reports/phase41_predemo_latest.json` to repeat the signed demo, freshness and provenance checks. To roll back, reapply the previous template and parameters through a reviewed change set. An empty `ApiImageUri` selects the existing shared Phase 3 image.

At 1,000 additional API requests at two billed seconds each, plus 200 ingestion invocations at ten seconds each, the estimated incremental Lambda compute and HTTP request cost is about US$0.085 per month before credits, DynamoDB operations, log volume and ECR storage. The optional cohort expansion is separate. If two added donors increase each of the 1,440 monthly scheduled jobs by two to eight billed seconds at 1 GiB, Lambda compute adds roughly US$0.05–0.19 per month before allowances. [AWS Lambda pricing](https://aws.amazon.com/lambda/pricing/) · [API Gateway pricing](https://aws.amazon.com/api-gateway/pricing/)
