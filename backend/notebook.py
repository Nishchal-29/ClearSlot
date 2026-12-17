"""Create and execute the Phase 2 online serving notebook."""

import asyncio
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from ML.config import save_json


CELLS = [
    ("markdown", """# Clear Air Window online inference

This notebook opens the same SQLite and FastAPI services used by the online CLI. It uses real, cached OpenAQ observations and explicitly replays an archived issue time. A live request would enforce the original availability cutoff."""),
    ("markdown", "## 1. Initialize the service"),
    ("code", """from pathlib import Path
import json, os, sys
ROOT = next(path for path in [Path.cwd(), *Path.cwd().parents] if (path / 'configs').is_dir())
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
import pandas as pd
import httpx
import plotly.graph_objects as go
import plotly.express as px
from IPython.display import display, Markdown
from backend.app import build_services, create_app
from backend.config import load_settings
from backend.model import ModelService
from backend.schemas import utc
from backend.storage import SQLite
cfg = load_settings()
cfg = cfg.model_copy(update={'sqlite_path': cfg.sqlite_path.with_name('validation.db'), 'environment': 'local'})
assets = cfg.assets_path / 'online_inference'
def read(path): return json.loads(Path(path).read_text(encoding='utf-8'))
metrics = read(ROOT / 'reports' / 'online_inference_metrics.json')
model = ModelService(cfg)
repo = SQLite(cfg.sqlite_path)
app = create_app(cfg, service_factory=lambda settings: build_services(settings, model=model))
display(pd.DataFrame([{'model': model.version, 'horizons': model.horizons, 'hourly_slots': model.lookback,
                       'repository_ready': repo.ping(), 'live_status': metrics['live_status']}]))"""),
    ("markdown", """## 2. Inspect the station registry

The live nearby endpoint discovers new stations from OpenAQ. This notebook uses the registry built from public archive metadata because authenticated live access was unavailable during validation. Points include the frozen model's geographical applicability and whether the source identity matched a training station."""),
    ("code", """rows = read(assets / 'data_quality.json')['stations']
stations = pd.DataFrame(row for row in rows if not row['station_id'].startswith('scenario:'))
display(stations[['station_id', 'name', 'sensors', 'seen_during_training', 'geographical_applicability']])
map_figure = px.scatter_map(stations, lat='latitude', lon='longitude', hover_name='name',
                            color='seen_during_training', hover_data=['geographical_applicability'],
                            zoom=3, map_style='open-street-map', title='Archive replay stations')
map_figure.show(renderer='plotly_mimetype')
(assets/'stations_map.plotly.json').write_text(map_figure.to_json(), encoding='utf-8')"""),
    ("markdown", "## 3. Read the hourly station history"),
    ("code", """observations = pd.DataFrame(read(assets / 'observations.json'))
observations['observed_at'] = pd.to_datetime(observations.observed_at,utc=True)
issue = pd.Timestamp(metrics['issue_at'])
station_id = stations.iloc[0].station_id
subset = observations.loc[observations.station_id.eq(station_id)]
grid = pd.date_range(issue - pd.Timedelta(hours=71), issue, freq='h')
display(subset.groupby('pollutant').observed_at.agg(['count','min','max']))
series = subset.pivot(index='observed_at', columns='pollutant', values='value').reindex(grid)
display(series.tail(8))"""),
    ("markdown", "## 4. Call the replay API"),
    ("code", """async with app.router.lifespan_context(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://local') as client:
        ready = (await client.get('/ready')).json()
        response = await client.post('/api/v1/forecasts/replay', json={
            'station_ids': [row['station_id'] for row in rows], 'issue_at': issue.isoformat()
        })
        response.raise_for_status()
        replies = response.json()
display(ready)
chosen = next(row['forecast'] for row in replies if row['forecast']['station_id'] == station_id)
display(pd.DataFrame(chosen['forecasts']))
display(chosen['data_quality'])"""),
    ("markdown", "## 5. Inspect observational gaps and forecast uncertainty"),
    ("code", """frame = pd.DataFrame(chosen['forecasts'])
figure = go.Figure()
figure.add_scatter(x=grid, y=series.pm25, mode='lines+markers', name='Observed PM2.5', connectgaps=False)
if 'pm10' in series:
    figure.add_scatter(x=grid, y=series.pm10, mode='lines', name='Observed PM10', visible='legendonly')
missing = grid[series.pm25.isna()]
figure.add_scatter(x=missing, y=[0]*len(missing), mode='markers', name='Missing PM2.5 slot',
                   marker={'symbol':'x','color':'#a34234'})
if len(frame):
    figure.add_scatter(x=frame.valid_at, y=frame.q90, line={'width':0}, showlegend=False)
    figure.add_scatter(x=frame.valid_at, y=frame.q10, fill='tonexty', name='Q10–Q90', line={'width':0})
    figure.add_scatter(x=frame.valid_at, y=frame.q50, mode='lines+markers', name='Q50')
figure.add_shape(type='line',x0=issue.isoformat(),x1=issue.isoformat(),y0=0,y1=1,yref='paper',
                 line={'color':'#555','dash':'dot'})
figure.update_layout(template='plotly_white', title=f"{station_id} | archived issue | age {chosen['data_quality']['observation_age_hours']}h",
                     yaxis_title='Concentration (µg/m³)', xaxis_title='UTC')
figure.show(renderer='plotly_mimetype')
(assets/'forecast_timeline.plotly.json').write_text(figure.to_json(), encoding='utf-8')"""),
    ("markdown", "## 6. Station transfer and 7. Reporting delays"),
    ("code", """outcomes = pd.DataFrame([{
    'station_id': row['forecast']['station_id'], 'seen': row['forecast']['seen_during_training'],
    'status': row['forecast']['status'], 'leads': len(row['forecast']['forecasts']),
    **row['forecast']['data_quality'],
} for row in replies])
display(outcomes[['station_id','seen','status','leads','observation_age_hours','geographical_applicability']])"""),
    ("markdown", """Successful inference at an unseen station verifies that the model accepts its input. Separate holdout tests characterize accuracy. The scenario rows mask real archived inputs to simulate delay or inadequate history."""),
    ("markdown", "## 8. Operational measurements and 9. API responses"),
    ("code", """display(pd.DataFrame(metrics['benchmark']))
display(pd.DataFrame(metrics['ingestion'])[['station_id','observations','inserted','duplicates']])
display({name:metrics[name] for name in ['artifact_load_ms','api_replay_ms','api_observation_history_ms',
                                      'resident_memory_mib','provider_requests']})
display({'method':'POST','path':'/api/v1/forecasts/replay',
         'json':{'station_ids':[station_id],'issue_at':issue.isoformat()}})
display(next(row for row in replies if row['forecast']['station_id']==station_id))"""),
    ("markdown", """Authenticated API latency is pending credentialed validation. Archive timestamps identify observed periods. The actual load time is retained separately in SQLite for availability checks."""),
]


def execute(path=Path("notebooks/10_online_inference_pipeline.ipynb")):
    import nbformat as nbf
    from jupyter_client import AsyncKernelManager
    from jupyter_client.kernelspec import KernelSpecManager
    from nbclient import NotebookClient

    notebook = nbf.v4.new_notebook(cells=[(nbf.v4.new_code_cell if kind == "code"
                                           else nbf.v4.new_markdown_cell)(content) for kind, content in CELLS])
    notebook.metadata.kernelspec = {"name": "python3", "display_name": "Python 3", "language": "python"}
    with TemporaryDirectory() as directory:
        spec = Path(directory)
        save_json(spec / "clear-air-online" / "kernel.json", {
            "argv": [sys.executable, "-m", "ipykernel_launcher", "-f", "{connection_file}"],
            "display_name": "Clear Air Online", "language": "python",
            "env": {"IPYTHONDIR": str(spec / "ipython")},
        })
        manager = AsyncKernelManager(kernel_name="clear-air-online",
                                     kernel_spec_manager=KernelSpecManager(kernel_dirs=[directory]))
        client = NotebookClient(notebook, km=manager, timeout=180,
                                resources={"metadata": {"path": str(Path.cwd())}})
        loop = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        asyncio.run(client.async_execute(cleanup_kc=True), loop_factory=loop)
        nbf.write(notebook, path)
    print(f"Executed {path}")


if __name__ == "__main__":
    execute()
