# North India V2 engineering summary

Model `north-india-pm25-v2` · artifact schema 2 · unit µg/m³

## Dataset and run

- The requested IST grid spans 2025-11-25 through 2026-11-24.
- 50 selected stations, 438,000 station-hours and
  411,692 valid PM2.5 hours (94.0%).
- Station distribution is Haryana 10, Rajasthan 10, Uttar Pradesh 9, Delhi 9, Punjab 7, Chandigarh 2, Uttarakhand 2, Himachal Pradesh 1. The spatial fold withheld 10 stations.
- The exact observed range is 2025-11-24T18:30:00+00:00 to 2026-11-24T17:30:00+00:00 UTC.
  OpenAQ supplied 13,944 additional PM2.5 station-hours across 41 reconciled CPCB stations.
- The chosen model uses 50 inputs, three quantile tree ensembles,
  and a separate +1 hour median specialist. Selected trial
  `no_coordinates`. ML median weights by lead are `{'1': 1.0, '2': 1.0, '3': 1.0, '4': 1.0, '5': 1.0, '6': 1.0}`.
- Main-fold fit and calibration took 54.2 seconds on
  4 threads. Total train-and-evaluate time was 169.4 seconds.
  Bundle size is 0.48 MiB.
- Validation compared persistence, seasonal_persistence, rolling_mean, ridge, residual, direct, no_coordinates, residual_compact, no_pm10, no_missingness, no_pollution_lags, no_augmentation, era5_retrospective, conditioned_lead_1, specialized_lead_1, validation_selected_hybrid. The full table includes sample counts and estimator settings.

## Temporal holdout

The raw test block runs from 2026-10-01T00:30:00+00:00 to 2026-11-24T18:30:00+00:00 UTC
(exclusive). The bootstrap interval is the 2.5th–97.5th percentile of the paired MAE gain over persistence,
with local days resampled as blocks.

| Lead | Scored hours | MAE | RMSE | Persistence MAE | Seasonal MAE | Ridge MAE | Coverage | Mean width | MAE gain interval |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| +1 | 58,379 | 11.15 | 26.87 | 12.43 | 29.20 | 17.98 | 81.8% | 36.4 | 1.06 to 1.55 |
| +2 | 58,319 | 16.50 | 34.81 | 19.50 | 29.20 | 20.33 | 80.4% | 49.0 | 2.44 to 3.71 |
| +3 | 58,266 | 19.60 | 39.87 | 24.79 | 29.21 | 22.25 | 80.1% | 57.4 | 4.30 to 6.27 |
| +4 | 58,225 | 21.66 | 43.12 | 28.94 | 29.24 | 23.87 | 79.7% | 63.0 | 6.09 to 8.63 |
| +5 | 58,184 | 23.26 | 45.89 | 32.26 | 29.29 | 25.27 | 78.7% | 66.8 | 7.45 to 10.61 |
| +6 | 58,114 | 24.69 | 48.15 | 34.80 | 29.33 | 26.46 | 77.6% | 68.6 | 8.59 to 12.08 |

At +6, calibration changed coverage from 77.6% to 77.6% and mean width from 70.0 to 68.6 µg/m³. Across the entire test issue grid, replay inputs met the age and completeness rules at 61,291 of 65,700 station-hour issues (93.3%), including hours with no future target for scoring.

## Unseen stations

| Lead | MAE seen | MAE unseen | Unseen coverage | Unseen samples |
| ---: | ---: | ---: | ---: | ---: |
| +1 | 15.06 | 15.32 | 79.6% | 11,905 |
| +2 | 22.52 | 23.40 | 79.5% | 11,896 |
| +3 | 27.17 | 28.05 | 79.2% | 11,888 |
| +4 | 30.41 | 31.69 | 78.2% | 11,883 |
| +5 | 33.05 | 34.41 | 77.4% | 11,878 |
| +6 | 35.19 | 36.48 | 76.0% | 11,865 |

The seen and unseen metrics use matching station and time targets. The two fitted models were selected in their own training folds.

## Six-hour forecasts under simulated reporting delays

| Age | Forecast availability | MAE | Coverage | Mean width | Labels |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0h | 100.0% | 22.96 | 78.2% | 63.9 | 8,696 |
| 1h | 100.0% | 24.07 | 77.1% | 63.6 | 8,696 |
| 2h | 100.0% | 25.01 | 75.7% | 63.7 | 8,696 |
| 3h | 100.0% | 25.00 | 81.4% | 75.0 | 8,696 |
| 4h | 100.0% | 25.54 | 80.2% | 76.3 | 8,696 |
| 5h | 100.0% | 26.20 | 79.3% | 75.6 | 8,696 |
| 6h | 100.0% | 27.04 | 79.7% | 78.6 | 8,696 |
| 9h | 0.0% | — | — | — | 8,696 |

## Same-city activity scheduling replay

| Duration | Strategy | Observed PM2.5 | Regret versus oracle | Reduction versus persistence | City issues |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1h | oracle | 50.61 | 0.00 | 16.50 | 42,975 |
| 1h | median | 58.52 | 7.91 | 8.59 | 42,975 |
| 1h | uncertainty_aware | 58.64 | 8.04 | 8.47 | 42,975 |
| 1h | persistence | 67.11 | 16.50 | 0.00 | 42,975 |
| 2h | oracle | 54.27 | 0.00 | 12.79 | 42,975 |
| 2h | median | 59.97 | 5.70 | 7.09 | 42,975 |
| 2h | uncertainty_aware | 60.16 | 5.89 | 6.90 | 42,975 |
| 2h | persistence | 67.06 | 12.79 | 0.00 | 42,975 |
| 3h | oracle | 57.81 | 0.00 | 9.28 | 42,975 |
| 3h | median | 61.74 | 3.93 | 5.35 | 42,975 |
| 3h | uncertainty_aware | 61.87 | 4.06 | 5.22 | 42,975 |
| 3h | persistence | 67.09 | 9.28 | 0.00 | 42,975 |

The training process reached a peak working set of approximately 3104 MiB.

## Interpretation

The replay uses observation times because historical arrival timestamps are unavailable. Uncertainty scores are empirical. The V1 bundle covers a different period and has multiple targets. A head-to-head comparison requires a common test protocol. Baselines use persistence, seasonal persistence, rolling means and Ridge. The weather ablation uses retrospective ERA5. Clinical and ground-level safety require separate validation.
