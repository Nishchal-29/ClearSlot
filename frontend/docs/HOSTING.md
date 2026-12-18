# ClearSlot hosting and rollback

The [public ClearSlot dashboard](https://demo.d3r9ubnps8mtf4.amplifyapp.com/) is a static Amplify deployment that sends live requests to the `/dev/public` routes of the existing API. Visitors need no sign-in or AWS credentials. Searching for places, comparing plans and generating explanations can incur usage charges.

The selected Region is Sydney (`ap-southeast-2`). The existing `clear-air-window-dev` HTTP API keeps its `AWS_IAM` authorizer. The localhost workflow continues to use the server-side signing bridge for live forecasts and venue search.

## Deployment and earlier sign-in setup

- One Amplify Hosting application and one static branch. `frontend/amplify.yml` declares the repository subdirectory and reproducible build. For a live release, run `npm ci` then `npm run build` with `VITE_PUBLIC_API_URL` set to the Sydney API base URL plus `/public`. Upload a ZIP of the `dist` contents.
- The invite-only Cognito stack from the earlier release is retained. The public build does not load its settings or call Cognito. [Existing Cognito template](../server/hosted-auth.yaml)
- The existing API stack allows CORS from the Amplify branch origin. `GET /public/{proxy+}` and `POST /public/{proxy+}` have stage throttles of two and one requests per second respectively. The Lambda admits only dashboard operations from those routes. The original API routes still require `AWS_IAM`.
- The API Lambda mediates three read-only Amazon Location operations. Explanations remain bound to the browser tab that created the recommendation. The tab holds its random session token in memory and the backend stores a hash with the recommendation snapshot.

The role trust policy requires the specific Identity Pool and authenticated identity. The role invokes the approved methods and paths on the existing `dev` API and allows `SearchText`, `SearchNearby`, and `ReverseGeocode` on the Sydney Places provider. A deeper station path is explicitly denied. Browser credentials are short-lived and held in memory. OAuth uses authorization code, PKCE, state and nonce. The static build contains public configuration values. Basemap tiles come from OpenStreetMap and the place directory comes from Amazon Location. The manual-coordinate form remains available.

## Costs and rollback

At illustrative Amplify rates of US$0.15 per GB served, US$0.023 per GB-month stored and US$0.01 per build minute, 1 GB served, 0.1 GB stored and 10 build minutes cost about **US$0.25/month** before allowances. A manual artifact upload does not consume hosted build minutes. Cognito Essentials includes a monthly direct sign-in allowance that can cover a small invited demo. Amazon Location uses the Places Core bucket for the three approved requests. Check usage in AWS Settings under Billing. [Amplify pricing](https://aws.amazon.com/amplify/pricing/) · [Cognito pricing](https://aws.amazon.com/cognito/pricing/) · [Places pricing](https://aws.amazon.com/location/pricing/)

To disable public live use, redeploy the recorded Amplify artifact and restore the pre-public-live CloudFormation template and `ApiImageUri` saved in `data/runtime/clearslot-before-public-live.yaml` and `data/runtime/clearslot-public-live-release.json`. Restoring only the frontend does not revoke the public API routes. The rollback does not require tearing down the forecast or ingestion workers.

Before deployment, confirm the selected Region in AWS Settings under View all projects → Overview → Additional Info → Region if needed. The coding profile is configured for `ap-southeast-2`. [HTTP API CORS](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-cors.html)
