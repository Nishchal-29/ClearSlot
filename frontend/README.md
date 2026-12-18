
# Clear Air Window — ClearSlot Frontend

Clear Air Window helps people compare outdoor activity locations and time windows using available air-quality forecasts and monitoring information.

The application is built with React, TypeScript and Vite. It connects to the existing ClearSlot AWS backend and keeps the everyday user experience focused on planning, comparing and deciding.

## Product experience

The application has four main destinations:

- **Home:** A simple introduction and primary activity-planning action.
- **Plan activity:** Choose grounds, activity duration and availability.
- **My Grounds:** Save frequently used grounds for future planning.
- **About:** Understand the service, its data sources and limitations.

Recommendations appear after the user completes the planning flow.

The results page prioritizes the leading option and a small number of alternatives. Technical evidence is available through expandable details.

Local station-based and regional forecasts remain separate when their results are not directly comparable.

The application distinguishes between:
- Station observation time.
- Forecast issue time.
- Regional forecast retrieval time.
- Comparison preparation time.

It never presents a lower estimated PM2.5 concentration as a guarantee of medical safety.

## Ground persistence

My Grounds currently saves favourites in the browser's localStorage.

This is not yet account-based or DynamoDB persistence.

Cross-device saving requires authenticated user identity and backend endpoints:

- `GET /api/v1/me/grounds`
- `PUT /api/v1/me/grounds/{ground_id}`
- `DELETE /api/v1/me/grounds/{ground_id}`

Do not describe grounds as cloud-saved until these endpoints and their DynamoDB implementation have been deployed and tested.

## Hosted application

Open the [ClearSlot live application](https://demo.d3r9ubnps8mtf4.amplifyapp.com/).

The hosted application uses the existing AWS API Gateway public routes. Visitors do not need AWS credentials or an AWS account.

Place searches are handled by the existing Amazon Location integration. OpenStreetMap provides the map tiles.

Live API requests and place searches can incur AWS usage charges.

## Technology stack

- React and TypeScript
- Vite
- Leaflet and OpenStreetMap
- AWS Amplify Hosting
- Amazon API Gateway
- AWS Lambda
- Amazon DynamoDB
- Amazon EventBridge

## Requirements

- Node.js 22
- npm
- Python 3.14 project environment for signed AWS development and local inference

## Installation

From the repository:

```bash
cd frontend
npm ci
```

Start the development server:

```bash
npm run dev
```

Open the Vite URL, normally:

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

Run unit tests:

```bash
npm test
```

Run browser tests:

```bash
npm run test:e2e
```

For Chrome-based browser testing on Windows:

```powershell
$env:CAW_BROWSER_CHANNEL = 'chrome'
npm run test:e2e
```

For genuine signed AWS browser tests, start the signing bridge and set:

```powershell
$env:CAW_LIVE_TEST = '1'
```

Playwright Chromium can also be installed using:

```bash
npx playwright install chromium
```

## Backend and API integration

The frontend uses the existing API contract.

Important endpoints include:

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/v1/recommendations` | Compare activity windows |
| POST | `/api/v1/recommendations/explain` | Generate an explanation |
| POST | `/api/v1/locations/forecast` | Forecast at a location |
| POST | `/api/v1/locations/forecast/batch` | Forecast multiple locations |
| GET | `/api/v1/stations/{station_id}` | Retrieve station information |
| GET | `/api/v1/analytics/summary` | Retrieve summary statistics |

Refer to:

- `docs/BACKEND-CONTRACT.md`
- `docs/PRODUCT-SPEC.md`
- `docs/HOSTING.md`
- `docs/phase6-openapi.json`

## AWS Amplify deployment

The application is hosted as part of the ClearSlot monorepo.

Important configuration:

| Setting | Value |
|---|---|
| Repository | Nishchal-29/ClearSlot |
| Branch | main |
| App root | frontend |
| Runtime | Node.js 22 |
| Build command | npm run build |
| Install command | npm ci |
| Output directory | dist |

Keep the existing monorepo configuration in `amplify.yml`.

Configure `VITE_PUBLIC_API_URL` in Amplify's environment settings and ensure API Gateway CORS allows the deployed frontend origin.

## Data transparency and limitations

The interface distinguishes direct station observations from forecasts and spatial estimates.

A regional forecast must not be presented as a direct measurement at an individual sports ground.

Prediction ranges are estimates, not guarantees. If available evidence is insufficient, the application must communicate that limitation rather than produce an unsupported recommendation.

The public OpenStreetMap tile and community place-search services have usage policies and are intended for low-volume demonstration use. Production usage requires an appropriate service provider or supported infrastructure.
