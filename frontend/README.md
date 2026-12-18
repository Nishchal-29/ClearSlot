# Clear Air Window — simplified frontend

This folder is a focused replacement for the existing `frontend/` directory in `Nishchal-29/ClearSlot`. It keeps the current public API shape and reduces the everyday experience to four destinations: Home, Plan activity, My grounds and About.

## Product decisions implemented

- One clear primary action: **Plan an activity**.
- A short two-stage planning flow: choose grounds, then set activity availability.
- Recommendations appear as the result of planning, not as another top-level dashboard.
- The default results view shows the leading option and a small number of alternatives. Technical provenance is expandable under **Why this option?**.
- Local station-based and regional forecast groups remain separate when the API says they are not directly comparable. The interface does not invent an overall winner.
- The data-source name, forecast issue time, comparison preparation time, latest contributing station observation and observation age are displayed when the API provides them.
- No ground is described as medically safe. The footer and result page retain a short health/advisory limitation.
- The About page explains the product in plain language; the optional technical section is collapsed by default.
- The everyday interface does not use internal engineering terminology.

## Important persistence boundary

**My grounds currently saves favourites in this browser's `localStorage` only.** It does not claim account-based or DynamoDB persistence. The current backend repository has station, observation, forecast and scheduled-job storage, but does not expose authenticated user-ground endpoints. Cross-device saving requires an authenticated user identity and backend endpoints such as:

- `GET /api/v1/me/grounds`
- `PUT /api/v1/me/grounds/{ground_id}`
- `DELETE /api/v1/me/grounds/{ground_id}`

Do not describe this as cloud-saved until those routes and their DynamoDB storage are implemented and tested.

## Environment configuration

Copy `.env.example` to `.env` for local development and set the existing public API endpoint, including `/dev/public`:

```env
VITE_PUBLIC_API_URL=https://YOUR_API_ID.execute-api.ap-southeast-2.amazonaws.com/dev/public
```

The public endpoint is browser configuration, not a secret. Do not put AWS credentials, OpenAQ keys or provider secrets in any `VITE_*` variable.

When `VITE_PUBLIC_API_URL` is present:

- activity comparison calls `POST /api/v1/recommendations`;
- place search uses the existing public `/places/search-text`, `/places/search-nearby` and `/places/reverse-geocode` routes;
- recommendation POSTs include the per-tab `X-ClearSlot-Session` header expected by the public API gateway.

Without the API URL, location search uses Photon and nearby-place discovery uses the Overpass community service for low-volume preview only. Live activity comparisons are disabled; the frontend does not substitute invented PM2.5 values.

OpenStreetMap tiles include attribution. Public Photon/Overpass/tile services are shared community infrastructure, not an unlimited commercial API or a production SLA. Use the existing Amazon Location proxy for live place search and choose a properly supported tile/places provider for commercial scale.

Clear Air Window helps people compare outdoor activity locations and time windows using available air-quality forecasts and monitoring information.

Requirements: Node.js 22 and npm.

```bash
npm run dev
```

Open the Vite URL shown in the terminal, normally `http://localhost:5173`.

`http://localhost:5173`

## Environment configuration

Copy `.env.example` to `.env.local` when local overrides are required.

The hosted live build uses:

```env
VITE_PUBLIC_API_URL=https://YOUR_API_ID.execute-api.ap-southeast-2.amazonaws.com/dev/public
```

Use the existing deployed API URL, including `/dev/public`.

Other optional settings:

```env
VITE_DATA_MODE=
VITE_MAP_TILE_URL=
VITE_MAP_ATTRIBUTION=&copy; OpenStreetMap contributors
VITE_PHOTON_URL=
VITE_OVERPASS_URL=
```

Do not place AWS credentials, OpenAQ API keys or other private secrets in Vite environment variables.

`VITE_PUBLIC_API_URL` is public browser configuration, not a secret.

## Signed AWS development

Local live AWS requests use the server-side signing bridge.

From the repository root, start the bridge in the first terminal:

```powershell
.\.venv\Scripts\python.exe -m frontend.server.signing_proxy
```

The bridge runs at:

`http://127.0.0.1:8787`

In a second terminal:

```powershell
cd frontend
npm ci
npm run dev
```

Vite exposes the bridge through the same-origin `/bridge` path.

If your AWS session has expired, refresh the existing profile:

```powershell
aws login --profile clear-air-window --region ap-southeast-2
```

Restart the signing bridge after refreshing the session.

## Local inference

For local backend inference, use:

```env
VITE_DATA_MODE=local
```

in `.env.local`.

From the repository root, bootstrap the required data:

```powershell
.\.venv\Scripts\python.exe -m backend bootstrap --location-id 235 17 6929 8118
```

Start the API:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

Restart Vite after changing environment variables.

For archived demonstration data, use:

```env
VITE_DATA_MODE=recorded
```

This mode does not make live recommendation requests.

## Build and testing

Generate updated frontend API types when the backend OpenAPI contract changes:

```bash
npm run generate:types
```

Verify the TypeScript and production build:

```bash
npm run build
```

The build script performs a TypeScript check and a Vite production build. Generate and commit `package-lock.json` after the first successful `npm install`; after that, change the Amplify pre-build command from `npm install` to `npm ci` for reproducible CI builds.

## AWS Amplify monorepo hosting

The repository is a monorepo. Keep the Amplify app root set to `frontend` and use the monorepo `applications` structure in `amplify.yml`. Build output is `dist/`.

In Amplify environment variables, set `VITE_PUBLIC_API_URL` to the existing Sydney public API base URL. Do not replace it with the old prototype variable `VITE_API_BASE_URL`. Keep the current API Gateway CORS origin aligned with the deployed Amplify domain.

## Timestamp semantics

The existing recommendation API provides `requested_at`, `forecast_issue_at`, `generated_at`, station `observed_at`, and regional `retrieved_at` where applicable.

- **Forecast issued** means the forecast's issue time.
- **Comparison prepared** means when the recommendation calculation completed.
- **Station report time** means the source observation timestamp.
- **Regional forecast retrieved** means the regional provider retrieval timestamp when available.

The current local station contribution schema does not expose a separate ingestion/fetch timestamp in the recommendation response. The UI therefore does not relabel `generated_at` as a data-fetch time. To show the exact time the service retrieved local station observations, the backend should add a distinct source-fetch/ingestion timestamp to the response.

## Files

- `src/App.tsx`: primary flows, location selection, API integration and result display.
- `src/styles.css`: responsive design system and layouts.
- `src/main.tsx`: application entry point.
- `.env.example`: public frontend configuration template.
- `amplify.yml`: monorepo build configuration.
