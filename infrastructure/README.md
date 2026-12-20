# Clear Air Window on AWS

The Sydney dev deployment uses the `clear-air-window` AWS CLI profile and the `clear-air-window-dev` SAM stack. One private ECR image serves three Lambda functions. Ingestion pulls OpenAQ, forecasting reads issue-time DynamoDB history, and API Gateway invokes the FastAPI Lambda through Mangum. The image verifies `north-india-pm25-v2` against its frozen SHA-256. See the [deployment report](../reports/aws_deployment_report.md) for the approval scope and test results.

## Local workflows and preflight

Local development uses SQLite and reads the OpenAQ key from `.env` through python-dotenv. AWS reads `configs/aws_inference.yaml`, the table names and Region from the Lambda environment, and `AWSCURRENT` from a same-Region Secrets Manager ARN. Ingestion and API have access to that ARN. Forecast runs with DynamoDB and the frozen artifact. Do not place a secret value in template parameters, Docker build arguments or AWS CLI command arguments.

Follow the [Agent Toolkit setup instructions](https://raw.githubusercontent.com/aws/agent-toolkit-for-aws/refs/heads/main/setup-instructions/setup.md) for the new AWS experience. Sign in with a browser using `aws login --profile clear-air-window` when the current login expires. Use the existing AWS MCP Server and installed AWS agent skills. Temporary session credentials suffice.

```powershell
$profile = 'clear-air-window'
$region = 'ap-southeast-2'
aws configure get region --profile $profile
aws sts get-caller-identity --profile $profile --region $region
aws freetier get-account-plan-state --profile $profile --region $region
aws lambda get-account-settings --profile $profile --region $region
sam --version
sam validate --lint --template-file infrastructure/template.yaml --region $region
sam validate --lint --template-file infrastructure/ecr.yaml --region $region
```

Install `requirements-aws.txt` and `moto[dynamodb]==5.1.22` in a Python 3.14 dev environment to run `python -m unittest discover -s tests`. Add the SDK's CRT extra with `python -m pip install "botocore[crt]==1.42.97"` to use the browser-authenticated profile with `infrastructure.aws_operator`. The existing offline and archived replay tests use the local data and artifact paths in the project README. The serving image installs binary wheels. The build context includes the listed runtime assets.

```bash
python -m infrastructure.replay_image prepare data/runtime/phase3-replay.json
docker build --platform linux/amd64 --provenance=false -t clear-air-window:phase3-local .
docker run --rm --network none --platform linux/amd64 --memory 1536m --entrypoint /var/lang/bin/python \
  --mount "type=bind,source=$PWD/infrastructure/replay_image.py,target=/tmp/replay_image.py,readonly" \
  --mount "type=bind,source=$PWD/data/runtime/phase3-replay.json,target=/tmp/phase3-replay.json,readonly" \
  -e PYTHONPATH=/var/task clear-air-window:phase3-local /tmp/replay_image.py verify /tmp/phase3-replay.json
```

PowerShell can prepare the fixture and WSL can run the Docker commands from the equivalent `/mnt/c/...` checkout. For the Docker engine without Buildx, use `DOCKER_BUILDKIT=0 docker build --platform linux/amd64 -t clear-air-window:phase3-local .`. Both workflows must produce a single-architecture image.

## Storage, timing and permissions

| Table | Partition key | Sort key and access |
| --- | --- | --- |
| Stations | `station_id` | A sparse `station-directory` index lists station keys. The private `__quota#openaq` row coordinates pacing and is excluded from the index. |
| Observations | `station_id#pollutant` | Fixed UTC observed time, sensor and revision. A conditional transaction advances the head and adds an immutable revision. History queries each pollutant independently and selects the last eligible revision. |
| Forecasts | `station_id#model_version#artifact_digest` | `issue_at#mode`. A conditional write freezes an issued live forecast. |
| JobRuns | `job_type` | Execution or nominal schedule timestamp followed by job ID. Separate temporary `LOCK#job_id` items coordinate retries and record completed identifiers. |

History follows DynamoDB pagination even through filtered pages. Observations and job audits expire after 30 days. Forecasts and completed deduplication records expire after seven days. Retention checks apply on reads while DynamoDB TTL deletion runs asynchronously. These dev tables use on-demand capacity and stack deletion removes them.

The ingestion and forecasting jobs support up to five stations. They accept explicit `station_ids`, or the active OpenAQ registry when omitted. If the active registry exceeds five, supply an explicit cohort. Ingestion accepts `bootstrap_location_ids` to resolve sensor metadata and fetch up to 72 hours on the first poll. Startup reads projected station keys from an eventually consistent index. Explicit ID reads are strongly consistent. Polling and discovery share the configured OpenAQ rate, initially 30 requests per minute. The limiter covers workers in this stack. Set a lower shared limit or use a separate key if another deployment or local process uses the same credential concurrently.

Scheduler uses `Asia/Kolkata`. Ingestion runs at minutes 20 and 50 and forecast at minute 5. The nominal schedule timestamp identifies a retry and pins the issue at the preceding IST hour. A 10:05 invocation uses the 10:00 cutoff even after a delayed delivery. A newly retrieved observation becomes available at its real retrieval time. The serving contract is six PM2.5 horizons with Q10, Q50 and Q90, plus freshness, applicability and abstention statuses.

The authenticated deployment profile needs permissions to create and inspect CloudFormation change sets, deploy ECR and push an image, provision Lambda, DynamoDB, API Gateway, Scheduler and CloudWatch resources, and create and pass the project IAM roles. Operator access requires `cloudformation:DescribeStacks`, `lambda:InvokeFunction` on the project jobs, and `execute-api:Invoke` on the dev API for signed checks. CloudWatch and DynamoDB reads are needed for verification. The Scheduler role can invoke the two job functions only. The three runtime roles have separate policies scoped to the required tables, actions and log streams.

## Produce and apply change sets after approval

Use SAM CLI for validation. The application deploys through the CloudFormation SAM transform using the digest-addressed image. Direct template-body submission keeps SAM deployment independent of an S3 packaging stack. The commands below separate creating and executing changes. Review the actual AWS diff before each `execute-change-set`. Use a fresh change-set name for each release.

1. Create and inspect the ECR bootstrap change set. Execute the approved change set and wait for the stack.

   If `phase3-ecr-review` still reflects the repository template, use that change-set name and start at inspection.

   ```powershell
   $registryStack = 'clear-air-window-dev-ecr'
   $registryChange = 'dev-ecr-v1'
   aws cloudformation create-change-set --stack-name $registryStack --change-set-name $registryChange --change-set-type CREATE --template-body file://infrastructure/ecr.yaml --profile $profile --region $region
   aws cloudformation wait change-set-create-complete --stack-name $registryStack --change-set-name $registryChange --profile $profile --region $region
   aws cloudformation describe-change-set --stack-name $registryStack --change-set-name $registryChange --profile $profile --region $region --query 'Changes[].ResourceChange'
   aws cloudformation execute-change-set --stack-name $registryStack --change-set-name $registryChange --profile $profile --region $region
   aws cloudformation wait stack-create-complete --stack-name $registryStack --profile $profile --region $region
   ```

2. If you approved creating the project secret from the local key, run the following. Omit `--from-dotenv` for hidden interactive entry or use the ARN of an approved existing secret. The operator outputs the ARN.

   ```powershell
   $secretArn = python -m infrastructure.aws_operator create-openaq-secret --from-dotenv
   ```

3. Tag and push a verified image. Run the Docker commands from the same Docker engine used for the build. Use a new immutable tag each release. Retrieve the digest from ECR.

   ```powershell
   $repository = aws cloudformation describe-stacks --stack-name $registryStack --profile $profile --region $region --query 'Stacks[0].Outputs[?OutputKey==`RepositoryUri`].OutputValue | [0]' --output text
   $registry = ($repository -split '/')[0]
   $tag = 'phase3-v1'
   aws ecr get-login-password --profile $profile --region $region | docker login --username AWS --password-stdin $registry
   docker tag clear-air-window:phase3-local "${repository}:$tag"
   docker push "${repository}:$tag"
   $digest = aws ecr describe-images --repository-name clear-air-window-dev --image-ids "imageTag=$tag" --profile $profile --region $region --query 'imageDetails[0].imageDigest' --output text
   $imageUri = "${repository}@$digest"
   ```

   If Docker runs inside WSL while the browser-authenticated AWS CLI runs in PowerShell, use this in place of the Docker login, tag and push commands. The temporary Docker credentials are removed when the shell exits.

   ```powershell
   aws ecr get-login-password --profile $profile --region $region |
     wsl.exe -d Ubuntu --exec bash -lc 'set -e; cfg=$(mktemp -d); trap "rm -f -- \"$cfg/config.json\"; rmdir -- \"$cfg\"" EXIT; docker --config "$cfg" login --username AWS --password-stdin "$1"; docker tag clear-air-window:phase3-local "$2"; docker --config "$cfg" push "$2"' clear-air-publish $registry "${repository}:$tag"
   ```

4. Create and inspect the application change set. Keep schedules disabled in the first release. Use a fresh name and the actual image and secret parameters. `phase3-plan-preview-non-deployable` is for review only.

   ```powershell
   $stack = 'clear-air-window-dev'
   $change = 'phase3-v1'
   aws cloudformation create-change-set --stack-name $stack --change-set-name $change --change-set-type CREATE --template-body file://infrastructure/template.yaml --capabilities CAPABILITY_IAM CAPABILITY_AUTO_EXPAND --parameters "ParameterKey=ImageUri,ParameterValue=$imageUri" "ParameterKey=OpenAQSecretArn,ParameterValue=$secretArn" ParameterKey=ScheduleState,ParameterValue=DISABLED --profile $profile --region $region
   aws cloudformation wait change-set-create-complete --stack-name $stack --change-set-name $change --profile $profile --region $region
   aws cloudformation describe-change-set --stack-name $stack --change-set-name $change --profile $profile --region $region --query 'Changes[].ResourceChange'
   aws cloudformation execute-change-set --stack-name $stack --change-set-name $change --profile $profile --region $region
   aws cloudformation wait stack-create-complete --stack-name $stack --profile $profile --region $region
   aws cloudformation describe-stacks --stack-name $stack --profile $profile --region $region --query 'Stacks[0].Outputs'
   ```

For a redeploy, use `UPDATE`, a new image tag and digest, and the update waiter. Preserve the approved schedule state. When enabling schedules in a separately approved change set, use `ScheduleState=ENABLED` and preserve the verified image and secret parameters. To roll back a bad image release, deploy the previous verified digest while the registry retains it.

`IngestionImageUri` pins an image digest for the ingestion Lambda. With an empty value, ingestion uses the shared `ImageUri` like the forecast worker. For an ingestion-only release, update `IngestionImageUri`, use the previous values for the other parameters, and review the change set for a code-only update to `IngestionFunction` before executing it.

## Manual cloud smoke tests

Check that the stack is complete, the three Lambda states are active, DynamoDB tables are active and both schedules are disabled. Use the signed API tool for health, readiness, registry, observations, forecasts and analytics. An unsigned call should get HTTP 403. Test the bounded batch and confirm the replay route returns 404.

To repeat the checks on the existing dev deployment from the project root in PowerShell, activate the project virtual environment and use the following.

```powershell
aws sts get-caller-identity --profile clear-air-window --region ap-southeast-2
aws cloudformation describe-stacks --stack-name clear-air-window-dev --profile clear-air-window --region ap-southeast-2 --query 'Stacks[0].{Status:StackStatus,Outputs:Outputs}'
python -m infrastructure.aws_operator api /ready
python -m infrastructure.aws_operator smoke --station openaq:235
```

Within the seven-day forecast retention period, verify cache reuse against the recorded successful issue from 15 December 2026. Use a fresh job ID for each run so it reads the stored forecast. Reuse a job ID when checking job deduplication instead.

```powershell
$event = @{
    station_ids = @('openaq:235', 'openaq:17', 'openaq:6952')
    issue_at = '2026-12-15T21:00:00+05:30'
    job_id = "verify-cache-$([guid]::NewGuid().ToString('N'))"
} | ConvertTo-Json -Compress
python -m infrastructure.aws_operator invoke forecast $event
```

Expect three successful station forecasts, six ordered Q10/Q50/Q90 horizons per station and three cache hits while that issue is retained. The commands below check a fresh issue using current OpenAQ readings.

```powershell
python -m infrastructure.aws_operator api /health
python -m infrastructure.aws_operator api /ready
python -m infrastructure.aws_operator invoke ingestion '{"bootstrap_location_ids":[235,17,6952],"job_id":"bootstrap-001"}'
python -m infrastructure.aws_operator api '/api/v1/stations/openaq:235/observations?pollutant=pm25&limit=3'
python -m infrastructure.aws_operator api '/api/v1/analytics/summary'
```

Inspect `first_seen_at`, `ingested_at` and the observation age. Wait until the first elapsed IST hour **after** bootstrapped inputs were available. Then invoke forecasting. Check successful and abstained station results, all six ordered quantiles on a success, and the cache hit on a rerun of the same issue under a different manual job ID. Use `issue_at` to pin a manual rerun if an hourly boundary passes between commands.

```powershell
python -m infrastructure.aws_operator invoke forecast '{"station_ids":["openaq:235","openaq:17","openaq:6952"],"job_id":"forecast-001"}'
python -m infrastructure.aws_operator invoke forecast '{"station_ids":["openaq:235","openaq:17","openaq:6952"],"job_id":"forecast-cache-001"}'
python -m infrastructure.aws_operator api /api/v1/stations/openaq:235/forecast
python -m infrastructure.aws_operator api /api/v1/forecasts/batch --json '{"station_ids":["openaq:235","openaq:999"]}'
python -m infrastructure.aws_operator smoke --station openaq:235 --expect-forecast
aws logs tail /aws/lambda/clear-air-window-dev-ingestion --since 30m --profile $profile --region $region
aws logs tail /aws/lambda/clear-air-window-dev-forecast --since 30m --profile $profile --region $region
aws logs tail /aws/lambda/clear-air-window-dev-api --since 30m --profile $profile --region $region
aws logs tail /aws/apigateway/clear-air-window-dev --since 30m --profile $profile --region $region
```

On PowerShell versions with legacy native argument quoting, save JSON to a file and use `aws lambda invoke --cli-binary-format raw-in-base64-out --payload fileb://path/to/event.json` with the project function name and an output path. Log `job_finished`, `station_ingestion`, `station_forecast` and `forecast_cache` records carry timing, station and outcome data. Lambda REPORT lines provide billed and init duration and peak memory. Check CloudWatch error alarms and inspect partial provider failures even when Lambda itself reports success.

Enable schedules only after a successful eligible cloud forecast, verification of its cache and API, and separate approval. Then verify at least one scheduled ingestion and forecast, including nominal execution, cutoff and retry behavior. Named station IDs can be added later by an approved bootstrap invocation and, for continuous polling, an updated `Cohort` parameter.

## Monitor the running schedules

Before a presentation, run the Phase 4.1 pre-demo check with the existing AWS profile. It checks signed readiness, active schedules, observation freshness, station forecast availability, donor availability at the issue cutoff, and the PM2.5 estimates for two Delhi venues, Dhanbad and Bengaluru. The JSON includes the exact coordinates, requests, responses, latencies and station contributions. The command exits with a nonzero status if a required result is unavailable or fails verification.

```powershell
python -m evaluation.phase41_predemo --output reports/phase41_deployed_demo.json
```

Use the existing log groups and metrics. Match `job_finished` entries to the `scheduled-...` job records in `clear-air-window-dev-jobs`. A healthy forecast for a :05 trigger uses the :00 issue and includes only observations whose `available_at` is at or before that issue. Use CloudWatch dimensions `ApiId` and `Stage` in `AWS/ApiGateway` to monitor `Count`, `4xx`, `5xx` and latency. Use the `ScheduleGroup` dimension in `AWS/Scheduler` to monitor delivery attempts and errors. Check current credits in Free Tier and use Cost Explorer's Sydney view for estimated spend, allowing for billing data to refresh.

```powershell
$profile = 'clear-air-window'
$region = 'ap-southeast-2'
$stack = 'clear-air-window-dev'
$from = [datetime]::UtcNow.AddHours(-1).ToString('o')
$until = [datetime]::UtcNow.ToString('o')
aws logs tail /aws/lambda/clear-air-window-dev-ingestion --since 1h --profile $profile --region $region
aws logs tail /aws/lambda/clear-air-window-dev-forecast --since 1h --profile $profile --region $region
aws logs tail /aws/apigateway/clear-air-window-dev --since 1h --profile $profile --region $region
aws cloudwatch get-metric-statistics --namespace AWS/Scheduler --metric-name InvocationAttemptCount --dimensions "Name=ScheduleGroup,Value=$stack" --start-time $from --end-time $until --period 300 --statistics Sum --profile $profile --region $region
aws freetier get-account-plan-state --profile $profile --region us-east-1
```

## Disable both schedules after the hackathon

Set the existing stack's `ScheduleState` to `DISABLED` and retain all other parameters. Review the change set before execution. It should modify the ingestion and forecast schedules in place. This leaves the IAM-authenticated API and stored data available.

```powershell
$profile = 'clear-air-window'
$region = 'ap-southeast-2'
$stack = 'clear-air-window-dev'
$change = "disable-schedules-$([datetime]::UtcNow.ToString('yyyyMMdd-HHmmss'))"
$deployed = aws cloudformation describe-stacks --stack-name $stack --profile $profile --region $region --output json | ConvertFrom-Json
$parameters = @(
    $deployed.Stacks[0].Parameters | ForEach-Object {
        if ($_.ParameterKey -eq 'ScheduleState') {
            @{ ParameterKey = $_.ParameterKey; ParameterValue = 'DISABLED' }
        } else {
            @{ ParameterKey = $_.ParameterKey; UsePreviousValue = $true }
        }
    }
)
$parameterFile = New-TemporaryFile
try {
    ConvertTo-Json -InputObject $parameters -Depth 4 | Set-Content -Encoding utf8 $parameterFile.FullName
    aws cloudformation create-change-set --stack-name $stack --change-set-name $change --change-set-type UPDATE --use-previous-template --parameters "file://$($parameterFile.FullName)" --capabilities CAPABILITY_IAM CAPABILITY_AUTO_EXPAND --profile $profile --region $region
} finally {
    Remove-Item -LiteralPath $parameterFile.FullName
}
aws cloudformation wait change-set-create-complete --stack-name $stack --change-set-name $change --profile $profile --region $region
aws cloudformation describe-change-set --stack-name $stack --change-set-name $change --profile $profile --region $region --query 'Changes[].ResourceChange.{Action:Action,Resource:LogicalResourceId,Replacement:Replacement}'
```

After confirming the change set targets the two schedules, execute it and verify both states.

```powershell
aws cloudformation execute-change-set --stack-name $stack --change-set-name $change --profile $profile --region $region
aws cloudformation wait stack-update-complete --stack-name $stack --profile $profile --region $region
aws scheduler get-schedule --name clear-air-window-dev-ingestion --group-name $stack --profile $profile --region $region --query State --output text
aws scheduler get-schedule --name clear-air-window-dev-forecast --group-name $stack --profile $profile --region $region --query State --output text
```

Both commands should return `DISABLED`. An invocation already delivered to Lambda can still finish. Check the recent Lambda logs if you need to confirm the last completed run.

## Cleanup

After explicit approval to remove dev data, delete the application stack, then the registry stack. Deleting the registry stack removes its images. Delete the project secret with a recovery window only if it was created for this project. Let shared pre-existing secrets remain under their original owner.

```powershell
aws cloudformation delete-stack --stack-name clear-air-window-dev --profile $profile --region $region
aws cloudformation wait stack-delete-complete --stack-name clear-air-window-dev --profile $profile --region $region
aws cloudformation delete-stack --stack-name clear-air-window-dev-ecr --profile $profile --region $region
aws cloudformation wait stack-delete-complete --stack-name clear-air-window-dev-ecr --profile $profile --region $region
aws secretsmanager delete-secret --secret-id clear-air-window/dev/openaq --recovery-window-in-days 7 --profile $profile --region $region
```

Forecast eligibility still depends on real OpenAQ reporting continuity and geographical applicability. This dev stack uses IAM-signed endpoints, in-region default encryption, 14-day log retention, and no alert notification destination. CORS origins are empty unless an HTTPS origin is supplied. The observability report must capture cloud execution and cold/warm measurements after approval.
