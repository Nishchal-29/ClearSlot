# Online inference validation

Model `north-india-pm25-v2`, artifact schema 2. SHA-256 `b96ecb6a4491a84788b00558b5f7e1f303dd21c53202f4f2d44338251f944136`.

Actual replay used Recent OpenAQ public archive at 2026-12-11T17:30:00+00:00. The API returned {'ok': 5, 'stale': 2, 'unsupported_region': 1, 'insufficient_data': 1} across real stations and labelled simulated scenarios. The validation exported 793 input rows.

## Implementation

- The flattened `clear_air` package supplies unchanged feature engineering and quantile inference. A model service verifies the frozen checksum, version, feature order and dependency compatibility.
- `backend/provider.py` implements OpenAQ discovery, sensor selection, retry and rate controls, and hourly normalization. The registry uses provider-qualified IDs with conservative name and coordinate matching to training metadata.
- `backend/storage.py` stores independent pollutant availability and immutable revisions in SQLite WAL mode. `backend/services.py` applies the cutoff before joining inputs and caches forecasts by artifact, issue and mode.
- `backend/app.py` exposes health, registry, history, forecast, replay and analytics routes. `backend/jobs.py` exposes the scheduled service operations for the CLI and cloud handlers.

## Replay outcomes

| Station | Identified in training | Applicability | Status | Leads |
| --- | --- | --- | --- | ---: |
| openaq:235 | True | in_domain | ok | 6 |
| openaq:5551 | True | in_domain | ok | 6 |
| openaq:17 | False | in_domain | ok | 6 |
| openaq:8319 | False | in_domain | stale | 0 |
| openaq:6952 | False | near_coverage | ok | 6 |
| openaq:412 | False | outside_coverage | unsupported_region | 0 |
| scenario:delay_3h | True | in_domain | ok | 6 |
| scenario:stale_9h | True | in_domain | stale | 0 |
| scenario:short_history | True | in_domain | insufficient_data | 0 |

## Local timings

Cold artifact load took 49.10 ms. SQLite and ASGI observation history took 30.67 ms. The replay API batch took 841.23 ms.
Full validation elapsed 12593.37 ms. Process RSS at measurement was 299.06640625 MiB.

| Stations | First call (ms) | Repeat (ms) | First hits | Repeat hits | Valid forecasts |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 108.82 | 14.03 | 0 | 1 | 1 |
| 5 | 440.59 | 85.11 | 0 | 5 | 5 |
| 10 | 867.72 | 160.76 | 0 | 10 | 10 |
| 50 | 5012.76 | 927.45 | 0 | 49 | 49 |

The benchmark uses stored historical input. Replay revalidates its input fingerprint even on a hit. Warm live cache lookups can skip fetching and comparing input rows.

## Availability and remaining verification

Authenticated OpenAQ validation status for this run was `openaq_key_missing`. Run `python -m backend validate --live` with an OpenAQ key and repeat after the next Indian local hour boundary for newly ingested observations. The replay uses observation time and latest stored values. Public archive inputs use complete quarter-hour groups or exactly aligned hourly records. Archived station acceptance verifies serving behavior. Geographic accuracy requires a separate evaluation.

See the project README for setup, API contracts and tests. The Phase 3 integration notes describe the repository and handler contracts for subsequent cloud deployment.

## Verification

- 23 automated tests passed, including the nine pre-existing ML tests. The archived regression returned the exact saved V2 quantiles.
- The clean backend environment loaded the frozen bundle and served seen and unseen replay forecasts over Uvicorn loopback without notebook packages.
- The online notebook saved 17 outputs across 7 executed code cells. The previous nine notebooks remain available.
- An unauthenticated request to the live OpenAQ v3 endpoint returned HTTP 401.
