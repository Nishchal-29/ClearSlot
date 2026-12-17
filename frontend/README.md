# ClearSlot frontend

Open [ClearSlot](https://demo.d3r9ubnps8mtf4.amplifyapp.com/) to find venues, pin a ground, compare activity windows and request an explanation. The hosted app uses live forecasts and requires no sign-in.

Use Node 22 and the project Python 3.14 environment. Run `npm ci` inside this folder. If a running Vite process has locked the old Windows dependencies, close that process first or run the build in an isolated copy.

## Signed AWS development

From the project root, start the server-side signing bridge in a terminal with the existing browser-authenticated AWS profile.

```powershell
.\.venv\Scripts\python.exe -m frontend.server.signing_proxy
```

In a second terminal, start Vite. The API bridge runs at `127.0.0.1:8787` and Vite serves the same-origin `/bridge` path at `127.0.0.1:5173`.

```powershell
cd frontend
npm ci
npm run dev
```

Open [the local dashboard](http://127.0.0.1:5173). If the AWS session expired, run `aws login --profile clear-air-window --region ap-southeast-2` and restart the bridge. A changed signing session requires a new recommendation before requesting its explanation.

## Local inference

For local inference, set `VITE_DATA_MODE=local` in `frontend/.env.local`, start the Python API from the project root and restart Vite. Bootstrap Delhi histories and wait for a new IST issue before testing live local ML on a fresh SQLite database.

```powershell
.\.venv\Scripts\python.exe -m backend bootstrap --location-id 235 17 6929 8118
.\.venv\Scripts\python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

Set `VITE_DATA_MODE=recorded` in `frontend/.env.local` to preview the archived replay build on localhost.

## Build and tests

```powershell
npm run generate:types
npm run build
npm test
$env:CAW_BROWSER_CHANNEL = 'chrome'
npm run test:e2e
```

Set `CAW_LIVE_TEST=1` with the signing bridge running to include the genuine signed browser flow. Use installed Chrome or run `npx playwright install chromium` and unset `CAW_BROWSER_CHANNEL`.

Regenerate the OpenAPI and sanitized assets from the project root with `python -m frontend.server.export_assets`. Follow with `npm run generate:types` in this folder. Serving the dashboard does not require running these generation scripts.

## Demonstration

1. Open **Delhi cricket**. Review the recommended venue, estimated PM2.5 and bounds. Pick an alternative in the comparison table and inspect the score breakdown.
2. Open **Monitoring** to review donor contributions, observation times and effective station count.
3. Use **Generate AI insights** on the recommendation page. The numerical decision is already visible.
4. Open **Dhanbad** or **Bengaluru** and inspect the Open-Meteo grid and PM2.5 score. Open **Delhi + Dhanbad** to show separate ranking groups.
5. Use **Model insights** for the retrospective decision trade-offs.

[Backend contract](docs/BACKEND-CONTRACT.md) · [Product specification](docs/PRODUCT-SPEC.md) · [Hosting plan](docs/HOSTING.md)
