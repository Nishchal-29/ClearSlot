# ClearSlot

ClearSlot forecasts hourly station PM2.5 at leads of one through six hours. Each forecast includes Q10, Q50 and Q90 in µg/m³, the age of the latest PM2.5 observation and a geographical applicability status. The activity planner uses spatial forecasts to compare venue and time-window options. ClearSlot Guide explains recommendations and can recalculate them for a different start time or duration.

## Run the online service

Use Python 3.14 from the project root. The backend loads the existing V2 artifact and validates its checksum and feature schema at startup. The 50-feature serving model uses recent PM2.5, optional PM10 and calendar features. It uses coordinates to check geographical applicability.

```powershell
python -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r requirements-backend.txt
& $python -m backend bootstrap
& $python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

On Linux, use `python3.14 -m venv .venv`, activate it with `source .venv/bin/activate`, and replace `& $python` with `python`. The backend requirements include the inference requirements. Install `requirements-dev.txt` for the offline workflow, replay export and notebooks.

Put `OPENAQ_API_KEY=your_key_here` in the project-root `.env` to enable authenticated ingestion. The API and backend CLI load it automatically when launched from the project root. Existing process environment variables take precedence. Restart the API after editing `.env`. Configuration defaults live in `configs/online_inference.yaml`, and `.env.example` lists supported overrides. Replay is restricted to `APP_ENV=local`.

```powershell
& $python -m backend bootstrap --location-id 235 17 6952
& $python -m backend bootstrap --near 28.61 77.20 --radius-km 15 --limit 5
& $python -m backend ingest --stations openaq:235 openaq:17
& $python -m backend forecast --stations openaq:235 openaq:17
& $python -m backend refresh
& $python -m backend prune
```

Nearby discovery registers stationary OpenAQ locations that expose PM2.5. Bootstrap fetches up to 72 recent hours per pollutant. Incremental polling overlaps six hours so revisions can be detected. Each command runs independently of Uvicorn. Provider calls use a pooled client and default to 30 requests per minute per process. A subsequent job can reuse persisted observations even if OpenAQ is temporarily unavailable. [OpenAQ location API](https://docs.openaq.org/resources/locations) · [OpenAQ rate limits](https://docs.openaq.org/using-the-api/rate-limits)

### Observation and forecast time

SQLite stores an append-only observation revision history in UTC. Each row records interval end, initial retrieval, ingestion and known provider publication time. PM2.5 and PM10 are filtered separately on availability **before** they are joined into model input. An observation first obtained at 10:12 IST can first qualify for an 11:00 IST issue. Exact Indian local clock hours are required. Off-grid readings are retained for inspection and their timestamps are excluded from model input. Flagged readings are also excluded. The freshness limit is six hours. Up to 80 km is in-domain, up to 250 km is near coverage, and farther locations abstain. These are applicability heuristics.

The forecast cache is keyed by canonical station ID, issue hour, model version, artifact checksum and mode. A successful live issue is immutable. The response includes the original issue and age. Clients display `active_forecasts`, which excludes expired horizons. `forecast.forecasts` contains the original issued sequence for auditing. An explicit batch refresh is limited to five stations and leaves the request's hourly cutoff fixed before polling. New reports are eligible at later issue times.

### API

The API serves [local Swagger documentation](http://127.0.0.1:8000/docs). Useful endpoints are:

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health`, `/ready` | Model, repository and provider configuration |
| GET | `/api/v1/stations/nearby?latitude=28.61&longitude=77.20&radius_km=15&limit=10` | Discover and register nearby monitors |
| GET | `/api/v1/stations`, `/api/v1/stations/{station_id}` | Registry and freshness |
| GET | `/api/v1/stations/{station_id}/observations?pollutant=pm25&lookback_hours=72` | Paginated revision-aware observations |
| GET | `/api/v1/stations/{station_id}/forecast` | Latest valid forecast or explicit status |
| POST | `/api/v1/forecasts/batch` | Batch active forecasts, optional bounded refresh |
| POST | `/api/v1/forecasts/replay` | Local retrospective forecasts at an explicit historical origin |
| GET | `/api/v1/analytics/summary`, `/api/v1/analytics/catalogue`, `/api/v1/analytics/charts/{chart_id}` | Offline analytics exports |

Batch live request:

```json
{"station_ids":["openaq:235","openaq:17"],"force_refresh":false}
```

Replay request for the validation SQLite database:

```json
{"station_ids":["openaq:235","openaq:17"],"issue_at":"2026-12-11T23:00:00+05:30"}
```

See [actual replay responses](demo_assets/online_inference/forecasts.json). A newly bootstrapped station may return `awaiting_issue_time`. Other per-station statuses identify unsupported geography, stale readings, insufficient history, invalid inputs and provider or model failure. Status values travel with the response even when other stations in a batch succeed.

### Try the API from PowerShell

Run Uvicorn from the project root, then open a second PowerShell window:

```powershell
$base = 'http://127.0.0.1:8000'
Invoke-RestMethod "$base/ready"
$stations = @(Invoke-RestMethod "$base/api/v1/stations/nearby?latitude=28.61&longitude=77.20&radius_km=15&limit=5")
$stations | Select-Object station_id, name, distance_km, geographical_applicability
```

If a station was found, fetch its history and forecast using the ID returned by discovery:

```powershell
if ($stations.Count -gt 0) {
    $id = $stations[0].station_id
    .\.venv\Scripts\python.exe -m backend ingest --stations $id
    Invoke-RestMethod "$base/api/v1/stations/$id/observations?pollutant=pm25&lookback_hours=72"
    Invoke-RestMethod "$base/api/v1/stations/$id/forecast"
    $payload = @{ station_ids = @($id); force_refresh = $false } | ConvertTo-Json
    Invoke-RestMethod "$base/api/v1/forecasts/batch" -Method Post -ContentType 'application/json' -Body $payload
}
```

You can search from any valid coordinates in India. Results depend on whether OpenAQ has a stationary PM2.5 monitor within the requested radius, up to 25 km. For example, search Mumbai with `latitude=19.0760&longitude=72.8777`. Discovery and observation history can work there even when the forecasting model returns `unsupported_region` for the selected station. Forecast eligibility uses the station's distance from the North India training network, plus its data freshness and history. Predictions are for monitoring stations. [OpenAQ geospatial query limits](https://docs.openaq.org/using-the-api/geospatial)

### Reproduce validation

```powershell
& $python -m pip install -r requirements-dev.txt
& $python -m unittest discover -s tests -v
& $python -m backend validate --download-archive
& $python -m backend.notebook
& $python -m backend validate --live --location-id 235 5551 17 8319 6952 412
```

The replay uses data in `data/raw/openaq` and the OpenAQ metadata snapshot at `data/metadata/openaq_location_catalogue.json`. The offline preparation workflow supplies this snapshot and the processed dataset used for the 50-station benchmark. Replay uses `data/runtime/validation.db`, separate from the default online database. To inspect the replay over HTTP, set `SQLITE_PATH=data/runtime/validation.db` before starting Uvicorn. The validation notebook and plots read the saved replay output. Live validation requires an OpenAQ key and can initially return `awaiting_issue_time`. Repeat after the next local hour boundary to check real deployment inputs.

- [Online report](reports/online_inference_report.md) and [operational metrics](reports/online_inference_metrics.json)
- [Executed online notebook](notebooks/10_online_inference_pipeline.ipynb)
- [Phase 3 migration plan](infrastructure/README.md)

## Reproduce V2

Use Python 3.14. The full run targets November 25, 2025 through November 24, 2026 inclusive on the Indian local hourly grid. It selects 50 monitoring stations using observed PM2.5 completeness, winter coverage, station spacing and geographical balance.

**Windows PowerShell**

```powershell
python -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r requirements-dev.txt
& $python -m clear_air stations --config configs/data.yaml
& $python -m clear_air prepare --config configs/data.yaml
& $python -m clear_air train --config configs/training.yaml
& $python -m clear_air evaluate --config configs/evaluation.yaml
& $python -m clear_air export-demo --artifact-dir artifacts/north-india-2025-2026
& $python -m clear_air notebooks --artifact-dir artifacts/north-india-2025-2026
& $python -m unittest discover -s tests
```

**Linux**

```bash
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m clear_air prepare --config configs/data.yaml
python -m clear_air train --config configs/training.yaml
python -m clear_air evaluate --config configs/evaluation.yaml
python -m clear_air export-demo --artifact-dir artifacts/north-india-2025-2026
python -m clear_air notebooks --artifact-dir artifacts/north-india-2025-2026
python -m unittest discover -s tests
```

On Colab, start a local or connected runtime that uses Python 3.14, place the checkout in that runtime and run the Linux commands from its root. Preserve the `data/raw` and `artifacts` folders on persistent storage if you need to resume. To open existing notebooks, keep the checkout and companion datasets, artifacts and assets accessible at the documented project-relative paths.

The measurement API works with XKDR’s public credential. Set `XKDR_API_KEY` in your shell if using a private key. Preparation caches raw responses and records rejection reasons, provenance and source quality in `data/metadata`. A clean start may need several minutes for the bounded downloads. The feature cache keys on the input file and feature configuration. Training and evaluation run locally once the Parquet dataset is present. Use a different output directory for another run.

To verify training quickly using the previously downloaded Delhi history:

```bash
python -m clear_air train --config configs/smoke.yaml
```

The current flattened package exposes the V2 CLI. The online backend uses `clear_air.models.load_bundle` and `clear_air.inference.predict_request`.

## Run V2 station inference

```bash
python -m clear_air infer --config configs/inference.yaml --history data/processed/north-india-2025-2026.parquet --stations site_301 --as-of "2026-10-25T10:00:00+05:30"
```

Pass `--model PATH` to select a different trusted V2 artifact. Pass `--output PATH` to save the response or omit it for stdout. `--stations` selects one or more IDs from the input. Without this option, inference covers all IDs in the input. V2 accepts Parquet and CSV. Use `--config configs/inference.yaml` or `--v2` for CSV.

| Input | Contract |
| --- | --- |
| `station_id` | Stable monitoring-station identifier. An unseen ID can be used with its own coordinates and readings. |
| `timestamp` | ISO-8601 with offset, aligned to an Indian local clock hour. At least 25 hourly slots of context ending at issue time are needed. |
| `latitude`, `longitude` | Decimal degrees for the station. |
| `pm25`, `pm10` | Concentration in µg/m³, with blanks for missing values. PM10 is optional. |
| `available_at`, `ingested_at` | Optional ISO-8601 offset timestamps for when the input became available. If both are present, the later one controls eligibility. |
| Weather | Optional auxiliary inputs in research workflows. If supplied, use `weather_at` or `weather_valid_at` for the preceding whole UTC hour, and `weather_issue_at` for provenance when known. |

Pass `--live` to require known arrival times for measurements. Historical replay uses observed timestamps when arrival timestamps are unavailable. Each station response includes freshness and completeness, the nearest training-station distance, geographical applicability, a status and six ordered forecast records when eligible. The proximity rules of 80 and 250 km are deployment heuristics. They do not establish validated accuracy throughout those areas.

## Outputs

| Path | Contents |
| --- | --- |
| `data/metadata/` | Station catalogue, quality audits, selected stations and reasons for exclusions |
| `data/processed/north-india-2025-2026.parquet` | Complete station-hour grid with PM2.5 and PM10 source flags, plus archived weather |
| `artifacts/north-india-2025-2026/` | Bundle, calibration, schema, trial results, held-out predictions, metrics and replay examples |
| `notebooks/` | Nine executed notebooks covering data, training, evaluation, generalization and demo analytics |
| `reports/` | [Model card](reports/model_card.md), engineering summary, static figure and tabular metrics |
| `demo_assets/` | Interactive standalone dashboard, Plotly chart JSON, GeoJSON maps, metrics and example forecasts |

The implementation is in `clear_air/v2`. The modules cover configuration and I/O, provider acquisition and reconciliation, causal features, fitting, evaluation, inference, and analytics. V2 reuses the original timezone and unit normalization and the canonical hourly grid validator.

## AWS serverless integration

The [spatial estimation guide](reports/phase4_spatial.md) covers the location forecast APIs, evaluation, notebooks, local smoke tests and Phase 4 release review.

The [Phase 4.1 guide](reports/phase41_spatial.md) covers explicit forecast times and modes, on-demand history acquisition, the retrospective comparison and the API release gate.

The Phase 3 backend has a DynamoDB repository and three Python 3.14 Lambda entry points for OpenAQ ingestion, forecasting and the FastAPI API. The deployment uses a private ECR image, an IAM-authenticated HTTP API and EventBridge schedules that start disabled. The local backend continues to use SQLite and load the provider key from `.env`. See the [AWS runbook](infrastructure/README.md) for prerequisites, configuration, deployment and cleanup, and the [deployment report](reports/aws_deployment_report.md) for readiness and approval status.

The interval is nominal 80% for one station and valid hour. Read the [model card](reports/model_card.md) for actual coverage, data limitations and the scheduling backtest scope.

## Activity recommendations

`POST /api/v1/recommendations` ranks future activity windows using the existing PM2.5 forecasting service. See the [Phase 5 API, evaluation and release notes](reports/phase5_recommendations.md) for request examples, ranking behavior, demo captures and rollback details.

Phase 5.1 adds `balanced` ranking, candidate score breakdowns, Pareto alternatives and a separate grounded explanation endpoint. [Phase 5.1 API, evaluation and deployment review](reports/phase51_recommendations.md)

