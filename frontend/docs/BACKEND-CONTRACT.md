# Backend contract — Clear Air Window

This document is the shared contract between the frontend and backend owners. The browser owns the user permission flow and map interaction. The backend owns provider access, monitoring-station discovery, environmental ingestion, forecasts, evidence scoring and recommendation decisions.

## 1. Location and place discovery

When `VITE_API_BASE_URL` is configured, the frontend routes place/geocoding requests through the backend. The backend should call a configured map/places provider, cache results and enforce provider limits. This prevents every browser session from independently consuming community geocoding and place-search services.

### `GET /api/places/search?q={text}`

Search for a campus, neighbourhood, city or address. This is submit-to-search, not autocomplete.

Response:

```json
{
  "results": [
    {
      "latitude": 23.8143,
      "longitude": 86.4412,
      "label": "Example University, Dhanbad, Jharkhand, India",
      "source": "search"
    }
  ]
}
```

Return at most five relevant results. Include country in display labels where possible. Do not return personal data or infer the user's location from their IP address.

### `GET /api/places/reverse?latitude={lat}&longitude={lon}`

Reverse-geocode coordinates explicitly supplied by the user or browser.

Response:

```json
{ "label": "Example University, Dhanbad, Jharkhand, India" }
```

### `GET /api/places/nearby?latitude={lat}&longitude={lon}&radius_km={radius}`

Find public sports facilities near the chosen search centre. The result is a candidate list, not proof that a place is the correct campus playing field. Users can add an unlisted ground with a map pin.

Response:

```json
{
  "fetched_at": "2026-12-16T18:40:00+05:30",
  "cache_hit": false,
  "cache_stale": false,
  "grounds": [
    {
      "ground_id": "osm:way:123456",
      "ground_name": "Sports Ground",
      "area": "Example locality",
      "latitude": 23.815,
      "longitude": 86.442,
      "distance_km": 0.8,
      "source": "openstreetmap"
    }
  ]
}
```

`fetched_at` is required and is the original time this place result was fetched from the provider. When returning a cached result, preserve its original `fetched_at` and set `cache_hit: true`; do not replace it with the current response time. Set `cache_stale: true` when returning a cached result because the upstream refresh failed or the cache has exceeded its normal freshness window.

## 2. `GET /api/grounds`

Query parameters:

| Parameter | Type | Required | Meaning |
|---|---|---:|---|
| `latitude` | number | yes | User-selected search centre |
| `longitude` | number | yes | User-selected search centre |
| `radius_km` | number | no | Search radius; default 5 |

Return the grounds known to the service and their nearby monitoring-station context. Include the selected candidate grounds even if the environmental service does not recognise them. An unknown candidate must remain present with `evidence_status: "insufficient_data"`.

Response fields:

- `fetched_at`: environmental snapshot fetch time, nullable when there is no live environmental snapshot;
- `fetch_time_source`: `server` or `client` when `fetched_at` exists;
- `places_fetched_at`: source place-list fetch time;
- `places_fetch_source`: `backend` or `openstreetmap`;
- `places_cache_hit`, `places_cache_stale`: cache indicators;
- `source`: `live` only when actual environmental data is connected; otherwise `sample`;
- `grounds`: campus/public/custom-pin grounds and associated station observations.

Example:

```json
{
  "campus_id": "area_001",
  "campus_name": "Example University",
  "city": "Dhanbad, Jharkhand, India",
  "source": "live",
  "fetched_at": "2026-12-16T18:40:00+05:30",
  "fetch_time_source": "server",
  "places_fetched_at": "2026-12-16T18:37:00+05:30",
  "places_fetch_source": "backend",
  "places_cache_hit": true,
  "places_cache_stale": false,
  "updated_at": "2026-12-16T18:39:42+05:30",
  "search_origin": {
    "latitude": 23.8143,
    "longitude": 86.4412,
    "label": "Example University, Dhanbad, India",
    "source": "search"
  },
  "search_radius_km": 5,
  "places_source": "backend",
  "grounds": [
    {
      "ground_id": "ground_001",
      "ground_name": "Main Sports Ground",
      "area": "Campus",
      "latitude": 23.815,
      "longitude": 86.442,
      "location_verified": true,
      "location_source": "campus_directory",
      "evidence_status": "good_coverage",
      "stations": [
        {
          "station_id": "station_001",
          "station_name": "Monitoring Station A",
          "distance_km": 0.8,
          "last_reported_at": "2026-12-16T18:28:00+05:30",
          "age_minutes": 12,
          "pollutant": "PM2.5",
          "latest_value": 75,
          "freshness_status": "recent",
          "contribution": "used"
        }
      ]
    }
  ]
}
```

## 3. `POST /api/recommendations`

Request:

```json
{
  "activity": "Cricket practice",
  "campus_id": "area_001",
  "date": "2026-12-18",
  "duration_minutes": 120,
  "earliest_start": "08:00",
  "latest_end": "17:00",
  "ground_ids": ["ground_001"],
  "candidate_grounds": [
    {
      "ground_id": "ground_001",
      "ground_name": "Main Sports Ground",
      "latitude": 23.815,
      "longitude": 86.442,
      "source": "campus_directory"
    }
  ],
  "search_origin": {
    "latitude": 23.8143,
    "longitude": 86.4412,
    "label": "Example University, Dhanbad, India",
    "source": "search"
  },
  "search_radius_km": 5,
  "timezone": "Asia/Kolkata"
}
```

`candidate_grounds` is the authoritative candidate list for this comparison. Do not assume all grounds belong to a registered campus. Accept `openstreetmap` and `custom_pin` sources in addition to `campus_directory`.

Response:

```json
{
  "generated_at": "2026-12-16T18:40:02+05:30",
  "fetched_at": "2026-12-16T18:40:00+05:30",
  "fetch_time_source": "server",
  "cache_hit": false,
  "source": "live",
  "status": "success",
  "recommendations": [],
  "official_advisory": {
    "status": "unavailable",
    "source_name": null,
    "updated_at": null,
    "message": "No official local advisory source was checked."
  },
  "data_coverage": {
    "stations_used": 2,
    "stations_available": 4,
    "oldest_observation_minutes": 22
  }
}
```

Each recommendation must include:

- `ground_id`, `ground_name`, `area`, `start_time`, `end_time`;
- `average_pm25.q10`, `q50`, `q90` and `peak_pm25_q90` in µg/m³;
- `evidence_status`;
- `contributing_stations` with station ID, distance, true last-reported timestamp, age, pollutant, value, freshness and whether the station contributed to the estimate;
- a ground- and time-window-specific `hourly_forecast`;
- concise `rationale` and `limitations`.

## 4. Timestamp semantics — non-negotiable

These timestamps are not interchangeable:

- `places_fetched_at`: when the public sports-place list was originally fetched. Preserve it when serving a cache.
- `fetched_at`: when the environmental observations/forecast snapshot was originally fetched. It is `null` if no environmental snapshot exists.
- `generated_at`: when the recommendation calculation finished.
- `stations[].last_reported_at`: the source timestamp of the actual station observation.
- `updated_at`: when the ground directory/provider catalogue was last updated, if known.

Do not use the API response time as the source fetch time. Do not reset station age to zero because the backend fetched a cached response. If an environmental snapshot comes from cache, preserve its original `fetched_at` and return `cache_hit: true`.

## 5. Status semantics

Top-level `status`:

| Value | Required behaviour |
|---|---|
| `success` | At least one option meets documented minimum evidence rules. Rank only eligible options. |
| `insufficient_data` | No option has enough evidence. Do not imply a best option. Diagnostic comparisons may be returned, but remain unranked. |
| `no_favourable_options` | An authoritative advisory or documented product rule rules out all options. Do not return a ranked recommendation. |

`evidence_status`:

- `good_coverage`: documented distance, freshness, source-quality and station coverage criteria are met;
- `limited_coverage`: useful information exists but one or more criteria are not met;
- `insufficient_data`: the available evidence cannot support a local comparison.

Thresholds must be defined, versioned and tested. Evidence quality is not a probability of health or safety.

## 6. Provider architecture

- The frontend uses browser geolocation only after an explicit user action.
- With `VITE_API_BASE_URL` set, geocoding and nearby-place discovery go through the backend endpoints in section 1.
- Without a backend URL, the frontend uses public OpenStreetMap community endpoints for low-volume preview only.
- For a commercial service, select a supported map/geocoding/places provider or self-host the required services. Keep credentials on the backend wherever possible, apply rate limits, cache responsibly and follow provider attribution/licence/retention rules.
- Map tiles are configurable through `VITE_MAP_TILE_URL` and `VITE_MAP_ATTRIBUTION`. Do not scrape or prefetch public tiles.

## 7. Errors, CORS and privacy

- `400`: invalid date/time range, unsupported duration or malformed coordinates.
- `422`: schema validation failure.
- `429`: rate limit reached.
- `5xx`: provider or service failure.

A valid request with inadequate environmental evidence should return HTTP 200 with `status: "insufficient_data"`, not a server error.

Allow the deployed Amplify origin and local development origin `http://localhost:5173`. Allow `GET`, `POST`, `OPTIONS` and `Content-Type`. Avoid wildcard production origins without a deliberate reason.

The browser accesses device location only after the user clicks **Use my current location**. Geolocation requires HTTPS (or localhost) and must have a manual-search alternative. The chosen location remains in the current tab session. Do not infer location from IP or retain precise location beyond the documented purpose and retention policy. Never expose pollution-provider, weather-provider or AWS secrets in frontend code; `VITE_*` values are public browser configuration.
