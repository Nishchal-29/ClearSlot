"""Command entry points for configurable PM2.5 V2 workflows."""

import argparse
import logging
from pathlib import Path

from .config import load_config, read_table, save_json, serialize


def main(arguments=None) -> None:
    parser = argparse.ArgumentParser(prog="python -m clear_air")
    sub = parser.add_subparsers(dest="operation", required=True)
    for name, default in (("stations", "data"), ("prepare", "data"), ("train", "training"),
                          ("evaluate", "evaluation")):
        child = sub.add_parser(name)
        child.add_argument("--config", type=Path, default=Path(f"configs/{default}.yaml"))
    inference = sub.add_parser("infer")
    inference.add_argument("--v2", action="store_true", help=argparse.SUPPRESS)
    inference.add_argument("--config", type=Path, default=Path("configs/inference.yaml"))
    inference.add_argument("--model", type=Path)
    inference.add_argument("--history", type=Path, required=True)
    inference.add_argument("--stations", nargs="+")
    inference.add_argument("--as-of", required=True)
    inference.add_argument("--live", action="store_true")
    inference.add_argument("--output", type=Path)
    for name in ("export-demo", "notebooks"):
        child = sub.add_parser(name)
        child.add_argument("--artifact-dir", type=Path, default=Path("artifacts/north-india-2025-2026"))
        child.add_argument("--data-config", type=Path, default=Path("configs/data.yaml"))
        child.add_argument("--output", type=Path, default=Path("demo_assets" if name == "export-demo" else name))
    options = parser.parse_args(arguments)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if options.operation == "stations":
        from .dataset import discover

        config = load_config(options.config)
        catalogue = discover(config)
        columns = ["station_id", "station_name", "state_name", "city_name", "source", "latitude",
                   "longitude", "first_seen", "last_seen", "parameters"]
        print(catalogue.loc[catalogue.state_name.isin(config["states"]), columns].to_csv(index=False), end="")
    elif options.operation == "prepare":
        from .dataset import prepare

        config = load_config(options.config)
        print(f"Wrote {len(prepare(config)):,} station-hours to {config['output']}")
    elif options.operation == "train":
        from .training import train

        config = load_config(options.config)
        manifest = train(config)
        print(f"Wrote {manifest['model_version']} artifacts to {config['output']}")
    elif options.operation == "evaluate":
        from .evaluation import evaluate_saved

        config = load_config(options.config)
        print(f"Evaluated {len(evaluate_saved(config)['temporal'])} forecasting horizons")
    elif options.operation == "infer":
        from .inference import predict
        from .models import load_bundle

        config = load_config(options.config)
        bundle = load_bundle(options.model or config["model"])
        bundle["threads"] = int(config["threads"])
        reply = predict(read_table(options.history), bundle, options.as_of, options.stations, live=options.live)
        if options.output:
            save_json(options.output, reply)
        else:
            print(serialize(reply))
    elif options.operation == "export-demo":
        from .analytics import export_demo

        export_demo(load_config(options.data_config), options.artifact_dir, options.output)
    else:
        from .notebooks import execute_notebooks

        execute_notebooks(options.output, options.artifact_dir, options.data_config)