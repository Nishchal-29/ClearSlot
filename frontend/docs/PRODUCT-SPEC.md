# Clear Air Window — Product specification

## Product promise

Help a campus cricket captain compare practice grounds and time windows using available local air-quality information, while clearly showing how fresh and geographically relevant that information is.

This product is not an air-quality dashboard and does not declare a location medically safe. It is a decision-support experience that must be allowed to say “not enough information”.

## Primary user

A school, college or sports-academy captain/coach organising a continuous outdoor cricket practice session.

## Core user journey

1. The user chooses an area using one-time device location, manual search or a map pin.
2. The user chooses one or more mapped sports grounds, or adds an unlisted field.
3. The user selects date, duration and available time range.
4. The service compares only supported time windows and displays pollution estimates beside uncertainty and station evidence.
5. The user reviews the comparison, timestamp provenance and official advisory before deciding.

## Four product surfaces

- **Home:** one sentence explaining the service, current planning area, both fetch timestamps, clear “Plan practice” action and a short trust explanation.
- **Location:** explicit device-location permission action, manual search, radius control, map, selectable ground list, custom map pin and source attribution.
- **Planner:** date, session duration, available hours and selected grounds. Validate date/time/duration and require at least one ground.
- **Comparison:** eligible options ranked only when evidence rules are met; unranked diagnostics when evidence is insufficient; no-favourable-window state; estimated PM2.5 range; hourly trend; per-station distance, report time and contribution; official advisory.
- **Grounds & stations:** ground location provenance, nearby stations, actual reading, last-reported timestamp, freshness and source fetch timestamps.

## Location and data trust rules

- Never request location permission on initial page load; ask only after the user presses the location button.
- Offer manual search if the user denies permission.
- Clearly show the selected search centre and radius.
- Ground discovery is a suggestion, not ground truth. The user must confirm the correct field; custom pins are supported.
- Separate `places_fetched_at`, environmental `fetched_at`, comparison `generated_at` and each station's `last_reported_at`.
- Cached data retains its original fetch timestamp and receives a visible cache/stale note.
- Without a connected environmental service, mark readings as preview/unavailable and never rank a ground as favourable.
- If evidence thresholds are not met, do not force a winner.

## Initial product scope

- One activity: cricket practice.
- One user-selected area at a time.
- Multiple candidate grounds.
- PM2.5 as the primary pollutant.
- One to six-hour comparison horizon when validated data supports it; otherwise the service returns an unavailable/insufficient state.
- Browser geolocation, place search, radius-based nearby-ground discovery and custom map pins.

## Commercial release requirements

- Use a contracted or self-hosted map/geocoding/places provider; public OpenStreetMap community endpoints are preview infrastructure only.
- Maintain provider abstraction and server-side proxying, quotas, cache policies and observability.
- Verify campus grounds with the campus or user; do not assume every sports facility returned by a map is a cricket ground.
- Validate spatial estimation using held-out stations and temporal forecasting using chronological holdouts.
- Publish clear privacy and retention practices for precise location.
- Make loading, no-results, permission-denied, provider-failure, stale-cache and insufficient-environmental-data states first-class experiences.
- Meet accessibility, performance, mobile and error-monitoring requirements before launch.
