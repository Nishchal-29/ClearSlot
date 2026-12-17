"""Interactive analyses and frontend-ready forecasts, charts and metrics."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from scipy.linalg import toeplitz

from ML.data import IST, WEATHER, write_bytes
from .config import read_table, save_json, save_table
from .dataset import outage_lengths
from .inference import predict
from .models import load_bundle

PM = "PM2.5 (µg/m³)"
MODEL_COLOR = "#147c79"
PERSISTENCE_COLOR = "#d28a3b"
HELD_COLOR = "#bd5f54"
BACKGROUND = "#f7f9f7"


def read_json(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def style(figure: go.Figure, *, height=430) -> go.Figure:
    figure.update_layout(template="plotly_white", height=height, paper_bgcolor=BACKGROUND,
                         font=dict(family="Arial, sans-serif", color="#203334"),
                         margin=dict(l=60, r=24, t=65, b=60), legend_title_text="")
    return figure


def locations(stations: pd.DataFrame, holdout=()) -> go.Figure:
    points = stations.assign(fold=np.where(stations.station_id.isin(holdout), "Spatial holdout", "Fitting cohort"))
    hover = [x for x in ("station_name", "state_name", "city_name", "pm25_completeness") if x in points]
    chart = px.scatter(points, x="longitude", y="latitude", color="fold", hover_name="station_id", hover_data=hover,
                       labels={"longitude": "Longitude (°E)", "latitude": "Latitude (°N)"},
                       color_discrete_map={"Fitting cohort": MODEL_COLOR, "Spatial holdout": HELD_COLOR},
                       title="North India monitoring station locations")
    chart.update_traces(marker=dict(size=10, line=dict(width=1, color="white")))
    chart.update_yaxes(scaleanchor="x", scaleratio=1.14)
    return style(chart, height=530)


def summaries(history: pd.DataFrame) -> dict[str, pd.DataFrame]:
    local = history.timestamp.dt.tz_convert(IST)
    indexed = history.assign(
        month=local.dt.strftime("%Y-%m"), local_hour=local.dt.hour,
        weekpart=np.where(local.dt.dayofweek.ge(5), "Weekend", "Weekday"),
        season=np.select([local.dt.month.isin([11, 12, 1, 2]), local.dt.month.isin([6, 7, 8, 9])],
                         ["Winter", "Monsoon"], default="Other"),
    )
    group = indexed.groupby(["station_id", "month"], observed=True).pm25.agg(["count", "size"]).reset_index()
    group["completeness"] = group["count"] / group["size"]
    month = indexed.groupby(["month", "season"]).pm25.agg(median="median", readings="count").reset_index()
    high = indexed.assign(high=indexed.pm25.ge(150)).groupby("month").high.sum().rename("hours").reset_index()
    diurnal = indexed.groupby(["local_hour", "weekpart"]).pm25.agg(median="median", readings="count").reset_index()
    gaps = []
    acf = []
    for station, rows in history.groupby("station_id"):
        gaps.extend((station, int(length)) for length in outage_lengths(rows.pm25.notna().to_numpy()))
        signals = rows.pm25
        acf.append([signals.autocorr(lag) for lag in range(1, 25)])
    autocorrelation = np.nanmean(acf, axis=0)
    partial = [np.linalg.lstsq(toeplitz(np.r_[1, autocorrelation[:lag - 1]]), autocorrelation[:lag],
                               rcond=None)[0][-1] for lag in range(1, 25)]
    return {
        "month": month, "event_hours": high, "diurnal": diurnal, "missingness": group,
        "outages": pd.DataFrame(gaps, columns=["station_id", "hours"]),
        "serial": pd.DataFrame({"lag_hours": range(1, 25), "acf": autocorrelation, "pacf": partial}),
        "season": indexed.groupby("season").pm25.agg(median="median", readings="count").reset_index(),
    }


def eda_figures(history: pd.DataFrame, stations: pd.DataFrame, partitions: dict | None = None) -> dict:
    data = summaries(history)
    medians = history.groupby("station_id").pm25.median().rename("median_pm25")
    completeness = history.groupby("station_id").pm25.apply(lambda values: values.notna().mean())
    city = stations.groupby(["state_name", "city_name"]).size().rename("stations").reset_index()
    sample = history.dropna(subset=["pm25"]).sample(min(24000, int(history.pm25.notna().sum())), random_state=42)
    corr = history[["pm25", "pm10", *[x for x in WEATHER if x != "wind_direction_10m"]]].corr()
    charts = {
        "station_distribution": px.bar(city, x="state_name", y="stations", color="city_name",
                                       title="Station distribution by state and city"),
        "station_completeness": px.bar(completeness.sort_values(ascending=False), title="Valid PM2.5 by station",
                                       labels={"value": "Completeness", "station_id": "Station"}),
        "missingness_heatmap": px.imshow(
            data["missingness"].pivot(index="station_id", columns="month", values="completeness"),
            aspect="auto", color_continuous_scale="Teal", zmin=0, zmax=1,
            labels={"color": "Valid fraction"}, title="Monthly PM2.5 completeness by station",
        ),
        "outage_duration": px.histogram(data["outages"], x="hours", log_y=True, nbins=60,
                                        title="Continuous missing PM2.5 runs"),
        "pm25_distribution": px.histogram(sample, x="pm25", nbins=90, log_y=True, labels={"pm25": PM},
                                          title="Observed PM2.5 distribution"),
        "station_distributions": px.box(sample, x="station_id", y="pm25", points=False, labels={"pm25": PM},
                                        title="PM2.5 distributions across stations"),
        "seasonal_pollution": px.line(data["month"], x="month", y="median", markers=True,
                                      labels={"median": PM, "month": "Indian local month"},
                                      title="Monthly median PM2.5"),
        "hourly_pollution_patterns": px.line(data["diurnal"], x="local_hour", y="median", color="weekpart",
                                             labels={"median": PM, "local_hour": "Hour of day (IST)"},
                                             title="Weekday and weekend hourly profiles"),
        "seasonal_comparison": px.bar(data["season"], x="season", y="median", hover_data=["readings"],
                                       labels={"median": PM}, title="Winter, monsoon and other months"),
        "high_pollution_hours": px.bar(data["event_hours"], x="month", y="hours",
                                       title="Observed hours at or above 150 µg/m³"),
        "pollution_weather_correlation": px.imshow(corr, zmin=-1, zmax=1, color_continuous_scale="RdBu_r",
                                                  title="Pairwise Pearson correlations"),
        "serial_dependence": px.bar(data["serial"], x="lag_hours", y=["acf", "pacf"], barmode="group",
                                    title="Station-averaged ACF and Yule–Walker PACF approximation"),
        "station_pollution_map": px.scatter(
            stations.merge(medians, on="station_id"), x="longitude", y="latitude", color="median_pm25",
            hover_name="station_id", labels={"median_pm25": PM}, title="Spatial variation in station median PM2.5",
        ),
    }
    relation = make_subplots(rows=1, cols=3, subplot_titles=("Humidity", "Temperature", "Wind speed"))
    for position, column in enumerate(("relative_humidity_2m", "temperature_2m", "wind_speed_10m"), 1):
        points = sample.sample(2500, random_state=position)
        relation.add_trace(go.Scattergl(x=points[column], y=points.pm25, mode="markers",
                                        marker=dict(size=4, opacity=.25, color=MODEL_COLOR),
                                        showlegend=False), row=1, col=position)
    relation.update_yaxes(title_text=PM, col=1)
    relation.update_layout(title="PM2.5 and contemporaneous weather")
    charts["weather_relationships"] = relation
    lags = history.groupby("station_id").pm25.shift(1).loc[sample.index]
    paired = sample.assign(pm25_lag_1=lags).sample(4000, random_state=42).dropna(subset=["pm25_lag_1"])
    charts["lag_relationships"] = px.scatter(
        paired, x="pm25_lag_1", y="pm25", opacity=.25,
        labels={"pm25": PM, "pm25_lag_1": "Previous hour PM2.5 (µg/m³)"}, title="One-hour concentration dependence",
    )
    if partitions:
        sample = sample.copy()
        sample["partition"] = "outside"
        for name, (start, end) in partitions.items():
            mask = sample.timestamp.ge(pd.Timestamp(start)) & sample.timestamp.lt(pd.Timestamp(end))
            sample.loc[mask, "partition"] = name
        charts["partition_shift"] = px.box(
            sample, x="partition", y="pm25", points=False, labels={"pm25": PM},
            title="PM2.5 distribution by chronological block",
        )
    return {name: style(chart, height=550 if name == "missingness_heatmap" else 430)
            for name, chart in charts.items()}


def evaluation_figures(report: dict, trials: pd.DataFrame, scored: pd.DataFrame) -> dict:
    metrics = pd.DataFrame(report["temporal"])
    compare = metrics.melt(id_vars="horizon_hours", value_vars=["mae", "persistence_mae", "ridge_mae"],
                           var_name="model", value_name="value")
    coverage = pd.DataFrame({
        "horizon_hours": metrics.horizon_hours, "Calibrated": metrics.coverage,
        "Raw": [row.get("coverage") for row in report["before_calibration"]], "Nominal": 0.80,
    })
    stale = pd.DataFrame(report["synthetic_staleness"])
    stale = stale.loc[stale.scenario.eq("delayed_arrival") & stale.horizon_hours.isin([1, 3, 6])]
    unseen = pd.DataFrame(report["unseen_stations"])
    acts = pd.DataFrame(report["scheduling"])
    valid = scored.loc[scored.fold.eq("temporal") & scored.scenario.eq("natural") & scored.q50.notna()]
    residuals = valid.sample(min(15000, len(valid)), random_state=42)
    residuals = residuals.assign(error=residuals.q50 - residuals.actual)
    charts = {
        "forecast_accuracy": px.line(compare, x="horizon_hours", y="value", color="model", markers=True,
                                      labels={"value": "MAE (µg/m³)"}, title="Test MAE by forecast lead"),
        "prediction_interval_coverage": px.line(coverage, x="horizon_hours", y=["Calibrated", "Raw", "Nominal"],
                                                  markers=True, title="Observed versus nominal coverage"),
        "interval_width": px.line(metrics, x="horizon_hours", y=["width", "median_width"], markers=True,
                                   title="Average and median prediction interval width"),
        "pinball_loss": px.line(pd.DataFrame(metrics.pinball.tolist()).assign(lead=metrics.horizon_hours),
                                  x="lead", y=["q10", "q50", "q90"], markers=True,
                                  title="Quantile pinball loss by lead"),
        "missing_data_robustness": px.line(stale, x="injected_delay_hours", y="availability",
                                           color="horizon_hours", markers=True, title="Availability under simulated delays"),
        "stale_calibration": px.line(stale, x="injected_delay_hours", y="coverage",
                                      color="horizon_hours", markers=True, title="Coverage under simulated delays"),
        "stale_error": px.line(stale, x="injected_delay_hours", y="mae", color="horizon_hours",
                                markers=True, title="PM2.5 error under simulated delays"),
        "stale_interval_width": px.line(stale, x="injected_delay_hours", y="width", color="horizon_hours",
                                         markers=True, title="Prediction interval width under simulated delays"),
        "experiment_comparison": px.bar(trials.loc[trials.fold.eq("temporal")].sort_values("mae"),
                                        x="trial", y="mae", title="Validation experiment comparison"),
        "residuals": px.histogram(residuals, x="error", color="horizon_hours", barmode="overlay",
                                   nbins=75, title="Signed error on the temporal holdout"),
        "actual_vs_predicted": px.scatter(residuals.loc[residuals.horizon_hours.eq(6)], x="actual", y="q50",
                                           opacity=.25, title="Six-hour actual versus predicted concentrations"),
        "activity_scheduling": px.bar(acts, x="duration_hours", y="oracle_regret", color="strategy",
                                       barmode="group", title="Activity scheduling regret versus the oracle"),
    }
    if not unseen.empty:
        matching = pd.DataFrame(report["seen_on_spatial_stations"]) if "seen_on_spatial_stations" in report else metrics
        spatial = pd.concat([matching.assign(cohort="Seen"), unseen.assign(cohort="Unseen")], ignore_index=True)
        charts["spatial_generalization"] = px.line(spatial, x="horizon_hours", y="mae", color="cohort",
                                                   markers=True, title="Accuracy on the same stations, seen and unseen")
    return {name: style(figure) for name, figure in charts.items()}


def demo_forecasts(history: pd.DataFrame, scored: pd.DataFrame, artifact: Path) -> tuple[dict, pd.DataFrame]:
    main = load_bundle(artifact / "forecast.joblib")
    holdout = load_bundle(artifact / "spatial_holdout.joblib")
    spatial = scored.loc[scored.fold.eq("spatial") & scored.q50.notna()]
    unseen_id = spatial.station_id.value_counts().idxmax()
    fresh = scored.loc[(scored.fold.eq("temporal")) & scored.scenario.eq("natural") & scored.age_hours.eq(0)]
    sample_time = fresh.groupby("timestamp").size().sort_index()
    common = spatial.loc[spatial.station_id.eq(unseen_id), "timestamp"]
    issue = sample_time.loc[sample_time.index.isin(common)].index[-1]
    usable = fresh.loc[fresh.timestamp.eq(issue), "station_id"].drop_duplicates().tolist()
    seen_ids = [station for station in usable if station != unseen_id][:3]
    if not seen_ids:
        seen_ids = usable[:1]
    clipped = history.loc[history.timestamp.between(issue - pd.Timedelta(hours=35), issue + pd.Timedelta(hours=6))]
    fresh_reply = predict(clipped, main, issue, seen_ids)
    stale = clipped.loc[clipped.station_id.eq(seen_ids[0])].copy()
    stale.loc[stale.timestamp.gt(issue - pd.Timedelta(hours=3)), ["pm25", "pm10"]] = np.nan
    stale_reply = predict(stale, main, issue, [seen_ids[0]])
    stale.loc[stale.timestamp.gt(issue - pd.Timedelta(hours=9)), ["pm25", "pm10"]] = np.nan
    abstain_reply = predict(stale, main, issue, [seen_ids[0]])
    unseen_reply = predict(clipped, holdout, issue, [unseen_id])
    examples = dict(fresh_station_example=fresh_reply, stale_station_example=stale_reply,
                    unseen_station_example=unseen_reply, abstention_example=abstain_reply)
    return examples, clipped


def forecast_figure(examples: dict, history: pd.DataFrame) -> go.Figure:
    figure = go.Figure()
    options = []
    for scenario, response in examples.items():
        issue = pd.Timestamp(response["forecast_issue_at"])
        for station in response["stations"]:
            if not station["forecasts"]:
                continue
            sid = station["station_id"]
            start = len(figure.data)
            subset = history.loc[history.station_id.eq(sid)]
            last = pd.Timestamp(station["data_quality"]["last_pm25_at"])
            observed = subset.loc[subset.timestamp.le(last)]
            future = subset.loc[subset.timestamp.gt(issue)]
            fc = pd.DataFrame(station["forecasts"])
            fc["valid_at"] = pd.to_datetime(fc.valid_at)
            visible = not options
            figure.add_trace(go.Scatter(x=observed.timestamp, y=observed.pm25, name="Observed at issue",
                                        line=dict(color="#263b50"), visible=visible))
            figure.add_trace(go.Scatter(x=fc.valid_at, y=fc.q90, name="Q90", line=dict(width=0),
                                        showlegend=False, visible=visible))
            figure.add_trace(go.Scatter(x=fc.valid_at, y=fc.q10, name="Q10–Q90", fill="tonexty",
                                        fillcolor="rgba(20,124,121,.19)", line=dict(width=0), visible=visible))
            figure.add_trace(go.Scatter(x=fc.valid_at, y=fc.q50, name="Q50", mode="lines+markers",
                                        line=dict(color=MODEL_COLOR), visible=visible))
            figure.add_trace(go.Scatter(x=future.timestamp, y=future.pm25, name="Observed later",
                                        mode="markers", marker=dict(color=HELD_COLOR), visible=visible))
            figure.add_trace(go.Scatter(x=fc.valid_at, y=[observed.pm25.dropna().iloc[-1]] * len(fc),
                                        name="Persistence", line=dict(color=PERSISTENCE_COLOR, dash="dot"),
                                        visible=visible))
            options.append((scenario.replace("_station_example", "").title() + " | " + sid,
                            start, len(figure.data)))
    figure.update_layout(title="Six-hour PM2.5 replay", yaxis_title=PM, xaxis_title="UTC",
                         updatemenus=[dict(x=1, y=1.15, buttons=[
                             dict(label=label, method="update",
                                  args=[{"visible": [lo <= i < hi for i in range(len(figure.data))]}])
                             for label, lo, hi in options
                         ])])
    return style(figure, height=490)


def geojson(stations: pd.DataFrame) -> dict:
    fields = ["station_id", "station_name", "state_name", "city_name", "pm25_completeness"]
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [row["longitude"], row["latitude"]]},
         "properties": {key: row[key] for key in fields if key in row}}
        for row in stations.to_dict(orient="records")
    ]}


def static_report(report: dict, output: Path) -> None:
    """Save a printable figure and the underlying report tables."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    metrics = pd.DataFrame(report["temporal"])
    unseen = pd.DataFrame(report["unseen_stations"])
    coverage = metrics.coverage * 100
    plt.rcParams.update({"font.family": "DejaVu Sans", "axes.spines.top": False, "axes.spines.right": False})
    figure, axes = plt.subplots(1, 2, figsize=(10, 4), layout="constrained")
    axes[0].plot(metrics.horizon_hours, metrics.mae, marker="o", color=MODEL_COLOR, label="Temporal model")
    axes[0].plot(metrics.horizon_hours, metrics.persistence_mae, marker=".",
                 color=MODEL_COLOR, linestyle="--", label="Temporal persistence")
    if not unseen.empty:
        axes[0].plot(unseen.horizon_hours, unseen.mae, marker="o", color=HELD_COLOR, label="Unseen model")
        axes[0].plot(unseen.horizon_hours, unseen.persistence_mae, marker=".",
                     color=HELD_COLOR, linestyle="--", label="Unseen persistence")
    axes[0].set(ylabel="MAE (µg/m³)", xlabel="Forecast lead (hours)", xticks=range(1, 7))
    axes[0].legend(frameon=False)
    axes[1].plot(metrics.horizon_hours, coverage, "o-", color=MODEL_COLOR, label="Calibrated")
    axes[1].axhline(80, color="#52696a", linestyle="--", label="Nominal 80%")
    axes[1].set(ylabel="Observed coverage (%)", xlabel="Forecast lead (hours)", xticks=range(1, 7))
    axes[1].legend(frameon=False)
    for panel in axes:
        panel.grid(axis="y", color="#e8ecea")
    figure.suptitle("North India PM2.5 forecast holdout")
    figures = output / "figures"
    figures.mkdir(parents=True, exist_ok=True)
    figure.savefig(figures / "forecast_holdout.png", dpi=180)
    figure.savefig(figures / "forecast_holdout.svg")
    plt.close(figure)
    for key in ("temporal", "unseen_stations", "seen_on_spatial_stations", "synthetic_staleness", "scheduling"):
        save_table(output / "tables" / f"{key}.csv", pd.DataFrame(report[key]))


def engineering_summary(manifest: dict, report: dict, quality: dict, stations: pd.DataFrame,
                        trials: pd.DataFrame, destination: Path) -> None:
    """Render a compact Markdown record directly from the completed run."""
    distribution = ", ".join(f"{state} {count}" for state, count in stations.state_name.value_counts().items())
    recovery = quality.get("backfill", {})
    reconciled = sum(row["added_pm25"] > 0 for row in recovery.values())
    added = sum(row["added_pm25"] for row in recovery.values())
    total = report["all_test_issue_availability"]
    bootstrap = {row["horizon_hours"]: row for row in report["day_block_mae_gain_intervals"]}
    runs = trials.loc[(trials.fold == "temporal"), "trial"].tolist()
    header = f"""# North India V2 engineering summary

Model `{manifest['model_version']}` · artifact schema {manifest['version']} · unit µg/m³

## Dataset and run

- The requested IST grid spans {quality['requested_start_ist']} through {quality['requested_end_ist']}.
- {len(stations)} selected stations, {manifest['station_hours']:,} station-hours and
  {manifest['pm25_valid']:,} valid PM2.5 hours ({manifest['pm25_completeness']:.1%}).
- Station distribution is {distribution}. The spatial fold withheld {len(manifest['spatial_holdout_stations'])} stations.
- The exact observed range is {manifest['first_observed_at']} to {manifest['last_observed_at']} UTC.
  OpenAQ supplied {added:,} additional PM2.5 station-hours across {reconciled} reconciled CPCB stations.
- The chosen model uses {manifest['feature_count']} inputs, three quantile tree ensembles,
  and {'a' if manifest['specialized_lead_1'] else 'no'} separate +1 hour median specialist. Selected trial
  `{manifest['selected_trial']}`. ML median weights by lead are `{manifest['blend']}`.
- Main-fold fit and calibration took {manifest['elapsed_seconds']:.1f} seconds on
  {manifest['cpu_threads']} threads. Total train-and-evaluate time was {manifest['total_run_seconds']:.1f} seconds.
  Bundle size is {manifest['model_bytes'] / 1024**2:.2f} MiB.
- Validation compared {', '.join(runs)}. The full table includes sample counts and estimator settings.

## Temporal holdout

The raw test block runs from {manifest['partitions']['test'][0]} to {manifest['partitions']['test'][1]} UTC
(exclusive). The bootstrap interval is the 2.5th–97.5th percentile of the paired MAE gain over persistence,
with local days resampled as blocks.

| Lead | Scored hours | MAE | RMSE | Persistence MAE | Seasonal MAE | Ridge MAE | Coverage | Mean width | MAE gain interval |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
"""
    lines = [header]
    for row in report["temporal"]:
        lead = row["horizon_hours"]
        block = bootstrap[lead]
        lines.append(
            f"| +{lead} | {row['samples']:,} | {row['mae']:.2f} | {row['rmse']:.2f} | "
            f"{row['persistence_mae']:.2f} | {row['seasonal_persistence_mae']:.2f} | {row['ridge_mae']:.2f} | "
            f"{row['coverage']:.1%} | {row['width']:.1f} | "
            f"{block['mae_gain_low']:.2f} to {block['mae_gain_high']:.2f} |\n",
        )
    before = report["before_calibration"][-1]
    final = report["temporal"][-1]
    lines.append(
        f"\nAt +6, calibration changed coverage from {before['coverage']:.1%} to {final['coverage']:.1%} "
        f"and mean width from {before['width']:.1f} to {final['width']:.1f} µg/m³. "
        f"Across the entire test issue grid, replay inputs met the age and completeness rules at "
        f"{total['available_slots']:,} of {total['issue_slots']:,} station-hour issues "
        f"({total['availability']:.1%}), including hours with no future target for scoring.\n",
    )
    lines.append("\n## Unseen stations\n\n| Lead | MAE seen | MAE unseen | Unseen coverage | Unseen samples |\n"
                 "| ---: | ---: | ---: | ---: | ---: |\n")
    for seen, unseen in zip(report["seen_on_spatial_stations"], report["unseen_stations"], strict=True):
        lines.append(f"| +{unseen['horizon_hours']} | {seen['mae']:.2f} | {unseen['mae']:.2f} | "
                     f"{unseen['coverage']:.1%} | {unseen['samples']:,} |\n")
    lines.append("\nThe seen and unseen metrics use matching station and time targets. The two fitted models "
                 "were selected in their own training folds.\n")
    lines.append("\n## Six-hour forecasts under simulated reporting delays\n\n"
                 "| Age | Forecast availability | MAE | Coverage | Mean width | Labels |\n"
                 "| ---: | ---: | ---: | ---: | ---: | ---: |\n")
    for row in report["synthetic_staleness"]:
        if row["scenario"] != "delayed_arrival" or row["horizon_hours"] != 6:
            continue
        model = f"{row['mae']:.2f} | {row['coverage']:.1%} | {row['width']:.1f}" if row["samples"] else "— | — | —"
        lines.append(f"| {row['injected_delay_hours']}h | {row['availability']:.1%} | "
                     f"{model} | {row['eligible_labels']:,} |\n")
    lines.append("\n## Same-city activity scheduling replay\n\n"
                 "| Duration | Strategy | Observed PM2.5 | Regret versus oracle | Reduction versus persistence | City issues |\n"
                 "| ---: | --- | ---: | ---: | ---: | ---: |\n")
    for row in report["scheduling"]:
        lines.append(f"| {row['duration_hours']}h | {row['strategy']} | {row['observed_mean_pm25']:.2f} | "
                     f"{row['oracle_regret']:.2f} | {row['reduction_vs_persistence']:.2f} | {row['samples']:,} |\n")
    if manifest["peak_resident_memory_mib"] is not None:
        lines.append(f"\nThe training process reached a peak working set of approximately "
                     f"{manifest['peak_resident_memory_mib']:.0f} MiB.\n")
    lines.append("\n## Interpretation\n\nThe replay uses observation times because historical arrival timestamps "
                 "are unavailable. Uncertainty scores are empirical. The V1 bundle covers a different period and "
                 "has multiple targets. A head-to-head comparison requires a common test protocol. Baselines use "
                 "persistence, seasonal persistence, rolling means and Ridge. The weather ablation uses retrospective "
                 "ERA5. Clinical and ground-level safety require separate validation.\n")
    write_bytes(destination, "".join(lines).encode())


def export_demo(config: dict, artifact: Path, output: Path) -> None:
    artifact, output = Path(artifact), Path(output)
    manifest = read_json(artifact / "model_metadata.json")
    report = read_json(artifact / "evaluation.json")
    history = read_table(config["output"])
    stations = read_table(Path(config["metadata"]) / "selected_stations.csv")
    trials = read_table(artifact / "experiment_results.csv")
    scored = read_table(artifact / "test_predictions.parquet")
    examples, history_slice = demo_forecasts(history, scored, artifact)
    stamp = {
        "model_version": manifest["model_version"], "partitions_utc": manifest["partitions"],
        "unit": "ug/m3", "mode": "historical_replay",
        "observed_station_hours": manifest["pm25_valid"], "nominal_interval_coverage": 0.8,
        "definitions": {"mae": "mean absolute error against station PM2.5", "rmse": "root mean squared error",
                        "coverage": "fraction of observed PM2.5 inside Q10–Q90",
                        "width": "mean Q90 minus Q10", "samples": "count of scored target hours"},
    }
    save_json(output / "metadata.json", stamp)
    for key, values in {
        "dataset_summary": {name: manifest[name] for name in ("station_hours", "pm25_valid", "pm25_completeness",
                                                              "first_observed_at", "last_observed_at")},
        "model_summary": manifest,
        "performance_by_horizon": report["temporal"],
        "calibration_results": {"before": report["before_calibration"], "after": report["temporal"]},
        "unseen_station_results": {"unseen": report["unseen_stations"],
                                   "same_stations_seen": report["seen_on_spatial_stations"]},
        "stale_data_results": {"synthetic": report["synthetic_staleness"], "natural": report["natural_staleness"]},
        "experiment_comparison": json.loads(trials.to_json(orient="records")),
    }.items():
        save_json(output / "metrics" / f"{key}.json", {"metadata": stamp, "data": values})
    selected = stations.station_id.isin(manifest["spatial_holdout_stations"])
    for key, frame in (("training_stations", stations), ("holdout_stations", stations.loc[selected])):
        save_json(output / "maps" / f"{key}.geojson", {**geojson(frame), "metadata": stamp})
    save_json(output / "maps" / "station_analytics.json",
              {"metadata": stamp, "data": json.loads(stations.to_json(orient="records"))})
    for key, reply in examples.items():
        save_json(output / "forecasts" / f"{key}.json", reply)
    save_json(output / "forecasts" / "activity_window_backtest.json",
              {"metadata": stamp, "data": report["scheduling"]})
    save_json(artifact / "example_forecasts.json", examples)
    save_table(output / "forecasts" / "replay_observations.csv",
               history_slice[["station_id", "timestamp", "pm25"]])
    charts = eda_figures(history, stations, manifest["partitions"])
    charts.update(evaluation_figures(report, trials, scored))
    charts["station_locations"] = locations(stations, manifest["spatial_holdout_stations"])
    charts["forecast_replay"] = forecast_figure(examples, history_slice)
    for name, chart in charts.items():
        chart.update_layout(meta=stamp)
        write_bytes(output / "charts" / f"{name}.json", chart.to_json().encode())
    important = ["station_locations", "seasonal_pollution", "forecast_accuracy", "prediction_interval_coverage",
                 "spatial_generalization", "stale_error", "forecast_replay", "activity_scheduling"]
    blocks = [charts[key].to_html(full_html=False, include_plotlyjs=True if index == 0 else False)
              for index, key in enumerate(important)]
    header = f"""<!doctype html><html lang="en"><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Clear Air Window | Model analytics</title>
<style>body{{font-family:Arial,sans-serif;background:#f7f9f7;color:#203334;margin:0}}
main{{max-width:1120px;margin:40px auto;padding:0 20px}} h1{{font-size:2.5rem}} p{{line-height:1.5}}</style>
<main><h1>Clear Air Window model analytics</h1>
<p>{len(stations)} stations · {manifest['pm25_valid']:,} observed PM2.5 hours ·
{manifest['pm25_completeness']:.1%} completeness. All scores are retrospective.</p>"""
    write_bytes(output / "dashboard.html", (header + "".join(blocks) + "</main></html>").encode())
    reports = output.parent / "reports"
    static_report(report, reports)
    quality = read_json(Path(config["metadata"]) / "data_quality_report.json")
    engineering_summary(manifest, report, quality, stations, trials, reports / "engineering_summary.md")