"""Export visualization inputs and execute the Phase 5 analysis notebook."""

import json
from pathlib import Path
import sys

import nbformat as nbf
from jupyter_client import KernelManager
from nbclient import NotebookClient

from .recommendation_evaluation import OUTPUT, save

NOTEBOOK = Path("notebooks/18_recommendation_analysis.ipynb")


class ProjectKernel(KernelManager):
    def format_kernel_cmd(self, extra_arguments=None):
        command = super().format_kernel_cmd(extra_arguments)
        command[0] = sys.executable
        return command


def windows_for_demo(capture):
    examples = []
    for case in capture["checks"]:
        response = case["response"]
        if case["http_status"] != 200:
            continue
        windows = []
        for group_number, group in enumerate(response["rankings"], start=1):
            for rank, window in enumerate([group["recommendation"], *group["alternatives"]], start=1):
                windows.append(dict(rank=rank, group=group_number, ranking_metric=group["ranking_metric"],
                                    recommended=rank == 1 and response["recommendation"] is not None, **window))
        examples.append(dict(scenario=case["scenario"], request=case["request"], status=response["status"],
                             windows=windows, rejected_windows=response["rejected_windows"]))
    return dict(verification=capture["verification"], captured_at=capture["captured_at"], examples=examples)


def main():
    capture = json.loads((OUTPUT / "recommendation_demo.json").read_text(encoding="utf-8"))
    save(OUTPUT / "candidate_windows.json", windows_for_demo(capture))
    md, code = nbf.v4.new_markdown_cell, nbf.v4.new_code_cell
    notebook = nbf.v4.new_notebook(cells=[
        md("""# Clear Air Window · Activity recommendation analysis

One spatial forecast batch covers the complete request. At each venue, the engine slides an hourly start across the permitted range and requires every timestamp through the end of the activity.

The labels are indexed at the issue timestamp plus the trained lead. Live station readings typically describe the preceding hour and are stamped at the end of the measurement period. The spatial API exposes timestamp-indexed concentration estimates and interpolates the regional hourly grid onto the same IST clock. The engine uses the trapezoidal approximation on this API curve. A two-hour activity uses three points. The integral in µg·h/m³ is a concentration-time exposure proxy. Window bounds combine hourly heuristics and carry no joint probability interpretation.

The demonstration below uses recorded outputs. The historical evaluation reuses the October–November geographical holdout benchmark, with monitoring sites as venue proxies and the whole holdout group excluded from donor supply."""),
        code("""import json
from pathlib import Path
import matplotlib.pyplot as plt
import pandas as pd
from IPython.display import display

ROOT = Path.cwd() if (Path.cwd() / 'demo_assets').is_dir() else Path.cwd().parent
ASSETS = ROOT / 'demo_assets' / 'recommendations'

def read(path):
    return json.loads(path.read_text(encoding='utf-8'))

capture = read(ASSETS / 'recommendation_demo.json')
window_data = read(ASSETS / 'candidate_windows.json')
report = read(ROOT / 'reports' / 'recommendation_evaluation.json')
examples = {item['scenario']: item for item in capture['checks']}
print(capture['verification'], capture['captured_at'])
display(pd.DataFrame([{'scenario': key, 'status': value['response'].get('status'),
                      'source': (value['response'].get('recommendation') or {}).get('forecast_source'),
                      'validation_errors': value['errors']}
                     for key, value in examples.items()]))"""),
        md("## Delhi · Forecast curve and every feasible activity window"),
        code("""from matplotlib.dates import DateFormatter
from zoneinfo import ZoneInfo

example = examples['delhi_local']['response']
winner = example['recommendation']
windows = next(row['windows'] for row in window_data['examples'] if row['scenario'] == 'delhi_local')
series = example['forecast_series']
fig, (curve, schedule) = plt.subplots(2, 1, figsize=(10, 6), sharex=True, layout='constrained')
colors = {'anand-vihar': '#2563eb', 'rk-puram': '#0f766e'}
for venue in series:
    forecasts = pd.DataFrame(venue['forecasts'])
    times = pd.to_datetime(forecasts.valid_at, utc=True)
    curve.plot(times, forecasts.pm25, marker='o', color=colors[venue['location_id']], label=venue['location_name'])
    if forecasts.lower_bound.notna().all():
        curve.fill_between(times, forecasts.lower_bound, forecasts.upper_bound,
                           color=colors[venue['location_id']], alpha=.13)
if winner:
    curve.axvspan(pd.Timestamp(winner['start_time']), pd.Timestamp(winner['end_time']), color='#eab308', alpha=.2,
                  label='Recommended time')
curve.set(ylabel='PM2.5 (µg/m³)')
curve.legend()
for i, window in enumerate(windows):
    times = [pd.Timestamp(window[key]) for key in ('start_time', 'end_time')]
    schedule.plot(times, [i, i], linewidth=6 if window['recommended'] else 3,
                  color=colors[window['location_id']], solid_capstyle='round')
schedule.set_yticks(range(len(windows)), [f"{w['location_name']} · rank {w['rank']}" for w in windows])
schedule.invert_yaxis()
schedule.xaxis.set_major_formatter(DateFormatter('%H:%M', tz=ZoneInfo('Asia/Kolkata')))
schedule.set(xlabel='Forecast time (IST)')
plt.show()"""),
        code("""comparison = example['original_plan_comparison']
fig, (ranked, plan) = plt.subplots(1, 2, figsize=(11, 3.5), layout='constrained')
labels = [f"#{w['rank']} {w['location_name']} {pd.Timestamp(w['start_time_ist']).strftime('%H:%M')}"
          for w in windows]
ranked.barh(labels, [w['mean_pm25'] for w in windows], color=[colors[w['location_id']] for w in windows])
ranked.invert_yaxis()
ranked.set(xlabel='Predicted mean PM2.5 (µg/m³)', title='Ranked candidate windows')
if comparison and comparison['status'] == 'comparable' and winner:
    plan.bar(['Original', 'Recommended'], [comparison['original_mean_pm25'], winner['mean_pm25']],
             color=['#64748b', '#0f766e'])
    plan.set(ylabel='Predicted mean PM2.5 (µg/m³)', title='Original plan comparison')
plt.show()"""),
        md("## Regional fallback, longer horizons and conservative ranking"),
        code("""for key in ['dhanbad_fallback', 'bengaluru_fallback', 'extended_auto', 'extended_local_only', 'conservative']:
    result = examples[key]['response']
    selected = result.get('recommendation')
    print(key, '-', result['status'], '-', result['explanation'])
    if selected:
        print('  Metric:', result['ranking_metric'], 'Score:', round(selected['ranking_score'], 2),
              'Overlap:', result['uncertainty_overlap'])
        print('  Regional detail:', [s['regional'] for s in result['forecast_series'] if s['regional']])"""),
        md("""## Retrospective decision quality

Baseline bars compare the observed concentration for matched decisions. The original-plan pair has its own denominator. Aggregate reduction uses the ratio of cohort means. The evaluation JSON also reports the mean and median per-decision percentage, which can be sensitive to windows with very low observed concentrations."""),
        code("""baselines = pd.DataFrame(read(ASSETS / 'baseline_comparison.json')).T
display(baselines[['paired_requests', 'average_actual_pm25', 'recommended_actual_pm25',
                   'cohort_actual_reduction_percent', 'percent_improving', 'mean_peak_reduction_ug_m3']].round(2))
ax = baselines[['average_actual_pm25', 'recommended_actual_pm25']].astype(float).plot.barh(
    color=['#94a3b8', '#0f766e'], figsize=(9, 3.5))
ax.set(xlabel='Observed mean PM2.5 (µg/m³)', ylabel='', title='ML recommendations and matched baselines')
plt.tight_layout()
plt.show()"""),
        code("""regret = pd.DataFrame(read(ASSETS / 'regret_analysis.json'))
durations = pd.DataFrame(read(ASSETS / 'duration_analysis.json')).T
fig, (hist, dur) = plt.subplots(1, 2, figsize=(10, 3.6), layout='constrained')
hist.hist(regret.regret_ug_m3, bins=30, color='#2563eb')
hist.axvline(regret.regret_ug_m3.median(), color='#eab308', label='Median')
hist.set(xlabel='ML regret vs. offline oracle (µg/m³)', ylabel='Matched decisions')
hist.legend()
dur.bar(durations.index, durations.mean_regret.astype(float), color='#0f766e')
dur.set(xlabel='Activity duration (hours)', ylabel='Mean regret (µg/m³)')
plt.show()
display(durations[['requests', 'recommendation_availability', 'constraint_satisfaction_rate',
                   'mean_regret', 'median_regret', 'ranking_pair_accuracy']].round(3))"""),
    ], metadata={"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}})
    NotebookClient(notebook, kernel_manager_class=ProjectKernel, timeout=120,
                   resources={"metadata": {"path": str(Path.cwd())}}).execute()
    nbf.write(notebook, NOTEBOOK)
    print(NOTEBOOK)


if __name__ == "__main__":
    main()
