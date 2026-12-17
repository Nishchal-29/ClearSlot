# North India PM2.5 V2 model card

## Intended use

Estimate the distribution of hourly PM2.5 from recent station observations at leads from one to six hours. The model supports historical comparison and can serve as one input to outdoor activity scheduling. Ground-level estimation, live reporting quality and health outcomes require their own validation.

## Data and model

The requested grid covers November 25, 2025 to November 24, 2026 IST. Fifty selected stations receive an hourly grid. PM2.5 and optional PM10 are sourced primarily from the India Air Quality Database, XKDR Forum, which aggregates CPCB CAAQM and U.S. Department of State AirNow monitors. A late-period CPCB backfill uses the public OpenAQ archive only for name-and-coordinate matches whose exact-hour overlap agrees with XKDR. Missing hours are retained, and the processed dataset includes per-pollutant source flags. [XKDR data and attribution](https://airquality.xkdr.org/) · [OpenAQ archive documentation](https://docs.openaq.org/aws/about)

Open-Meteo ERA5 supplies meteorological covariates for a retrospective experiment. Open-Meteo also documents stitched historical output, fixed-lead archives and individual forecast runs. The serving model uses pollution histories and calendar features. An operational weather experiment would need issued forecast runs or recorded weather arrival times. [ERA5 historical API](https://open-meteo.com/en/docs/historical-weather-api) · [Historical forecast products](https://open-meteo.com/en/docs/historical-forecast-api)

The production candidate uses three horizon-conditioned histogram gradient boosting quantile estimators. Separate validation chooses the feature configuration and any one-hour specialist or persistence blend. Independent calibration adjusts the fitted tails by forecast lead and observation-age group, with a pooled fallback. Arrival times are unknown in the historical sources. The production adapter can enforce actual availability times when supplied.

## Evaluation and limitations

See the [engineering summary](engineering_summary.md), [holdout figure](figures/forecast_holdout.png) and `artifacts/north-india-2025-2026/evaluation.json` for measured results and sample counts. The unseen-station experiment withholds whole city groups when possible from fitting, model selection and calibration. Its model is trained separately from the production bundle. Rare subgroups and climates outside the sampled regions are weakly supported.

Late source gaps can bias scores toward hours where ground truth exists. The replay availability metric separately counts the full test issue grid. The model abstains when PM2.5 is older than six hours, recent readings are insufficient, or a station lies beyond the configured geographical threshold. A nominal 80% interval describes one future hour. Empirical coverage can vary with seasonal shift, reporting delay and pollution severity. The scheduling experiment compares station windows within a city on historical data. Its pollution averages are exposure proxies.
