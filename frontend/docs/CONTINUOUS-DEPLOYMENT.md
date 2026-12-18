# ClearSlot continuous deployment

## Current hosting

The manually deployed [ClearSlot site](https://demo.d3r9ubnps8mtf4.amplifyapp.com/) is on branch `demo` of Amplify Hosting app `d3r9ubnps8mtf4` in Sydney. The inspected app had no repository, build specification, environment variables or rewrite rules. Amplify basic authentication was disabled at both the app and branch levels. API Gateway allows that hostname for browser requests. AWS documents that manually deployed Amplify Hosting apps cannot add Git-based branches through the console. [Amplify feature matrix](https://docs.amplify.aws/javascript/start/migrate-to-gen2/feature-matrix/)

## Git-connected setup

The proposed setup uses a second static Amplify Hosting app in `ap-southeast-2`, with GitHub `Nishchal-29/ClearSlot` and its default `main` branch. Configure the regional AWS Amplify GitHub App with **Only select repositories** and choose **ClearSlot**. Keep automatic branch creation and pull request preview builds disabled. Enable automatic builds on `main`.

Use the repository-root [amplify.yml](../../amplify.yml). It sets `frontend` as the application root, uses Node.js 22 and `npm ci`, runs `npm run build`, and publishes `dist`. Set these public build variables in Amplify before the first deployment. [Amplify monorepo configuration](https://docs.aws.amazon.com/amplify/hosting/userguide/monorepo-configuration.html)

| Variable | Value |
| --- | --- |
| `AMPLIFY_MONOREPO_APP_ROOT` | `frontend` |
| `VITE_PUBLIC_API_URL` | `https://vzib4lclp1.execute-api.ap-southeast-2.amazonaws.com/dev/public` |

The new app receives a `main.<app-id>.amplifyapp.com` hostname. After approval, add that exact origin to API Gateway CORS and retain the existing `demo` origin. The frontend uses the existing public dashboard routes. The private routes continue to require AWS IAM. The configuration uses no build-time AWS credentials or private provider keys.

Standard builds cost US$0.01 per minute at published on-demand rates. A five-minute build is about US$0.05 before eligible credits or allowances. Hosting storage and bandwidth are usage-based. [Amplify Hosting pricing](https://aws.amazon.com/amplify/amplifyhosting/)

## Deploy and verify after connection

Push a change to `main` through the repository’s usual workflow. A merged pull request also updates `main`. Amplify should start a build and publish the commit after the build succeeds.

```powershell
git push origin main

aws amplify get-branch --app-id <git-connected-app-id> --branch-name main --profile clear-air-window --region ap-southeast-2 --query "branch.{Branch:branchName,Automatic:enableAutoBuild,Job:activeJobId}"
aws amplify list-jobs --app-id <git-connected-app-id> --branch-name main --profile clear-air-window --region ap-southeast-2 --query "jobSummaries[].{Job:jobId,Commit:commitId,Status:status}"
```

Open the Git-connected URL and verify the Delhi recommendation, Dhanbad regional fallback, and **Generate AI insights**. To run the browser smoke test with Chrome installed, set `$env:CAW_HOSTED_URL` to the Git-connected URL and run `node tests/hosted-live.mjs` from `frontend` after `npm ci`.

For the first verification of automatic deployment, compare the Amplify job’s commit SHA with the pushed SHA. A manually started job verifies the build path. A job created by a later push verifies the GitHub trigger.
