"""Build and execute nine reusable analyses against the saved run."""

import asyncio
from pathlib import Path
import sys
import tempfile

from .config import save_json


def definitions() -> list[tuple]:
    """Return notebook titles, descriptions and executable cells."""
    return [
        (
            "01_station_selection_and_data_collection", "Station selection and data collection",
            "Audit catalogue coverage against measurements and verify the geographical cohort.",
            [
                ("code", """from clear_air.config import load_config
from clear_air.dataset import discover
cfg = load_config(DATA_CONFIG)
catalogue = discover(cfg)
quality = read_json(Path(cfg['metadata']) / 'data_quality_report.json')
selected = read_table(Path(cfg['metadata']) / 'selected_stations.csv')
decisions = read_table(Path(cfg['metadata']) / 'station_selection.csv')
display(pd.DataFrame({
    'requested': [quality['requested_stations']], 'audited': [quality['audited_candidates']],
    'accepted': [quality['selected_stations']], 'catalogue_entries': [len(catalogue)],
    'hourly_slots': [quality['station_hours']], 'weather_join_rate': [quality['weather_join_fraction']],
}))
display(decisions.selection.value_counts().to_frame('catalogue entries'))
display(pd.Series(quality['pm25_value_provenance'], name='station-hours').to_frame())
display(selected[['station_id', 'station_name', 'state_name', 'city_name', 'source',
                  'pm25_completeness', 'winter_completeness', 'longest_gap_hours',
                  'first_pm25_utc', 'last_pm25_utc']])"""),
                ("code", """from clear_air.analytics import locations
locations(selected, manifest['spatial_holdout_stations']).show()
display(selected.groupby('state_name').size().sort_values(ascending=False).to_frame('stations'))
display(Markdown(f"The requested grid is {quality['requested_start_ist']} to {quality['requested_end_ist']} IST. "
                 f"The first and last valid PM2.5 readings were {manifest['first_observed_at']} and "
                 f"{manifest['last_observed_at']} UTC. {manifest['pm25_completeness']:.1%} of slots contain valid PM2.5."))"""),
            ],
            "The pipeline measures coverage from actual responses. A catalogue first or last date cannot show holes inside the period. Candidate and spacing quotas shape geographical representation. ERA5 is retrospective. Run prepare with configs/data.yaml to resume downloads from the cache.",
        ),
        (
            "02_exploratory_data_analysis", "Exploratory data analysis",
            "Describe seasonal, spatial and temporal structure and inspect missing or extreme readings.",
            [
                ("code", """from clear_air.analytics import summaries
history = read_table(DATA['output'])
summary = summaries(history)
display(summary['month'].round(2))
display(summary['season'].round(2))
display(summary['outages'].hours.describe(percentiles=[.5,.9,.99]).round(1))
winter = summary['season'].set_index('season').loc['Winter', 'median']
monsoon = summary['season'].set_index('season').loc['Monsoon', 'median']
display(Markdown(f"Median station-hour PM2.5 was **{winter:.1f} µg/m³ in winter** and "
                 f"**{monsoon:.1f} µg/m³ in monsoon months**. Monthly availability varies across the period."))"""),
                ("code", """for name in ('station_locations', 'station_distribution', 'station_completeness', 'missingness_heatmap',
             'outage_duration', 'pm25_distribution', 'station_distributions', 'seasonal_pollution',
             'hourly_pollution_patterns', 'seasonal_comparison', 'high_pollution_hours',
             'pollution_weather_correlation', 'weather_relationships', 'serial_dependence',
             'lag_relationships', 'station_pollution_map', 'partition_shift'):
    chart(name)"""),
            ],
            "The hourly and weekly profiles use Indian local time. High values remain in the source sample unless invalid under the cleaning rules. The event chart uses a descriptive 150 µg/m³ threshold. Correlations and lag relationships describe the observed sample and cannot establish causation. The PACF chart is a Yule–Walker approximation from averaged station autocorrelations.",
        ),
        (
            "03_preprocessing_and_feature_engineering", "Preprocessing and feature engineering",
            "Trace source observations through UTC normalization, lag computation, exact-hour labeling and outage simulation.",
            [
                ("code", """import numpy as np
from clear_air.dataset import history_from
from clear_air.features import build_origins, expand_leads, HORIZONS
from clear_air.data import clean_pollution
selected = read_table(Path(DATA['metadata']) / 'selected_stations.csv')
station = selected.loc[selected.source.eq('cpcb_caaqm')].iloc[0]
history = history_from(DATA['output'])
rows = history.loc[history.station_id.eq(station.station_id)].reset_index(drop=True)
raw_file = sorted((Path(DATA['cache']) / 'pollution').glob(station.station_id + '-*.csv'))[0]
raw = read_table(raw_file)
display(raw.head())
display(clean_pollution(raw, station.source).head())
display(rows.head())"""),
                ("code", """chosen = next(pos for pos in range(25, len(rows)-6) if rows.pm25.iloc[pos-6:pos+7].notna().all())
natural = build_origins(rows, np.array([chosen]))
delayed = build_origins(rows, np.array([chosen]), outage=3, scenario='delayed_arrival')
label = rows.pm25.iloc[chosen + HORIZONS].to_numpy()
for view in (natural, delayed):
    for lead, actual in zip(HORIZONS, label):
        view[f'actual_{lead}'] = actual
paired = expand_leads(pd.concat([natural, delayed]), labels=True)
display(paired[['scenario', 'horizon_hours', 'timestamp', 'valid_at', 'age_hours', 'pm25_lag_0',
                'pm25_mean_6h', 'persistence', 'actual']])
display(pd.DataFrame(manifest['partitions'], index=['first issue UTC', 'exclusive raw boundary UTC']).T)
chart('lag_relationships')"""),
            ],
            "The two replay examples use identical future labels. Masking recent values alters age, lags, rolling features and persistence. Exact joins preserve missing labels. The six-hour purge prevents labels from crossing chronological boundaries.",
        ),
        (
            "04_model_training_and_experiments", "Model training and experiments",
            "Compare baselines, bounded gradient-boosting runs, feature ablations and the short-horizon hybrid.",
            [
                ("code", """from clear_air.training import train
RETRAIN = False
if RETRAIN:
    train(load_config(ROOT / 'configs' / 'training.yaml'))
trials = read_table(ARTIFACT / 'experiment_results.csv')
display(trials.loc[trials.fold.eq('temporal')].sort_values('mae').round(3))
display(pd.DataFrame([manifest['hyperparameters']]))
display(Markdown(f"Selected **{manifest['selected_trial']}** with {manifest['feature_count']} inputs. "
                 f"Final fold fitting took {manifest['elapsed_seconds']:.1f} seconds. "
                 f"Bundle size is {manifest['model_bytes']/1024**2:.2f} MiB. "
                 f"Lead-specific median weight on ML: {manifest['blend']}."))"""),
                ("code", """chart('experiment_comparison')
display(pd.DataFrame.from_dict(manifest['split_examples'], orient='index', columns=['supervised examples']))"""),
            ],
            "Validation drives model and median-blend selection. An independent calibration block adjusts the resulting uncertainty tails. The ERA5 ablation answers a retrospective question. The deployable candidate can run on pollution readings and calendar features without a weather dependency.",
        ),
        (
            "05_model_evaluation_and_calibration", "Model evaluation and calibration",
            "Measure accuracy, interval calibration and distribution shift on the untouched temporal holdout.",
            [
                ("code", """from clear_air.evaluation import point_metrics
temporal = pd.DataFrame(REPORT['temporal'])
display(temporal[['horizon_hours', 'samples', 'mae', 'rmse', 'bias', 'persistence_mae',
                  'seasonal_persistence_mae', 'coverage', 'width', 'interval_score']].round(3))
display(pd.DataFrame(REPORT['day_block_mae_gain_intervals']).round(3))
for key in ('by_season', 'by_severity'):
    subset = pd.DataFrame(REPORT[key]).query('horizon_hours in [1, 6]')
    display(subset.round(3))
if 'by_target_source' in REPORT:
    by_source = pd.DataFrame(REPORT['by_target_source']).query('horizon_hours in [1, 6]')
    display(by_source[['pm25_source', 'horizon_hours', 'samples', 'mae', 'coverage']].round(3))
first, last = temporal.iloc[0], temporal.iloc[-1]
display(Markdown(f"MAE was **{first.mae:.1f}** and **{last.mae:.1f} µg/m³** at +1 and +6 hours. "
                 f"Empirical interval coverage was **{first.coverage:.1%}** and **{last.coverage:.1%}**."))"""),
                ("code", """for name in ('actual_vs_predicted', 'forecast_accuracy', 'residuals', 'prediction_interval_coverage',
             'interval_width', 'pinball_loss'):
    chart(name)"""),
            ],
            "Coverage applies to an individual target hour. Dependent errors and seasonal shift limit the interpretation of empirical tail calibration. The day-block bootstrap treats days as the resampling unit. Forecasts are retrospective.",
        ),
        (
            "06_unseen_station_generalization", "Unseen station generalization",
            "Measure transfer to withheld monitoring stations and verify inference without known station IDs.",
            [
                ("code", """from clear_air.models import load_bundle
spatial = load_bundle(ARTIFACT / 'spatial_holdout.joblib')
held = set(manifest['spatial_holdout_stations'])
assert held.isdisjoint(spatial['stations'])
selected = read_table(Path(DATA['metadata']) / 'selected_stations.csv')
display(selected.loc[selected.station_id.isin(held), ['station_id', 'station_name', 'city_name', 'state_name']])
display(pd.DataFrame(REPORT['unseen_stations'])[['horizon_hours', 'samples', 'mae', 'rmse', 'coverage']].round(3))
display(pd.DataFrame(REPORT['unseen_by_region']).query('horizon_hours == 6').round(3))
display(pd.json_normalize(REPORT['spatial_coordinate_ablation']).round(3))
example = read_json(ASSETS / 'forecasts' / 'unseen_station_example.json')['stations'][0]
assert example['seen_during_training'] is False and example['status'] == 'ok'
display(example)"""),
                ("code", """chart('station_locations')
chart('spatial_generalization')"""),
            ],
            "Held stations contribute neither fitting examples nor calibration scores in the spatial fold. Their recent measured histories are legitimate inference context. The spatial comparison uses the same stations seen by the full model and unseen by the reduced fit. One grouped fold cannot establish performance at arbitrary locations.",
        ),
        (
            "07_stale_data_robustness", "Stale-data robustness",
            "Compare naturally stale observations, controlled reporting delays and abstention.",
            [
                ("code", """from clear_air.features import LOOKBACK
synthetic = pd.DataFrame(REPORT['synthetic_staleness'])
columns = ['scenario', 'injected_delay_hours', 'horizon_hours', 'samples', 'availability', 'mae', 'coverage', 'width']
display(synthetic.loc[synthetic.horizon_hours.eq(6)].reindex(columns=columns).round(3))
display(pd.DataFrame(REPORT['natural_staleness']).query('horizon_hours == 6').round(3))
display(pd.DataFrame(REPORT['all_test_issue_availability']['by_month']).round(3))
display(pd.json_normalize(REPORT['ablation_unaugmented_stale_mae']).query('horizon_hours == 6').round(3))
example = read_json(ASSETS / 'forecasts' / 'abstention_example.json')['stations'][0]
assert example['status'] == 'stale' and not example['forecasts']
display(example)"""),
                ("code", """for name in ('missing_data_robustness', 'stale_error', 'stale_calibration', 'stale_interval_width'):
    chart(name)"""),
            ],
            "Simulated delays hold future labels fixed and recompute input features. At nine hours the model abstains. Natural delayed cases may differ systematically from simulated open-loop outages. The paired augmentation experiment compares the same residual model and feature set with and without simulated outages in fitting.",
        ),
        (
            "08_forecast_inference_and_visualization", "Forecast inference and visualization",
            "Replay the served JSON contract for multiple stations and inspect uncertainty jointly with persistence.",
            [
                ("code", """from clear_air.inference import predict
from clear_air.models import load_bundle
examples = read_json(ARTIFACT / 'example_forecasts.json')
history = read_table(DATA['output'])
default = examples['fresh_station_example']
ISSUE = default['forecast_issue_at']
STATIONS = [item['station_id'] for item in default['stations']]
reply = predict(history, load_bundle(ARTIFACT / 'forecast.joblib'), ISSUE, STATIONS)
display(pd.DataFrame([dict(station_id=item['station_id'], status=item['status'], **item['data_quality'])
                      for item in reply['stations']]))
display(pd.DataFrame(reply['stations'][0]['forecasts']))
display(reply['stations'][0])"""),
                ("code", """chart('forecast_replay')"""),
            ],
            "The chart selector changes the shown station and replay scenario. Modify ISSUE and STATIONS to query another historical window. Dots after issue time are retained separately for hindsight scoring. Live mode requires known availability or ingestion times.",
        ),
        (
            "09_demo_analytics_dashboard", "Demo analytics dashboard",
            "Summarize the dataset, model performance and activity-window experiments for the demo frontend.",
            [
                ("code", """from clear_air.analytics import read_json
display(Markdown(f"**{len(manifest['stations'])} stations** · **{manifest['pm25_valid']:,} observed PM2.5 hours** "
                 f"· **{manifest['pm25_completeness']:.1%} completeness**."))
scheduling = pd.DataFrame(REPORT['scheduling'])
display(scheduling[['duration_hours', 'strategy', 'samples', 'observed_mean_pm25', 'oracle_regret',
                    'reduction_vs_persistence', 'fraction_at_or_above_threshold']].round(2))"""),
                ("code", """for name in ('station_locations', 'seasonal_pollution', 'station_completeness', 'experiment_comparison',
             'forecast_accuracy', 'prediction_interval_coverage', 'spatial_generalization',
             'missing_data_robustness', 'forecast_replay', 'activity_scheduling'):
    chart(name)"""),
            ],
            "For each city and issue time with complete observed outcomes, the replay compares same-city candidate station windows of one to three hours. The uncertainty-aware score adds half of the upper-tail distance to the median. The concentration difference is an exposure proxy. The experiment does not validate ground-level air or medical safety.",
        ),
    ]


def execute_notebooks(destination: Path, artifact: Path, data_config: Path) -> None:
    import nbformat as nbf
    from jupyter_client import AsyncKernelManager
    from jupyter_client.kernelspec import KernelSpecManager
    from nbclient import NotebookClient

    root = Path.cwd().resolve()
    destination = Path(destination)
    destination.mkdir(exist_ok=True, parents=True)
    artifact = Path(artifact)
    data_config = Path(data_config)
    introduction = f"""from pathlib import Path
import sys
ROOT = next(path for path in [Path.cwd(), *Path.cwd().parents] if (path / 'configs').is_dir())
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import os
os.chdir(ROOT)
import pandas as pd
import plotly.io as pio
from IPython.display import display, Markdown
from clear_air.analytics import read_json
from clear_air.config import load_config, read_table
ARTIFACT = ROOT / {artifact.as_posix()!r}
DATA_CONFIG = ROOT / {data_config.as_posix()!r}
ASSETS = ROOT / 'demo_assets'
DATA = load_config(DATA_CONFIG)
manifest = read_json(ARTIFACT / 'model_metadata.json')
REPORT = read_json(ARTIFACT / 'evaluation.json')
def chart(name):
    pio.read_json(ASSETS / 'charts' / (name + '.json')).show(renderer='plotly_mimetype')
"""
    with tempfile.TemporaryDirectory() as directory:
        kernels = Path(directory)
        save_json(kernels / "clear-air-v2" / "kernel.json", {
            "argv": [sys.executable, "-m", "ipykernel_launcher", "-f", "{connection_file}"],
            "display_name": "Clear Air V2", "language": "python",
            "env": {"IPYTHONDIR": str(kernels / "ipython")},
        })
        for name, title, objective, cells, limitations in definitions():
            content = [nbf.v4.new_markdown_cell(f"# {title}\n\n{objective}"),
                       nbf.v4.new_code_cell(introduction)]
            for kind, item in cells:
                create = nbf.v4.new_code_cell if kind == "code" else nbf.v4.new_markdown_cell
                content.append(create(item))
            content.append(nbf.v4.new_markdown_cell("## Interpretation and limitations\n\n" + limitations))
            notebook = nbf.v4.new_notebook(cells=content, metadata={
                "kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"},
            })
            path = destination / f"{name}.ipynb"
            manager = AsyncKernelManager(kernel_name="clear-air-v2",
                                         kernel_spec_manager=KernelSpecManager(kernel_dirs=[directory]))
            client = NotebookClient(notebook, km=manager, timeout=240,
                                    resources={"metadata": {"path": str(root)}})
            loop = asyncio.SelectorEventLoop if sys.platform == "win32" else None
            asyncio.run(client.async_execute(cleanup_kc=True), loop_factory=loop)
            nbf.write(notebook, path)
            print(f"Executed {path}", flush=True)