# Clear Air Window API contract

The deployed Phase 5.1 Pydantic models define the request and response shapes. The frontend uses the exported [OpenAPI contract](phase6-openapi.json) and generated `src/types/generated.ts`. Build-time validators check environmental responses without compiling schemas in the browser.

| Method | Path | Use |
| --- | --- | --- |
| POST | `/api/v1/recommendations` | Compare eligible whole-hour activity windows using a common forecast grid. |
| POST | `/api/v1/recommendations/explain` | Explain one immutable recommendation snapshot. |
| POST | `/api/v1/locations/forecast` | Inspect one venue's hourly forecast and evidence. |
| POST | `/api/v1/locations/forecast/batch` | Inspect a shared hourly forecast grid for multiple venues. |
| GET | `/api/v1/stations/{station_id}` | Read authoritative coordinates for a displayed OpenAQ contributor. |
| GET | `/api/v1/analytics/summary`, `/api/v1/analytics/spatial`, `/api/v1/analytics/recommendations` | Precomputed model, spatial and decision evaluation. |
| GET | `/ready` | Verify model, repository and deployed API readiness. |

The planner maps its directory to `locations` with stable IDs, names and coordinates. Availability is serialized with `+05:30` and hourly alignment. There are at most 12 inclusive targets and five venues. The backend owns forecast-horizon availability, eligibility, ranking, uncertainty, comparability and all score calculations. A completed request can return partial coverage or no feasible recommendation.

Venue forecasts may mix local and regional hours. Regional fields preserve provider grid, model, resolution, retrieval time and the reason for falling back. Local-only evidence and uncertainty fields remain null when unavailable. The interface compares only within a server-defined group and preserves regional grid equivalence. The display reads the backend's score decomposition and weights.

The explanation route accepts the recommendation ID, `brief` or `detailed` and `en`. Snapshot IDs expire after 30 minutes or become inaccessible after signing identity/session changes. Move to a fresh plan before requesting an explanation again. Replay includes the verified explanation text but strips snapshot access IDs, CloudWatch metadata and request IDs.

Venue search, mapping and map pins are separate from the environmental contract. A venue directory item contains no station or PM2.5 data. Discovery timestamps describe place lookups, and observation, issue, generation and regional retrieval times are displayed independently.
