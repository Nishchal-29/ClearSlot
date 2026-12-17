# Phase 4 spatial PM2.5 estimation

Clear Air Window estimates PM2.5 for outdoor venues on a shared six-hour Indian local time grid. The existing station model supplies the local inputs. When local evidence is sparse or stale, the API can use CAMS Global forecasts from Open-Meteo on its approximately 45 km grid. Regional responses supply point estimates and retrieval time. [Open-Meteo Air Quality API](https://open-meteo.com/en/docs/air-quality-api)

## Run and inspect the APIs

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app:app
```

Open local Swagger at `http://127.0.0.1:8000/docs`. It includes the prior station routes and the Phase 4 schemas. Use the local environment configuration for OpenAQ credentials.

```powershell
$venue = @{ location_id='ground_001'; location_name='Campus Cricket Ground'; latitude=28.61; longitude=77.21; horizon_hours=6 }
$body = $venue | ConvertTo-Json -Compress
Invoke-RestMethod http://127.0.0.1:8000/api/v1/locations/forecast -Method Post -ContentType application/json -Body $body
$batch = @{ locations=@($venue, @{ location_id='dhanbad'; location_name='IIT (ISM) Dhanbad'; latitude=23.814; longitude=86.441 }) } | ConvertTo-Json -Depth 4 -Compress
Invoke-RestMethod http://127.0.0.1:8000/api/v1/locations/forecast/batch -Method Post -ContentType application/json -Body $batch
Invoke-RestMethod http://127.0.0.1:8000/api/v1/analytics/spatial
```

The batch evaluates each venue independently and shares station inference and duplicate coordinate lookups. Each hour carries its own source, estimate, reliability and station contributions. The response-level contribution list describes the lowest-evidence local hour. In a mixed response, the top-level source identifies local evidence and each hour identifies whether it used that evidence or a regional value. The regional result reports the grid coordinate and leaves uncertainty bounds null. The location issue timestamp identifies the common output time grid. Open-Meteo retrieval time is a separate field, and the provider's model initialization time is not exposed in this integration.

## Method and coverage

The candidate radius is 50 km. Discovery uses the existing station registry and bounded OpenAQ box requests, followed by Haversine filtering. The spatial API can register discovered metadata, and station forecasts use histories already available through the existing repository. Scheduled ingestion continues to use the explicit Phase 3 cohort. Discovery and regional results use bounded process-local caches. [OpenAQ geospatial queries](https://docs.openaq.org/using-the-api/geospatial)

The policy in `configs/spatial.yaml` permits up to five contributing stations and six hours of observation age. For distance `d` in km and age `a` in hours, the raw weight is `exp(-(d/5 + a/2))`. Dividing each weight by the total yields its contribution to the station median average. The algorithm prefers a shared issue and can combine different issue times for the exact same target timestamp. It deduplicates sensors and colocated stations.

The heuristic evidence score incorporates absolute weight, freshness, the effective number of stations, applicability and prediction disagreement. The thresholds are 0.15 for low, 0.35 for moderate and 0.65 for high. The absolute weight gate is 0.015. Bounds begin with the weighted station Q10 and Q90 and expand with distance and a configurable disagreement multiplier. Validation selected a multiplier of zero on the tested grid. Disagreement continues to reduce the reliability score. The displayed range is heuristic and its measured coverage varies by evaluation set. A single contributor can have spatial uncertainty through the distance term.

## Historical evaluation

```powershell
.\.venv\Scripts\python.exe -m evaluation.spatial_evaluation
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
.\.venv\Scripts\python.exe -m evaluation.spatial_smoke --output demo_assets/spatial/local_live_smoke.json
```

The evaluation hides each target's station forecast and compares its recorded concentration with forecasts from other stations. The unseen-target protocol uses the geographical holdout bundle and removes the entire withheld group from the donor set. The seen-target protocol uses the production bundle, whose station models were trained on the target locations. Both use causal historical features at 06:00 and 18:00 IST. Historical observation timestamps proxy for arrival time because archived ingestion timestamps are absent. The chronological calibration partition selects the narrowest range achieving 80% empirical coverage, then the final test is scored separately.

| Test target | Labelled cases | Local estimate availability | Gated MAE | Gated RMSE | Range coverage | Mean width |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Unseen | 5,921 | 61.3% | 44.65 | 69.36 | 74.9% | 120.95 |
| Seen | 23,109 | 10.9% | 42.22 | 60.27 | 69.3% | 106.72 |

Errors and widths are in µg/m³. On the common accepted unseen cases, distance and freshness weighting had MAE 44.65, followed by inverse distance at 45.42, nearest at 46.84 and equal weight at 47.62. On comparable seen cases, equal weight led at 40.64, followed by inverse distance at 41.58, the proposed method at 42.22 and nearest at 48.12. The service retains distance and freshness weighting for its unseen-venue objective. Station density and evidence gating constrain coverage, and the error and coverage figures apply to the sampled historical case mix.

The full report is in [spatial_evaluation.json](spatial_evaluation.json). The executed notebooks in `notebooks/12_*.ipynb`, `13_*.ipynb` and `14_*.ipynb` show station coverage, error breakdowns and venue estimates. The assets in `demo_assets/spatial/` provide summary metrics, station coordinates, case rows and clearly labelled illustrative examples. Local live results are in `demo_assets/spatial/local_live_smoke.json`.

The local live run returned HTTP 200 with six regional forecasts for each venue. The Delhi case took 4.65 s with OpenAQ discovery, rural Punjab took 1.85 s, Dhanbad took 1.03 s, and Bengaluru took 1.10 s. The four-location batch took 0.55 s with cached provider results. Local SQLite histories were too old or absent for these requests. Fixture tests separately verified successful single-station and multi-station estimation, mixed issue alignment, partial responses and provider timeout recovery.

## AWS release and rollback

The existing Sydney stack is `clear-air-window-dev`. Its IAM-authenticated `ANY /{proxy+}` route forwards to the existing API Lambda. The API image still runs at 1,536 MiB with a 28-second timeout and two reserved executions. The spatial phases have a combined configured budget of 17 seconds plus up to two seconds for the initial station registry lookup. External calls and API batches are bounded. DynamoDB operations, Lambda cold starts and in-flight inference add to request duration.

The release adds the optional stack parameter `ApiImageUri`. Setting it updates the API image, while the scheduled workers continue to use the shared `ImageUri`. The image contains the estimator, configuration and spatial summary. Evaluation datasets and notebook dependencies stay in the development workspace.

CloudFormation preview `phase4-api-preview-20261216-132245` shows an in-place API Lambda code update and dynamic reevaluation of its existing HTTP integration. The preview contains zero additions, replacements or deletions. The active stack still uses the Phase 3 image with schedules enabled.

The approval gate covers publishing `clear-air-window:phase4-local` to the existing ECR repository and applying a fresh change set with the resulting immutable digest. Its Linux image ID is `sha256:6f2726c98b59eadacdb11214f6f2120dbd8183098cf468d97266ea75b1263e11`, and replay matched all 18 frozen quantiles exactly. The preview uses a placeholder and serves only for review. After approval, follow the [AWS runbook](../infrastructure/README.md) to push and verify the digest. Create an UPDATE change set from `infrastructure/template.yaml` with `ApiImageUri` set to the published digest and `UsePreviousValue` for every other deployed parameter. Execute after checking that the API update is in place, then run the verification commands.

```powershell
.\.venv\Scripts\python.exe -m evaluation.spatial_smoke --aws --output demo_assets/spatial/aws_live_smoke.json
aws logs tail /aws/lambda/clear-air-window-dev-api --since 15m --profile clear-air-window --region ap-southeast-2
```

To roll back the API, use another UPDATE change set that sets `ApiImageUri` to the previous image digest, or an empty value to use the shared Phase 3 image. Review the change set and preserve all other parameters.

At 1,000 new spatial API requests a month, two billed seconds per request and the existing 1.5 GiB memory setting, estimated incremental Lambda compute and HTTP requests total about US$0.052 monthly before allowances. DynamoDB operations, logs and ECR storage add usage-based costs. The release reuses the current resources and the existing scheduled cohort. [AWS Lambda pricing](https://aws.amazon.com/lambda/pricing/) · [API Gateway pricing](https://aws.amazon.com/api-gateway/pricing/)
