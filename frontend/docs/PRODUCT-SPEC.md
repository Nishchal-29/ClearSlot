# Phase 6 product behaviour

Clear Air Window helps people compare future outdoor activity windows using predicted PM2.5, uncertainty and monitoring evidence. The dashboard presents a concentration-time proxy and an unavailable official-advisory state.

- **Home and presets.** Choose a planning area or open a Delhi, Dhanbad, Bengaluru or mixed-source example. Live presets calculate their IST timestamps when selected. Recorded examples display the original verified timestamps.
- **Venue selection.** Request device permission on demand, submit a place search, inspect the Leaflet map, or add a named venue by pin or coordinates. Explicitly select one to five distinct venues.
- **Activity planner.** Choose duration, activity, future hourly IST availability, optional original plan and advanced forecasting mode. Balanced and automatic are the defaults.
- **Recommendations.** Inspect the recommendation, hourly series, score penalties, original-plan comparison, ranking groups, rejected windows, candidate metrics and Pareto alternatives. The UI clears completed results when plans change.
- **Monitoring.** Select a venue and hour, review distance, donor age, contribution, training applicability and rejection reasons, and optionally fetch verified coordinates from the station registry. Recorded maps use local markers without external tiles.
- **Insights.** View held-out model accuracy, spatial and decision baselines, validation limitations, robustness and genuine Bedrock evaluation separately from live forecasts.

The local API bridge signs allowlisted routes using the coding AWS profile. The hosted architecture uses an invite-only Cognito login, PKCE and temporary Identity Pool credentials limited to the same API surface. A failed live request displays the failure and a separate option to enter replay.
