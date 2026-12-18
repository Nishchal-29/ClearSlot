# ClearSlot deployment

The public [ClearSlot dashboard](https://demo.d3r9ubnps8mtf4.amplifyapp.com/) uses live services without sign-in. The public API exposes only allowlisted dashboard operations, and AWS IAM continues to protect the original API routes. API Gateway applies two requests per second to public reads and one request per second to public submissions. Amazon Location requests use the existing Lambda’s role. Each browser tab receives its own explanation snapshot scope.

The API verification confirmed public readiness, approved-origin preflight, a real regional forecast and HTTP 404 when another browser session tried to read its explanation. The existing private readiness endpoint returned HTTP 403 without AWS authentication. All 74 backend tests passed and the deployed image retained the verified frozen model hash.

Amplify job 6 passed an end-to-end test from a fresh Chrome session. The test used live place search, nearby venues, map zoom, editable pins, a custom plan, Delhi local ML, Dhanbad regional fallback, mixed-source rankings, monitoring and a genuine Bedrock Nova Lite explanation. No sign-in or Cognito requests were involved. [Public live verification](clearslot_public_live_verification.json)

Amplify job 5 previously published the static replay build for public viewing. [Earlier recorded demo verification](clearslot_public_demo_verification.json)

The earlier authenticated build and live engine verification are documented below. The engine remains available through the signed localhost workflow.

## Product changes

- Search for a city, browse the map, or use device location. Use **Discover nearby venues** around the selected area or **Discover around map centre** after moving the map. Amazon Location searches for sports fields and sports complexes. OpenStreetMap supplies the basemap.
- Scroll over the map to zoom in or out. A custom pin starts with an editable mapped or reverse-geocoded name and has a coordinate label when no named place is available.
- The planner uses automatic forecasting. Local ML uses balanced ranking. Open-Meteo regional forecasts use the window’s predicted mean PM2.5 as the score, and the regional view omits local uncertainty and station evidence fields. The public interface has no data-source, ranking, original-plan or advanced-settings controls.

## Release scope

Amplify job 4 published the static build. The invite-only role can invoke the existing forecast API and three read-only Sydney Amazon Location operations. API Gateway scopes CORS to the hosted origin and requires SigV4 on all data routes. The approved API Lambda image was built from the verified Phase 5.1 ECR image. The ingestion and forecast Lambdas remain active, and both EventBridge schedules are enabled.

The production build, three planner tests, three signing bridge tests, eight local Chrome regression tests and all 71 backend tests passed. All 18 frozen model quantiles reproduced exactly. CloudWatch recorded five successful station ingestions and three successful station forecasts in the sampled scheduled runs. [Worker verification](clearslot_worker_verification.json)

The hosted browser signed in through Cognito and completed live New Delhi search, nearby venue discovery, wheel zoom in both directions, pin naming and venue selection. All three Amazon Location operations returned HTTP 200. The signed backend returned Delhi local ML, Dhanbad regional fallback, separate mixed-source rankings and a genuine Nova Lite explanation. The signed requests returned HTTP 200, and unsigned API access returned HTTP 403. [Hosted browser verification](clearslot_hosted_verification.json)

[Hosting and rollback guide](../frontend/docs/HOSTING.md) · [Local development and demo walkthrough](../frontend/README.md)
