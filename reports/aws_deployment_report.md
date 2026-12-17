# Clear Air Window Phase 3 deployment review

## Release and approval

The target is the `clear-air-window-dev` stack in Sydney (`ap-southeast-2`), using the browser-authenticated `clear-air-window` profile. The account's Free plan was active on 15 December 2026 with about US$100 in account credits reported by AWS and a reported expiration of 8 June 2027 UTC. The Lambda account quota was 400 concurrent executions. The IAM policy simulation allowed all 13 sampled deployment actions with Sydney supplied as the requested Region. Account service limits and any hackathon rules still apply to deployment. [AWS new account experience and service availability](https://docs.aws.amazon.com/accounts/latest/reference/supported-services-sign-up-new.html)

**Deployment and schedule activation approved.** Secrets Manager received the local `.env` key directly without printing it. Both schedules started disabled. The approved activation followed successful manual cloud ingestion, forecasting and cache checks.

The ECR CloudFormation change set `phase3-ecr-review` added `ImageRepository` and the bootstrap stack reached `CREATE_COMPLETE`. The application preview listed 26 additions with placeholder values. The release change set `phase3-v1` uses the real image digest and secret ARN. [CloudFormation change sets](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/using-cfn-updating-stacks-changesets-create.html)

ECR published the initial `phase3-v1` image as `sha256:708a276fdd152870a304ef764b099e818b0082050b4210809d59e19d30548b3d` (343,471,714 compressed bytes). The active release is `phase3-v2` at `sha256:8626a0dc59c2ace783888afad2caa8bece9c52bead0b3a3120153b4d9c6c1a03`. Both manifests resolve to their replay-verified Linux image configs. The update reached `UPDATE_COMPLETE` with three in-place Lambda code updates. CloudFormation reevaluated existing API Gateway, Scheduler and IAM references. The change set contained no resource replacement.

| Planned additions | Resource details |
| --- | --- |
| 1 ECR repository (bootstrap stack) | `clear-air-window-dev`, private, immutable tags, scan on push, retain the five latest images |
| 1 Secrets Manager secret (separate operation) | `clear-air-window/dev/openaq`, tagged, same Region, default Secrets Manager encryption |
| 4 DynamoDB tables | `-stations`, `-observations`, `-forecasts`, `-jobs`, on demand. Sparse station directory index. TTL of 30 days for observations and job audits, seven days for forecasts and completed job locks |
| 3 Lambda functions | `-ingestion` (1,024 MiB, 420 s, concurrency 1), `-forecast` (1,536 MiB, 95 s, concurrency 2), `-api` (1,536 MiB, 28 s, concurrency 2). Shared Linux x86-64 Python 3.14 image |
| 1 HTTP API and 1 stage | IAM-authenticated proxy route, `dev` stage, 2 requests/s with burst 5, CORS disabled until an HTTPS origin is set |
| 4 IAM roles and 1 Lambda permission | Three resource-scoped runtime roles, Scheduler role for two jobs, and API Gateway permission for its API Lambda |
| 1 schedule group and 2 schedules | `Asia/Kolkata`, ingestion at :20 and :50, forecast at :05, both disabled initially |
| 2 Lambda event-invoke configurations | One bounded async retry per job, event age 900 seconds |
| 4 CloudWatch log groups and 3 alarms | 14-day log retention, Lambda error alarms without a notification destination |

All named resources in the application stack use the `clear-air-window-dev` prefix. No provisioned capacity or VPC gateway is part of the plan.

## Implementation

```text
backend/aws/               DynamoDB repository, shared pacing, service factory, Lambda handlers
configs/aws_inference.yaml AWS runtime settings with the frozen checksum
Dockerfile, .dockerignore  Lambda image definition and runtime-only build allowlist
requirements-aws.txt       Serving dependency pins
infrastructure/           SAM template, ECR template, operator and replay verification
tests/test_aws.py          Mocked DynamoDB and Lambda contract tests
```

Ingestion writes the provider's observed time and the actual retrieval and ingestion times. A DynamoDB transaction advances each observation's head and preserves its previous revisions. Forecasting pins the IST issue hour from the nominal Scheduler timestamp and queries PM2.5 and PM10 independently for revisions already available at that cutoff. A conditional write freezes the live forecast by station, issue, model version and artifact digest. API Gateway uses IAM around the existing FastAPI service and limits request volume. All requests using the stack's OpenAQ key share one DynamoDB pacing record. Only ingestion and API can fetch the secret. SQLite remains the local storage implementation.

Frozen model `north-india-pm25-v2`, SHA-256 `b96ecb6a4491a84788b00558b5f7e1f303dd21c53202f4f2d44338251f944136`. It emits 1–6 hour PM2.5 Q10, Q50 and Q90 forecasts. The nominal calibration interval is 80% per station and horizon.

## Local live readiness

On 15 December 2026 at 19:31:50 IST, the local forecast job evaluated the elapsed 19:00 IST issue against the existing SQLite data available by that cutoff. It took 2,373 ms for 12 stations and yielded **5 successful forecasts and 7 abstentions**. The job had zero cache hits on that first pass. Six stations had insufficient data and Peenya, Bengaluru returned `unsupported_region`. Successful stations included Anand Vihar in Delhi and Golden Temple in Amritsar, which matched the training registry, and R K Puram, F-Block Sirsa and Anand Vihar in Hapur, which did not match it.

A subsequent local OpenAQ refresh succeeded for the proposed three-station cohort. It covered PM2.5 and PM10 at each station and observed data through 18:00 IST.

| Station | Registry match | Inserted | Revisions | Duplicate readings |
| --- | --- | ---: | ---: | ---: |
| `openaq:235` Anand Vihar, Delhi | Seen | 10 | 2 | 12 |
| `openaq:17` R K Puram, Delhi | Unseen | 10 | 0 | 14 |
| `openaq:6952` F-Block, Sirsa | Unseen | 10 | 1 | 13 |

Reissuing the same 19:00 IST forecast for the three stations returned three cached forecasts and took 18.3 ms inside the local job, excluding process startup.

A separate bootstrap into an empty SQLite database requested 72 hours for each station and stored 118, 118 and 90 total PM2.5 and PM10 readings respectively. All three stations reported success. The latest PM2.5 observation was 18:00 IST at each station. The bootstrap recorded those readings at their actual retrieval times, after the earlier 19:00 forecast cutoff.

![Local measured-input PM2.5 forecasts for seen and unseen stations with Q10–Q90 uncertainty](aws_readiness_local_uncertainty.png)

## Verification

- The 33-test suite covers ML, online SQLite workflows, DynamoDB contract parity against Moto, interleaved competing revisions, issue-time boundaries, independent pollutant cutoffs, live forecast immutability, TTL filtering, scheduled duplicate jobs, shared OpenAQ pacing, per-station provider errors, model output parity and Mangum lifecycle and route restrictions.
- The native archived replay and the Linux x86-64 Python 3.14.11 Lambda image both matched all 18 quantiles exactly. The image built successfully after staging a 3.2 MB allowlisted context in WSL. It verified the model checksum and contained no `.env`, processed historical data, notebooks or virtual environment. All AWS runtime dependencies installed as wheels. PyPI marks the frozen NumPy 2.4.0 pin as yanked for a backward-compatibility bug. This release uses the verified model's pins.
- SAM CLI and cfn-lint passed for both templates. CloudFormation validated the SAM template. A local SAM transform produced 26 application resources and confirmed `AWS_IAM` on the API proxy route and disabled schedules by default. The image uses the [official Lambda Python 3.14 base](https://docs.aws.amazon.com/lambda/latest/dg/python-image.html).

## Sydney monthly estimate

About **US$2.50–2.80 per 30 days** at the assumed usage, before credits, taxes, and any network charges. Rates were queried from the AWS Price List API for Sydney on 15 December 2026 where available. The stated cost includes a conservative DynamoDB storage allowance as the upper estimate. The figures are estimates, and the dev plan is not a spending cap.

| Service | 30-day assumption | USD |
| --- | --- | ---: |
| Lambda | 1,440 ingestions at 25 s × 1 GiB, 720 forecasts at 4 s × 1.5 GiB, 3,000 API requests at 0.75 s × 1.5 GiB. 43,695 GiB-s × $0.0000166667 and $0.20 per million requests | 0.73 |
| DynamoDB | 1.2 million reads and 120,000 writes at $0.1425 and $0.71 per million units. Up to 1 GB at $0.285/GB-month if the storage allowance is exhausted | 0.26–0.54 |
| HTTP API | 3,000 at $1.29/million | 0.004 |
| CloudWatch | 1 GB log ingestion at $0.67/GB, 0.5 GB-month log storage at $0.033/GB-month, three alarms at $0.10 each | 0.99 |
| ECR | 1 GB-month at $0.10/GB-month | 0.10 |
| Secrets Manager | One secret at $0.40/month, up to 5,000 API calls at $0.05/10,000 | 0.43 |
| Scheduler | 2,160 invocations. Estimated at $1/million before standard allowances | 0.002 |

Registry retention, log volume, compute duration, HTTP traffic and station volume drive the estimate. An idle deployed stack with schedules disabled still incurs registry, secret and alarm charges, estimated at about US$0.80/month at the listed storage assumptions. Confirm hackathon-specific credits or spend constraints before execution. [AWS Lambda pricing](https://aws.amazon.com/lambda/pricing/) · [DynamoDB on-demand pricing](https://aws.amazon.com/dynamodb/pricing/on-demand/) · [API Gateway pricing](https://aws.amazon.com/api-gateway/pricing/) · [CloudWatch pricing](https://aws.amazon.com/cloudwatch/pricing/) · [ECR pricing](https://aws.amazon.com/ecr/pricing/) · [Secrets Manager pricing](https://aws.amazon.com/secrets-manager/pricing/) · [EventBridge pricing](https://aws.amazon.com/eventbridge/pricing/)

## Cloud validation and cleanup

CloudFormation created `clear-air-window-dev` with 26 resources in `ap-southeast-2`. The [deployed IAM-authenticated API](https://vzib4lclp1.execute-api.ap-southeast-2.amazonaws.com/dev) uses the `dev` stage. All three Lambda functions reached `Active`, the four DynamoDB tables reached `ACTIVE`, and the two Asia/Kolkata schedules were verified as `DISABLED`. The observations, forecasts and jobs tables reported TTL `ENABLED`. The deployed IAM policies restrict secret reads to ingestion and API. All four log groups reported 14-day retention and the three Lambda error alarms were `OK` when checked.

The manual bootstrap started at 20:13:27 IST on 15 December and stored **326 observations**. DynamoDB confirmed the following PM2.5 and PM10 counts and the availability of each station's most recent PM2.5 measurement, observed at 18:00 IST.

| Station | PM2.5 rows | PM10 rows | Latest PM2.5 available (IST) |
| --- | ---: | ---: | --- |
| `openaq:235` | 59 | 59 | 20:13:31.243 |
| `openaq:17` | 59 | 59 | 20:13:36.061 |
| `openaq:6952` | 45 | 45 | 20:13:39.257 |

The duplicate bootstrap job ID returned `duplicate`. A forecast explicitly requested for the 20:00 IST issue returned `awaiting_issue_time` for all three stations, confirming the new observations did not enter that issue while loaded in DynamoDB. A manual invocation using a nominal 20:05 IST Scheduler timestamp also kept the 20:00 cutoff and rejected a duplicate delivery. The first eligible issue is 21:00 IST.

The corrected release also passed incremental ingestion for all three stations. The 20:22 IST poll accepted 42 repeated readings as duplicates, with zero inserts, zero revisions and zero failed requests. The ingestion job took 10.40 seconds.

Lambda's first bootstrap report recorded 37.70 seconds and 327 MiB peak memory. The ingestion audit measured 12.87 seconds for the history phase after station registration. The duplicate invocation took 27 ms. The first pre-cutoff forecast invocation recorded 4.68 seconds and 324 MiB, with 81 ms inside the job. The first execution environments reported approximately 10 seconds in the initial INIT phase. These are individual cloud samples.

The initial authenticated API smoke test showed FastAPI received the named stage prefix and returned 404 on health and readiness. The fix removes the exact named stage segment before Mangum routes HTTP API v2 requests. Both stage-prefixed and stage-free events passed the local adapter tests. The corrected release passed the live API smoke tests for unsigned rejection (403), signed health and readiness (200), registry and nearby discovery, station details and observations, analytics and chart retrieval, replay blocking, and partial forecast batch responses. At the 20:00 IST issue, the API reported `awaiting_issue_time` for Anand Vihar. API Gateway access logs recorded 4,205 ms for the first successful request after the update, 55–126 ms for the sampled warm requests outside discovery, and 1,307 ms for nearby discovery.

At **21:00 IST on 15 December 2026**, the first eligible issue produced **three successful forecasts and zero abstentions**. Each forecast contained six ordered Q10/Q50/Q90 horizons. The first job took 1,031.73 ms in the handler. Repeating the same job ID returned `duplicate`. A new job ID for the same issue returned three identical cached forecasts in 8.64 ms. A consistent DynamoDB read confirmed all three persisted records, and the signed API smoke test confirmed forecast cache reuse.

| Station | Training match | One-hour Q10 | Q50 | Q90 |
| --- | --- | ---: | ---: | ---: |
| `openaq:235` Anand Vihar | Seen | 41.21 | 69.98 | 95.51 |
| `openaq:17` R K Puram | Unseen | 43.14 | 87.30 | 163.24 |
| `openaq:6952` F-Block, Sirsa | Unseen | 42.91 | 65.13 | 93.27 |

Concentrations are in µg/m³. The plot covers all six horizons.

![Six-hour cloud forecasts and Q10–Q90 intervals for the three onboarded stations](aws_cloud_forecast_uncertainty.png)

CloudWatch measured 2,851 ms initialization and 1,351 ms execution for the first eligible forecast invocation, with 331 MiB peak memory. The warm duplicate and cache invocations took 18.79 ms and 40.61 ms at the Lambda boundary. A follow-up check on 16 December found CloudFormation `UPDATE_COMPLETE`, signed readiness HTTP 200, unsigned health HTTP 403, and both schedules disabled before their separate activation.

## Scheduled operation

CloudFormation change set `enable-schedules-20261215-190658` reached `UPDATE_COMPLETE`. The two existing schedules reported `ENABLED` at 00:37:34 IST on 16 December 2026. The change set modified only the state of `IngestionSchedule` and `ForecastSchedule` in place. Ingestion runs at :20 and :50, and forecasting runs at :05 against the :00 issue, all in `Asia/Kolkata`.

The API baseline ending at 00:37 IST recorded 32 requests in the preceding 24 hours. Access logs and metrics agreed on 22 HTTP 200 responses, five HTTP 403 responses, five HTTP 404 responses and zero 5xx responses. The Free plan was active with US$139.999135 in remaining account credits. Cost Explorer displayed US$0.00 net unblended cost among Sydney entries returned for the month to date. The newest deployment usage was absent from that snapshot and the account denied the `Project` cost-tag lookup, so the recorded figure is not a project-only or real-time cost. The scoped monthly planning estimate above remains US$2.50–$2.80 before credits at modeled usage. [AWS billing data refresh](https://docs.aws.amazon.com/us_en/awsaccountbilling/latest/aboutv2/differences-billing-data-cost-explorer-data.html)

The 00:50 IST automatic ingestion started at 00:50:25.954. The DynamoDB job audit recorded three successful stations, no failures, 24 inserts, four revisions and 38 duplicates in 10.92 seconds. The latest PM2.5 measurements were observed at 22:00 IST on 15 December and became available in DynamoDB between 00:50:28.701 and 00:50:36.735 IST on 16 December.

A point-in-time DynamoDB read for 00:00 IST excluded all 24 later arrivals and returned the earlier revisions for the four corrected readings. The comparison used the automatically ingested observations and their stored availability timestamps.

The first automatic forecast started at 01:05:52.037 IST for the **01:00 IST issue**. All three stations produced six ordered Q10/Q50/Q90 horizons. CloudWatch logged completion for both the first ingestion and forecast, matching the DynamoDB job IDs `scheduled-20261215T192000Z` and `scheduled-20261215T193500Z`. The forecast handler took 525.18 ms. Lambda reported 14,479 billed ms for ingestion and 3,359 billed ms for forecasting. Together those durations represent about US$0.00033 in Lambda compute at the published rate, before credits and allowances. [AWS Lambda pricing](https://aws.amazon.com/lambda/pricing/)

Consistent DynamoDB reads matched all three persisted forecasts. Reconstructing their inputs at 01:00 IST reproduced the stored input fingerprint at every station. Every input had both observation and availability timestamps at or before the issue.

| Station | Input readings used | Latest input availability (IST) |
| --- | ---: | --- |
| `openaq:235` | 116 | 00:50:28.701 |
| `openaq:17` | 116 | 00:50:32.291 |
| `openaq:6952` | 88 | 00:50:36.735 |

The 16:52 IST snapshot on 16 December found both schedules still enabled and 49 CloudWatch Scheduler delivery attempts, matching 33 ingestion and 16 forecast job audits. Ingestion succeeded for all 99 station runs and forecasting succeeded for all 48 station runs, with zero abstentions. Scheduler published no target-error, throttle or dropped-invocation datapoints in that window. The last audited triggers were 16:50 for ingestion and 16:05 for forecasting. [CloudWatch metrics for EventBridge Scheduler](https://docs.aws.amazon.com/scheduler/latest/UserGuide/monitoring-cloudwatch.html)

The same snapshot showed 32 API requests over the preceding 24 hours, including ten 4xx responses and zero 5xx responses. Access logs recorded zero API requests between activation and this snapshot. A subsequent signed verification request returned HTTP 200 and served the cached 16:00 IST scheduled forecast for Anand Vihar. The AWS project was on the Free plan with US$139.98 in remaining credits. The Sydney month-to-date Cost Explorer estimate still rounded to US$0.00. Credit balance and Cost Explorer totals cover the AWS project, and billing data refreshes periodically. [AWS billing data refresh](https://docs.aws.amazon.com/us_en/awsaccountbilling/latest/aboutv2/differences-billing-data-cost-explorer-data.html)

The [AWS runbook](../infrastructure/README.md#disable-both-schedules-after-the-hackathon) contains the commands to disable both schedules through CloudFormation after the hackathon.

The [AWS runbook](../infrastructure/README.md) provides commands to validate and build, review and apply the change sets, upload the image, invoke ingestion and forecasting, run signed API smoke tests and query CloudWatch. Cleanup deletes the approved application stack first, then the registry stack, and schedules deletion of a project-created secret with a seven-day recovery window.
