# Phase 6 implementation and verification

The existing React dashboard now runs locally against the signed Phase 5.1 API, a local Python backend, or a recorded AWS demonstration. The venue picker retains geolocation, map discovery and custom pins. The planner supports up to five venues and converts hourly IST windows to the API contract, including windows that cross midnight.

The results page shows the recommended venue and time, hourly PM2.5, available uncertainty bounds, score components, alternatives and source-specific comparison groups. Monitoring exposes station contributions and observation times. Model insights uses precomputed evaluations. Users can request a grounded explanation after the numerical result renders. Recorded replay preserves historical timestamps and uses sanitized captures.

## Verification

| Check | Result |
| --- | --- |
| TypeScript and Vite production build | Passed using the npm lockfile. The build ran in an isolated workspace directory because a running Windows process held the original esbuild executable open. |
| JavaScript planning and Python signing bridge | Six tests passed. |
| Playwright in Chrome | Eight tests passed, covering offline replay, mobile layout and custom coordinates, missing forecasts, no feasible windows, expired explanations, stale requests and live AWS results. |
| Signed browser journey | Returned Delhi local ML, Dhanbad regional fallback and separate mixed-source comparison groups. At least one explanation came from Amazon Bedrock Nova Lite. |
| Local Python inference | FastAPI readiness and a real Dhanbad recommendation both returned HTTP 200 using isolated SQLite. Dhanbad used the Open-Meteo regional fallback. A separate localhost browser run could not connect to the local backend in this environment. |
| Deployed Phase 4.1 and 5.1 checks | All four pre-demo scenarios returned their expected sources. All seven recommendation smoke scenarios passed. Six returned validated Bedrock explanations and one used the deterministic template. |
| Backend regression and frozen model | All 69 tests passed. All 18 frozen-model quantiles reproduced with zero maximum absolute error. |
| Build artifact | Scanned the production bundle for AWS access-key ID patterns and verified that the five replay scenarios omit request, snapshot and project identifiers. |

The signed checks ran against the existing Phase 5.1 deployment. Availability can vary with observation freshness and provider responses. [Pre-demo evidence](phase6_predemo_latest.json) · [Deployment smoke evidence](phase6_backend_smoke_latest.json)

## Hackathon walkthrough

1. Open **Delhi cricket** and compare the winner, hourly uncertainty bands and score components.
2. Open **Monitoring** and inspect the contributing stations, observation ages and effective station count.
3. Return to the recommendation and choose **Generate AI insights**. Show the explanation source below the numerical result.
4. Open **Dhanbad** or **Bengaluru** for the regional grid, then **Delhi + Dhanbad** to show the separate comparison groups.
5. Open **Model insights** for historical model and ranking evaluation. Choose **Recorded verified demo** if the live feeds are unavailable.

## Hosting status

Phase 6 is staying local at the user's request. The Amplify build and scoped Cognito template are prepared. No Phase 6 resources were provisioned, the API CORS settings stayed as configured, and hosted sign-in remains unverified. [Local startup](../frontend/README.md) · [API contract](../frontend/docs/BACKEND-CONTRACT.md) · [Hosting and rollback plan](../frontend/docs/HOSTING.md)
