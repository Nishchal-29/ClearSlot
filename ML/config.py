"""Configuration and artifact I/O for the offline pipeline."""

from datetime import date, datetime
from io import BytesIO
import json
from pathlib import Path

import numpy as np
import pandas as pd

from ML.data import write_bytes


def load_config(path: str | Path) -> dict:
    import yaml

    path = Path(path)
    with path.open(encoding="utf-8") as source:
        settings = yaml.safe_load(source)
    if not isinstance(settings, dict):
        raise ValueError(f"Expected a YAML mapping in {path}")
    return settings


def serialize(value: object) -> str:
    def convert(item):
        if isinstance(item, (date, datetime)):
            return item.isoformat()
        if isinstance(item, np.generic):
            return item.item()
        raise TypeError(f"Cannot serialize {type(item).__name__}")

    return json.dumps(value, default=convert, indent=2, ensure_ascii=False, allow_nan=False)


def save_json(path: str | Path, value: object) -> None:
    write_bytes(path, (serialize(value) + "\n").encode())


def read_table(path: str | Path) -> pd.DataFrame:
    path = Path(path)
    if path.suffix.lower() == ".parquet":
        return pd.read_parquet(path)
    return pd.read_csv(path, dtype={"station_id": "string"})


def save_table(path: str | Path, frame: pd.DataFrame) -> None:
    path = Path(path)
    if path.suffix.lower() == ".parquet":
        buffer = BytesIO()
        frame.to_parquet(buffer, index=False)
        content = buffer.getvalue()
    else:
        content = frame.to_csv(index=False).encode()
    write_bytes(path, content)