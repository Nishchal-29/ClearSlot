# ClearSlot

ClearSlot helps people choose **where and when to plan an outdoor activity** when PM2.5 levels vary across grounds and throughout the day. It compares complete activity windows, explains the monitoring evidence behind each estimate, and lets users adjust their plan through **ClearSlot Guide**.

**[Open the live ClearSlot app](https://main.d31c1k7xsau0zd.amplifyapp.com/)**. The hosted dashboard is public.

## Contents

- [Problem and solution](#problem-and-solution)
- [What you can do](#what-you-can-do)
- [System architecture](#system-architecture)
- [PM2.5 data and machine learning](#pm25-data-and-machine-learning)
- [Recommendation and optimization engine](#recommendation-and-optimization-engine)
- [Conversational planning and generative AI](#conversational-planning-and-generative-ai)
- [AWS architecture and deployment](#aws-architecture-and-deployment)
- [Run locally](#run-locally)
- [API examples](#api-examples)
- [Reproduce the model and run checks](#reproduce-the-model-and-run-checks)
- [Repository guide](#repository-guide)

## Problem and solution

A campus cricket captain may have two grounds and several possible practice times. One ground might have a nearby monitor with a fresh reading. Another might depend on a monitor several kilometres away that last reported hours ago. A comparison based on the latest number alone gives both readings equal weight and can hide a short pollution peak during practice.

ClearSlot starts with an activity, a duration, an availability window, and one or more grounds. It forecasts hourly PM2.5 from eligible station histories, estimates conditions at each ground, and ranks the complete venue and time combinations. The result includes the expected mean and peak, uncertainty where available, and the age, distance, and influence of contributing monitors. When local evidence is insufficient, the app can use a regional forecast and explains what that source can support.

## What you can do

| Feature | What it does |
| --- | --- |
| **Manual planning** | Find nearby sports grounds, select a map pin, edit its name, or reuse a saved ground. Choose an activity, duration, and future hours in India Standard Time (IST). |
| **Voice and text planning** | Describe a plan in natural language. Answer follow-up questions about missing details, edit the transcript or extracted fields, and confirm the grounds before comparing. |
| **Recommendations** | View ranked activity windows, hourly PM2.5 charts, alternatives, and trade-offs. Local windows use balanced ranking. Regional windows use the lowest predicted mean PM2.5. |
| **Monitoring evidence** | Inspect contributing stations, report timestamps, distances, contribution weights, and evidence strength. |
| **Decision insights** | See why a window ranked first, how close the alternatives were, and why a regional forecast was used when applicable. |
| **ClearSlot Guide** | Ask follow-up questions about the current comparison. A request to shift the start or change the duration can run the recommendation engine again. |
| **About and Model Insights** | Explore the AWS architecture, training station distribution, forecast errors by lead, uncertainty coverage, and performance on stations held out from training. |

Saved grounds are stored in the browser. Nearby place search uses Amazon Location Service in the hosted app, and the map shows OpenStreetMap attribution.

## System architecture

```mermaid
flowchart LR
    A["XKDR and OpenAQ archives"] --> B["Offline data preparation and training"]
    W["Open-Meteo ERA5 research inputs"] --> B
    B --> C["Frozen quantile model bundle"]
    O["OpenAQ live station readings"] --> D["Observation ingestion and storage"]
    C --> E["Hourly station inference"]
    D --> E
    E --> F["Venue-level spatial estimates"]
    R["Open-Meteo CAMS Global"] --> F
    U["React dashboard"] --> G["FastAPI planning API"]
    G --> H["Window optimizer"]
    F --> H
    H --> S["Recommendation snapshot"]
    S --> J["ClearSlot Guide"]
    U --> J
    N["Amazon Nova Lite"] --> J
    J -->|"Changed plan"| H
```

The offline pipeline writes a versioned model bundle, feature schema, calibration metadata, and evaluation outputs. The online pipeline uses the same feature and inference code with point-in-time observation reads. The optimizer takes one batch of hourly venue forecasts and reuses it across candidate windows. Each recommendation can produce a short-lived snapshot for grounded explanations and follow-up questions.

### Technology stack

| Layer | Technologies |
| --- | --- |
| Web app | React 19, TypeScript, Vite, Leaflet, Recharts, and AJV validation generated from the API contract |
| API and validation | Python 3.14, FastAPI, Pydantic, Uvicorn for local serving, HTTPX, and Mangum in Lambda |
| Storage | SQLite for local station, observation, forecast, and job data. DynamoDB for AWS deployment. |
| Machine learning | pandas, NumPy, scikit-learn histogram gradient boosting, joblib model bundles, and Parquet datasets |
| NLP and generative AI | Amazon Nova Lite through the Amazon Bedrock Converse API, strict JSON schemas, and validated recommendation snapshots |
| Speech | Browser Web Speech API for the hosted app. Faster Whisper with CPU INT8 inference and PyAV for local development. |
| Deployment and operations | GitHub, AWS Amplify Hosting, CloudFormation, containerized Lambda workers, EventBridge Scheduler, and CloudWatch |

The frontend generates runtime validators for core API responses during development and production builds. It uses lazy loading for chart-heavy views and distinguishes when a station recorded an observation, when a forecast was issued, and when a comparison was prepared.

## PM2.5 data and machine learning

### Sources and dataset

| Source | Role |
| --- | --- |
| [XKDR India Air Quality Database](https://airquality.xkdr.org/) | Primary historical PM2.5 and optional PM10 data used for offline training. The dataset includes CPCB and U.S. AirNow reporting sources. |
| [OpenAQ](https://docs.openaq.org/) | Live monitoring data and archive backfill for suitable historical station matches. Station coordinates, sensor identifiers, and timestamps support provenance checks. |
| [Open-Meteo historical weather](https://open-meteo.com/en/docs/historical-weather-api) | ERA5 weather covariates for a retrospective experiment. The serving model uses pollution history and calendar features. |
| [Open-Meteo air quality](https://open-meteo.com/en/docs/air-quality-api) | CAMS Global regional PM2.5 estimates used when the local model cannot support a venue or hour. |

The V2 dataset represents **50 North India stations** on an hourly IST grid from **November 25, 2025 through November 24, 2026**. The packaged metrics record **438,000 station-hours**, including **411,692 with valid PM2.5**, for **94.0% completeness**. The station selection policy considers historical completeness, winter coverage, spatial separation, and geographic balance. Missing hours remain visible on the grid, and matched archive backfill retains its provenance. [Model card](reports/model_card.md)

### Training pipeline

1. **Clean and align.** Normalize concentration units and timestamps, validate station and sensor identities, record source flags, and align measurements to whole IST hours.
2. **Build causal features.** Use past pollution readings, changes and rolling statistics, missingness and freshness information, calendar features, and the forecast lead. The serving artifact has **50 features**, with PM10 optional. Coordinates assess geographical applicability.
3. **Build labels and split chronologically.** The label for horizon `h` is observed PM2.5 at issue time plus `h` hours, for leads 1 through 6. The default configuration allocates 65% train, 10% validation, 10% calibration, and 15% test, in time order. The station holdout experiment is a separate generalization check.
4. **Fit three quantile estimators.** Three horizon-conditioned histogram gradient boosting regressors estimate **Q10**, **Q50**, and **Q90**. Q50 is the median forecast. The outer quantiles form a nominal 80% interval for a single station and valid hour.
5. **Calibrate and evaluate.** Calibrate the tails using a separate time partition, with offsets by lead and observation age where data supports them. Compare against baselines such as persistence, which carries the latest usable PM2.5 reading forward.
6. **Freeze the serving artifact.** Startup verifies the model checksum, version, forecast horizons, and feature order before serving predictions.

### Historical performance

Selected values from the held-out temporal evaluation bundled in the dashboard. MAE is mean absolute error, and interval coverage is the fraction of observed values inside the Q10–Q90 range.

| Lead | Model MAE (µg/m³) | Persistence MAE (µg/m³) | Observed interval coverage |
| --- | ---: | ---: | ---: |
| 1 hour | 11.15 | 12.43 | 81.8% |
| 3 hours | 19.60 | 24.79 | 80.1% |
| 6 hours | 24.69 | 34.80 | 77.6% |

The dashboard includes all six leads, interval width, an observed-versus-predicted example, and a comparison of stations included in training and stations held out. Historical results describe the tested station forecasts. Live accuracy and availability depend on monitor coverage, reporting delays, and current conditions. [Packaged metrics](frontend/public/model-insights.json) · [Engineering summary](reports/engineering_summary.md)

### Serving and spatial estimates

- **Point-in-time ingestion.** The backend stores when a measurement was observed and when it first became available to ClearSlot. Revisions have their own availability timestamp. A measurement retrieved after the forecast issue can enter a later issue. In AWS, recent PM2.5 ingestion uses complete hours from OpenAQ’s on-demand aggregation, with a precomputed feed for older data and as a fallback.
- **Station eligibility.** The model checks recent PM2.5 history, observation freshness, and distance from the training network. The model uses 80 km and 250 km as applicability thresholds relative to the nearest training station. These thresholds are deployment heuristics.
- **Venue estimates.** The spatial service searches within **50 km** and uses up to **five** eligible contributing stations. It rejects observations older than **six hours**, prefers fresher observations, and avoids treating duplicate sensors or co-located stations as independent evidence.
- **Weights and reliability.** Raw weights decay with distance and observation age. Robust aggregation reduces the influence of forecasts that disagree sharply with the group. The response includes normalized weights, evidence scores, and effective station count. Nearby grounds may share contributing stations and can receive similar forecasts.
- **Regional fallback.** Local ML covers leads **1–6 hours**. In auto mode, regional CAMS Global estimates can cover eligible times within the configured **48-hour** regional horizon. CAMS Global represents a regional grid of about **45 km**, so nearby grounds can receive the same regional values. Regional results have no local monitoring weights or local uncertainty bounds.

## Recommendation and optimization engine

The engine enumerates every whole-hour start that fits the requested duration and availability at each venue. A two-hour window needs **three** valid hourly forecast points, including the start and finish. It rejects windows with missing forecasts or incompatible criteria.

For each remaining window, the backend integrates the hourly PM2.5 series using the trapezoidal rule. Dividing by duration gives the predicted mean concentration. The peak is the highest hourly point. The concentration-time integral uses µg·h/m³ and serves as an exposure proxy. Local windows can also include a heuristic range derived from hourly lower and upper bounds.

### Balanced ranking

The public planner uses the following cost for comparable local ML windows. **Lower is better.**

```text
balanced cost = mean PM2.5
              + 0.50 × (peak PM2.5 − mean PM2.5)
              + 0.50 × (upper window bound − lower window bound)
              + 10.0 × (1 − minimum hourly evidence score)
```

This gives the planner a reason to prefer a window with steadier pollution, narrower uncertainty, or stronger monitoring evidence even when another window has a slightly lower mean. The API also returns the individual penalties and diagnostics for station freshness, distance, coverage, and disagreement. The weights live in a versioned policy. [Ranking configuration](configs/recommendations.yaml)

- **Regional rankings** minimize predicted mean PM2.5. Two venues with the same regional grid cell and start time can share a representative result.
- **Source compatibility** keeps local and regional windows in separate rankings. Mixed windows are only compared with a matching source pattern at the same venue. The app can show several rankings without awarding an overall winner.
- **Pareto analysis** surfaces options whose trade-offs are worth comparing. A local option is dominated when another is at least as good on mean, peak, uncertainty width, and evidence deficit, and better on at least one.
- **Additional API strategies** include lowest predicted pollution and conservative ranking. Conservative ranking minimizes the local upper bound and requires complete bounds.

## Conversational planning and generative AI

### NLP before the comparison

Start with a typed message or an editable speech transcript. Nova Lite extracts a structured update containing fields such as activity, city, date, duration, start and finish constraints, and optional ground names. The backend validates the fields against a strict schema, interprets relative dates in IST, and calculates exact time boundaries. Missing or ambiguous details produce follow-up questions. Changing the city clears ground names carried over from the previous city unless the new turn supplies replacements. The user confirms search results or pins before any coordinates become part of the plan.

The hosted app uses browser speech recognition. ClearSlot sends the editable transcript through the same intent endpoint used for typed input. Browser support, microphone permissions, and recognition availability can vary, so the planner keeps a typed input path. Local development can use Faster Whisper to transcribe a bounded audio recording through the local API.

### Generative insights and ClearSlot Guide

After comparing a plan, the API can save a **session-bound recommendation snapshot** with the validated results and original constraints. Snapshots expire after **30 minutes** by default. Decision Insights explains why the preferred slot won, how close the alternatives were, and what the forecast source means for the comparison. Nova Lite can prioritize known factors, alternatives, and limitations. The backend validates those references and writes the explanation using the snapshot values.

ClearSlot Guide implements a bounded **agentic workflow**. Nova Lite identifies the question type, and the backend chooses the action:

| User question | What ClearSlot does |
| --- | --- |
| “Why was this ground recommended?” | Reads the chosen window, its source, and the ranking criteria from the snapshot. |
| “Why is monitoring reliability moderate?” | Explains the stored station count, freshness, distance, and agreement where available. |
| “Why is the regional forecast being used?” | Explains the recorded fallback reason and regional grid limits. |
| “What is my next-best alternative?” | Reads the next candidate in the applicable ranking group. |
| “What if I start one hour later?” | Uses the preferred venue and duration to recalculate the requested start with the forecast and optimization service. |
| “What if I make it three hours?” | Reruns the original venues and availability with the new duration. It asks for clarification when the duration is missing. |

Model output is validated before it controls an action. The backend renders numerical answers from the saved or recalculated results, and validated deterministic explanations are available if the initial Bedrock explanation fails. The chat accepts follow-up turns and keeps suggested questions available throughout the conversation.

Public JSON write routes are allowlisted. The browser session scopes snapshot access, and the guest chat and intent endpoints use a shared request budget. Signed operations use AWS IAM. Provider credentials stay server-side.

## AWS architecture and deployment

The live project runs in **Sydney (`ap-southeast-2`)**. Amplify Hosting tracks GitHub `main` and serves the React app at the production URL.

```mermaid
flowchart TD
    GH["GitHub main"] --> HOST["AWS Amplify Hosting"]
    HOST -->|"Dashboard requests"| GW["Amazon API Gateway HTTP API"]
    GW --> API["AWS Lambda API"]
    EVENT["Amazon EventBridge Scheduler"] --> ING["Ingestion Lambda"]
    EVENT --> FC["Forecast Lambda"]
    OA["OpenAQ"] --> ING
    SM["AWS Secrets Manager"] --> ING
    SM --> API
    ING --> DB[("Amazon DynamoDB")]
    FC <-->|"Read observations and write forecasts"| DB
    API <-->|"Read forecasts and save snapshots"| DB
    API --> GEO["Amazon Location Service"]
    API --> AI["Amazon Bedrock / Nova Lite"]
    API --> METEO["Open-Meteo CAMS Global"]
    ECR["Amazon ECR"] --> ING
    ECR --> FC
    ECR --> API
    ING --> CW["Amazon CloudWatch"]
    FC --> CW
    API --> CW
```

| Service | Role in the deployed project |
| --- | --- |
| AWS Amplify Hosting | Builds the frontend from `frontend/` using Node.js 22, `npm ci`, and `npm run build`, then publishes `dist/`. |
| Amazon API Gateway | Exposes public dashboard endpoints under `/dev/public` and signed routes for operational access. |
| AWS Lambda | Runs the FastAPI API, scheduled ingestion, and frozen-model station forecasting. |
| Amazon EventBridge Scheduler | Polls **12 stations** at :20 and :50 IST and runs forecasts for **10 scheduled stations** at :05 IST. Venue forecasts may draw on other eligible stations. |
| Amazon DynamoDB | Stores station metadata, revisioned observations, immutable successful forecast issues, job records, snapshots, and guest request budgets. |
| Amazon Bedrock | Provides Nova Lite for structured intent extraction, explanation generation, and Guide question routing. |
| Amazon Location Service | Supplies hosted place search, nearby ground discovery, and reverse geocoding. |
| Amazon Elastic Container Registry (ECR) | Stores the Lambda container images. Deployments reference image digests. |
| Amazon CloudWatch | Records request, provider, and job logs and supports operational alarms. |
| AWS Secrets Manager | Supplies the OpenAQ credential to the authorized backend functions. |
| AWS IAM | Scopes permissions for the API, workers, and scheduler. |
| AWS CloudFormation | Manages the backend stack. `IngestionImageUri` supports a scoped ingestion-only image release. |

For frontend changes, a push to `main` triggers Amplify to build and publish. Backend releases use a verified ECR image and a reviewed CloudFormation change set. A backend-only commit can use Amplify’s per-commit build skip. The deployment runbook covers readiness, logs, rollback, and schedule controls. [Continuous deployment](frontend/docs/CONTINUOUS-DEPLOYMENT.md) · [AWS operations runbook](infrastructure/README.md)

Scheduled jobs use the invocation’s nominal schedule time to identify retries and duplicate deliveries. CloudWatch records when jobs complete and how many stations succeeded. DynamoDB job records provide the per-station outcome, including abstentions, and successful station forecasts are stored by station, model digest, and issue time.

## Run locally

### Option 1 · Frontend with the live API

Use this option for UI development with live forecasts, recommendations, and ClearSlot Guide. It needs **Node.js 22** and npm. Run the following from the repository root.

```bash
cd frontend
npm ci
```

Create `frontend/.env.local` with this public API address.

```dotenv
VITE_DATA_MODE=aws
VITE_PUBLIC_API_URL=https://vzib4lclp1.execute-api.ap-southeast-2.amazonaws.com/dev/public
```

Start Vite and open [http://127.0.0.1:5173](http://127.0.0.1:5173).

```bash
npm run dev
```

Vite proxies the public live API for local dashboard requests. The localhost **Plan by voice or text** flow uses the separate local backend on port 8000, so use Option 2 and the optional AI setup to develop that flow.

### Option 2 · Local API, SQLite, and frontend

Use **Python 3.14** and **Node.js 22**. The full local API needs a trusted model bundle and its matching `feature_schema.json` and `model_metadata.json`. The default location is `artifacts/north-india-2025-2026/`. The repository ignores large generated artifacts and data. Copy the verified bundle from your existing project checkout or reproduce a bundle using the training commands below.

From the repository root in **PowerShell**:

```powershell
python -m venv .venv
$python = '.\.venv\Scripts\python.exe'
& $python -m pip install -r requirements-aws.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Set `OPENAQ_API_KEY` in the root `.env` for live observations. The backend loads the file through python-dotenv at startup, and process environment variables take precedence. Launch from the repository root. Use `frontend/.env.local` for public Vite settings and the root `.env` for server settings.

```powershell
& $python -m backend bootstrap --location-id 235 17 6929 8118
& $python -m backend forecast --stations openaq:235 openaq:17 openaq:6929 openaq:8118
& $python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

On Linux or macOS, set up the environment as follows and run the same backend commands with `python`.

```bash
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-aws.txt
test -f .env || cp .env.example .env
```

For an already-registered station, `python -m backend refresh --stations openaq:235 openaq:17` polls and runs the station forecasts. Readings that first arrive after the current issue cutoff can become eligible at the next whole IST hour.

Set `VITE_DATA_MODE=local` in `frontend/.env.local`. In a second terminal:

```bash
cd frontend
npm ci
npm run dev
```

Open the dashboard at [http://127.0.0.1:5173](http://127.0.0.1:5173), API readiness at [http://127.0.0.1:8000/ready](http://127.0.0.1:8000/ready), and local API docs at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs).

### Optional · Local NLP and speech

For local Nova Lite use, authenticate with an existing AWS profile that can invoke `amazon.nova-lite-v1:0` in `ap-southeast-2`. For the project's browser-authenticated CLI profile:

```powershell
aws login --profile clear-air-window --region ap-southeast-2
$env:AWS_PROFILE = 'clear-air-window'
```

Run Uvicorn from that terminal. Typed intent extraction uses Bedrock. To enable local Bedrock explanations and Guide routing, add `BEDROCK_ENABLED=true` to the root `.env` and restart the API.

For local microphone transcription, install `requirements-voice.txt` into the same virtual environment. Supply an already downloaded Faster Whisper CTranslate2 model using `CLEARSLOT_WHISPER_MODEL_DIR`, or cache the model selected by `CLEARSLOT_WHISPER_MODEL` (default `small`). The transcriber runs with local model files and accepts recordings up to 30 seconds. The public website uses browser speech recognition.

With `VITE_DATA_MODE=aws` and no `VITE_PUBLIC_API_URL`, Vite expects the optional signed bridge at port **8787**. If the browser reports a connection refusal at that port, set the intended mode or start the bridge for signed API development. [Frontend modes and signed bridge](frontend/README.md)

## API examples

### Compare Delhi cricket windows

In PowerShell, use a future IST window so the example stays valid whenever you run it. Start with the local API above.

```powershell
$ist = [DateTimeOffset]::UtcNow.ToOffset([TimeSpan]::FromMinutes(330))
$start = [DateTimeOffset]::new($ist.Year, $ist.Month, $ist.Day, $ist.Hour, 0, 0, $ist.Offset).AddHours(1)
$plan = @{
    activity_type = 'cricket'
    duration_minutes = 120
    earliest_start = $start.ToString('o')
    latest_end = $start.AddHours(4).ToString('o')
    forecast_mode = 'auto'
    ranking_strategy = 'balanced'
    locations = @(
        @{ location_id = 'anand-vihar'; location_name = 'Anand Vihar'; latitude = 28.647; longitude = 77.315 },
        @{ location_id = 'yamuna'; location_name = 'Yamuna Sports Complex'; latitude = 28.663333; longitude = 77.312522 }
    )
}
$result = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/api/v1/recommendations' `
    -ContentType 'application/json' -Body ($plan | ConvertTo-Json -Depth 8)
$result.rankings | Select-Object forecast_source, ranking_strategy_used, eligible_window_count
```

Replace the venue list with a ground near **12.976, 77.599** for Bengaluru or **23.814, 86.441** for Dhanbad to exercise regional fallback when the provider is available. For hosted requests, use the configured public base URL and reuse the same random, 64-character lowercase hexadecimal `X-ClearSlot-Session` header across the recommendation, explanation, and follow-up calls. The dashboard handles this automatically.

### Main endpoints

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/ready` | Model and repository readiness |
| GET | `/api/v1/stations/{station_id}` | Station metadata and latest observation details |
| GET | `/api/v1/stations/{station_id}/forecast` | Latest station forecast and eligibility status |
| POST | `/api/v1/locations/forecast/batch` | Forecast multiple venues on hourly grids |
| POST | `/api/v1/recommendations` | Rank activity windows and create an explanation snapshot |
| POST | `/api/v1/recommendations/explain` | Generate validated Decision Insights from a recommendation ID |
| POST | `/api/v1/recommendations/ask` | Ask ClearSlot Guide about a snapshot or recalculate a changed plan |
| POST | `/api/v1/intent/parse` | Extract or validate structured planning fields |
| POST | `/api/v1/voice/transcribe` | Transcribe audio in the local server workflow |

The decision and forecast contracts expose explicit source labels and rejection reasons. The public hosted API exposes an allowlisted subset. [Frontend API contract](frontend/docs/BACKEND-CONTRACT.md)

## Reproduce the model and run checks

From the repository root with the Python environment activated, install the analysis requirements in addition to the local API dependencies.

```bash
python -m pip install -r requirements-dev.txt
python -m ML prepare --config configs/data.yaml
python -m ML train --config configs/training.yaml
python -m ML evaluate --config configs/evaluation.yaml
python -m ML export-demo --artifact-dir artifacts/north-india-2025-2026
```

Preparation caches provider data under `data/raw/`. Training uses the processed Parquet dataset and writes the model and metadata under `artifacts/`. To keep your verified bundle intact, use a copied training configuration with a different output directory for experiments. To serve a locally trained bundle, use a copy of the online settings with its actual artifact SHA-256 and matching model metadata. Select the settings file with `CLEAR_AIR_ONLINE_CONFIG`.

You can also run offline station inference against a chosen issue and history:

```bash
python -m ML infer --config configs/inference.yaml --history data/processed/north-india-2025-2026.parquet --stations site_301 --as-of "2026-10-25T10:00:00+05:30"
```

### Test and verify

```bash
python -m unittest discover -s tests -v
npm --prefix frontend run build
```

The regression suite includes observation revision timing, provider retries, frozen model replay, spatial evidence gates, window ranking, and Guide recalculation. Some tests require the local bundle and supporting data. For operators with the existing AWS CLI profile, the deployed checks can save their results separately:

```bash
python -m evaluation.predemo --output reports/phase41_predemo_latest.json
python -m evaluation.phase5_smoke --deployed --output reports/phase51_deployed_demo_latest.json
```

The pre-demo check evaluates local forecast evidence separately from regional fallback. A local-only check can abstain when monitors are stale, even if the public planner can still show a regional estimate.

## Repository guide

| Path | Contents |
| --- | --- |
| [`frontend/`](frontend/) | React dashboard, map and chart components, conversational UI, API client, and frontend build configuration |
| [`backend/`](backend/) | FastAPI, OpenAQ ingestion, observation and forecast repositories, and AWS Lambda handlers |
| [`backend/spatial/`](backend/spatial/) | Station selection, evidence weighting, venue interpolation, and regional fallback |
| [`backend/recommendations/`](backend/recommendations/) | Window scoring, optimization, source-compatible ranking, explanations, and ClearSlot Guide |
| [`ML/`](ML/) | Offline data preparation, feature engineering, training, calibration, evaluation, and inference |
| [`Audio/`](Audio/) | Local Faster Whisper transcription |
| [`configs/`](configs/) | Data, model, serving, spatial, recommendation, and explanation policies |
| [`infrastructure/`](infrastructure/) | AWS CloudFormation templates and operational runbook |
| [`evaluation/`](evaluation/) and [`tests/`](tests/) | Historical evaluation scripts, deployed smoke checks, and regression tests |
| [`reports/`](reports/) | Model card, engineering notes, and deployment evidence |

