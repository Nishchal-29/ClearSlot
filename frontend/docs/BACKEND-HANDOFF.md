# Backend handoff for the simplified frontend

The frontend is aligned to the current ClearSlot public API family, not the earlier prototype API contract.

## Existing endpoints used

| Method | Route | Used for |
|---|---|---|
| POST | `/places/search-text` | Search for a campus or area via the public API proxy |
| POST | `/places/search-nearby` | Discover candidate sports venues |
| POST | `/places/reverse-geocode` | Resolve a selected device/map coordinate |
| POST | `/api/v1/recommendations` | Compare activity windows and venues |

The public API base configured in `VITE_PUBLIC_API_URL` must include `/dev/public`. The frontend sends `X-ClearSlot-Session` on recommendation POSTs, as expected by the public route.

## Additional backend work for cloud-saved grounds

The frontend's **My grounds** is deliberately browser-local until authenticated persistence exists. To make it account-based, add:

1. Cognito or an equivalent authenticated identity for the user.
2. A `Grounds` registry for verified or user-created ground coordinates.
3. A `UserSavedGrounds` table keyed by user identity and ground ID.
4. `GET /api/v1/me/grounds`, `PUT /api/v1/me/grounds/{ground_id}` and `DELETE /api/v1/me/grounds/{ground_id}`.
5. Ownership checks so one user cannot read or change another user's saved grounds.
6. API contract/OpenAPI updates and integration tests.

The existing DynamoDB tables documented in the repository store stations, observations, forecasts and job runs; do not assume they already persist user grounds.

## More precise freshness metadata

The recommendation response currently exposes observation timestamps and forecast issue time. For local station inputs it does not expose a separate upstream fetch/ingestion timestamp. If the product needs to show both, add `data_retrieved_at` (or per-station `ingested_at`) as a distinct field. Do not substitute `generated_at` or `requested_at` for that value.
