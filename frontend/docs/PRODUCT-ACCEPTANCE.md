# Product acceptance checklist

## User experience
- [ ] A first-time visitor understands the primary action without reading a long explanation.
- [ ] Main navigation contains only Home, Plan activity, My grounds and About.
- [ ] Recommendations are reached through the activity-planning flow.
- [ ] A user can use one-time device location or manually search for a place.
- [ ] Users explicitly select grounds; none are preselected on their behalf.
- [ ] Search/map results are labelled as candidate venues until the user confirms them.
- [ ] A pin can add a missing ground.
- [ ] The planner validates that the requested duration fits the available time range.
- [ ] The result page shows one leading option only when the API returns a comparable overall recommendation.
- [ ] Separate forecast sources are presented in separate groups, not forced into a single winner.
- [ ] Advanced station and scoring details are hidden until requested.
- [ ] About is concise, with technical information collapsed by default.

## Trust and transparency
- [ ] No option is described as medically safe.
- [ ] PM2.5 concentration is not labelled as AQI.
- [ ] The latest station observation time is distinguished from the forecast issue and comparison preparation times.
- [ ] Regional retrieval time is shown only when returned by the provider.
- [ ] The interface does not invent a local data-fetch timestamp when the API does not provide one.
- [ ] Missing or insufficient data does not produce a fake winner.
- [ ] The UI does not present sample values as live environmental information.

## Persistence
- [ ] My grounds clearly says browser-local saving until authenticated backend persistence exists.
- [ ] Cross-device persistence is not claimed until authenticated user-ground endpoints are implemented and tested.
