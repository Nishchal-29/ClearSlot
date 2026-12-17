# Clear Air Window — Frontend

A responsive React + TypeScript application for a campus cricket captain to choose an area, select nearby grounds and compare practice windows using local air-quality information.

## Run locally

Requirements: Node.js 20+ and npm.

```bash
npm install
npm run dev
```

Open the Vite URL, normally `http://localhost:5173`. Browser geolocation works on HTTPS and `localhost`; the browser prompts only after the user clicks **Use my current location**.

Verify the production build:

```bash
npm run build
npm run preview
```

Commit the generated `package-lock.json` and use `npm ci` in continuous integration/Amplify after the lockfile has been created.

## Location experience

Users can:

- grant one-time device location permission;
- search manually for a campus, neighbourhood or city;
- change the search area whenever they need;
- adjust the nearby-ground search radius;
- choose explicitly from mapped sports-venue candidates on the map or in the list (nothing is preselected); 
- add a missing campus field by placing a pin and naming it.

A map listing is only a suggestion and nothing is preselected. The user must explicitly choose and confirm the correct playing field before using it. Chosen coordinates are included in the recommendation request.

## Map and places providers

For a low-volume hackathon preview, the app uses Leaflet, OpenStreetMap tiles, Nominatim one-off search and Overpass nearby-place discovery. Search is submit-based (not autocomplete), and nearby place responses are cached for 30 minutes in the current browser tab. The original fetch time is retained and the UI marks cached/older results.

**Important commercial limitation:** OpenStreetMap data is open, but the community-operated public tile, geocoding and Overpass servers are not an unlimited free commercial API. They have usage policies, shared capacity and no production availability guarantee. Before launch, route `/api/places/*` through your backend and use a supported commercial provider or self-host the required services. The backend should own caching, rate limits, provider credentials and monitoring. Map tile URL and attribution are configurable using public frontend settings.

`VITE_API_BASE_URL` changes the browser from direct community-service preview mode to backend-proxied place discovery. The backend must implement the three place endpoints in `docs/BACKEND-CONTRACT.md`.

## Data freshness — keep these timestamps distinct

The app deliberately displays:

- **Ground list fetched:** when the map/place directory was originally obtained. Cached results retain the original timestamp and are labelled as cached.
- **Air-quality data fetched:** when the environmental observation/forecast snapshot was originally fetched. It is `Not connected` until the backend provides a real snapshot.
- **Comparison prepared:** when the recommendation response was generated.
- **Station last reported:** the actual source timestamp for an individual monitoring station.

A new API response must not reset station age or replace the original snapshot fetch time. Do not use the fetch timestamp as the station measurement time.

## Preview versus live information

When `VITE_API_BASE_URL` is blank, the application uses a labelled preview. Map locations may be real OpenStreetMap place records or user pins, but there is no live air-quality service. Preview pollution values are illustrative, every option remains `insufficient_data`, and the UI does not claim a reliable recommendation.

Do not remove preview labels until the environmental source is connected and independently validated.

## Connect the backend

Create a `.env` file locally or add the same public configuration in AWS Amplify:

```bash
VITE_API_BASE_URL=https://your-api-domain.example.com
```

The frontend expects:

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/places/search?q=...` | Manual location search |
| `GET` | `/api/places/reverse?latitude=...&longitude=...` | Resolve a device/map coordinate to a place label |
| `GET` | `/api/places/nearby?latitude=...&longitude=...&radius_km=...` | Nearby sport-place discovery |
| `GET` | `/api/grounds?latitude=...&longitude=...&radius_km=...` | Ground registry and monitoring-station evidence |
| `POST` | `/api/recommendations` | Ground/time comparison |

The complete request/response requirements are in [`docs/BACKEND-CONTRACT.md`](docs/BACKEND-CONTRACT.md). Product behaviour and release requirements are in [`docs/PRODUCT-SPEC.md`](docs/PRODUCT-SPEC.md).

Never put pollution-provider, weather-provider or AWS secret credentials in a `VITE_*` variable. Vite embeds those values in public browser code. Restrict any public map key by domain and permitted APIs.

## AWS Amplify Hosting

The repository includes `amplify.yml` for a Vite static frontend.

1. Push the project to GitHub.
2. Open AWS Amplify and choose **Create new app → Deploy from GitHub**.
3. Select the repository, branch and repository root.
4. Build with the included `amplify.yml`; artifact directory is `dist/`.
5. Add `VITE_API_BASE_URL` when the backend is deployed.
6. Configure backend CORS for the Amplify domain and local development origin `http://localhost:5173`.

## Team responsibilities

- **Frontend:** one-time location permission, search, ground map, ground selection, planner, comparison, timestamps, stale-cache indicators, responsive UI.
- **Backend:** provider proxy, place/geocoding endpoints, ground registry, station discovery, environmental ingestion, forecast generation, evidence/freshness rules, official advisory integration and recommendation calculation.
- **Shared:** keep `src/types/api.ts` and `docs/BACKEND-CONTRACT.md` aligned before changing request/response payloads.

## Product guardrails

- A monitoring station measures air at its own coordinates, not directly at a sports ground.
- PM2.5 concentration in µg/m³ is not AQI.
- A data fetch timestamp is not a pollutant measurement timestamp.
- Cached results preserve their original fetch time.
- Prediction ranges require empirical coverage validation.
- Evidence quality is not a probability of health or safety.
- Never label a ground medically safe.
- If evidence is insufficient, do not rank options as recommendations.
- If no official advisory source has been checked, show it as unavailable.
