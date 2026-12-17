"""Load a checksum-verified frozen artifact and reuse the offline inference code."""

from hashlib import sha256
from io import BytesIO
from importlib.metadata import version
import json
from pathlib import Path
import sys
from threading import Lock
from time import perf_counter
from typing import Protocol

from ML.dataset import distances_km
from ML.features import COORDINATES, HORIZONS, LOOKBACK, METEO_FEATURES
from ML.inference import predict_request
from ML.models import load_bundle

from .config import Settings


class ArtifactSource(Protocol):
    def read(self) -> tuple[bytes, dict, dict]: ...


class ArtifactError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class LocalArtifact:
    def __init__(self, path: Path):
        self.path = path

    def read(self) -> tuple[bytes, dict, dict]:
        schema = self.path.with_name("feature_schema.json")
        metadata = self.path.with_name("model_metadata.json")
        return (self.path.read_bytes(), json.loads(schema.read_text(encoding="utf-8")),
                json.loads(metadata.read_text(encoding="utf-8")))


class ModelService:
    def __init__(self, settings: Settings, source: ArtifactSource | None = None):
        started = perf_counter()
        payload, schema, metadata = (source or LocalArtifact(settings.model_path)).read()
        self.digest = sha256(payload).hexdigest()
        if self.digest != settings.artifact_sha256:
            raise ArtifactError("artifact_checksum_mismatch")
        self.bundle = load_bundle(BytesIO(payload))
        self.version = self.bundle["model_version"]
        self.horizons = [int(h) for h in HORIZONS]
        self.lookback = LOOKBACK
        self.rules = self.bundle["settings"]
        features = self.bundle["features"]
        if (self.version != settings.model_version or metadata["model_version"] != self.version
                or int(metadata["version"]) != self.bundle["version"]
                or schema["feature_order"] != features or set(features) & set(METEO_FEATURES + COORDINATES)
                or metadata["horizons"] != self.horizons):
            raise ArtifactError("artifact_metadata_mismatch")
        self.bundle["threads"] = 1
        self._lock = Lock()
        self.reference = list(self.bundle["stations"].values())
        self.initialization_ms = (perf_counter() - started) * 1000
        self.versions = {name: version(name) for name in ("scikit-learn", "pandas", "numpy", "joblib", "scipy")}
        self.versions["python"] = sys.version.split()[0]
        self.feature_schema_sha256 = sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()

    def applicable(self, latitude: float, longitude: float) -> tuple[str, float]:
        km = min(float(distances_km(latitude, longitude, row["latitude"], row["longitude"]))
                 for row in self.reference)
        if km <= self.rules["near_km"]:
            area = "in_domain"
        elif km <= self.rules["max_distance_km"]:
            area = "near_coverage"
        else:
            area = "outside_coverage"
        return area, round(km, 2)

    def predict(self, history: list[dict], issue, *, live: bool) -> dict:
        with self._lock:
            return predict_request({"history": history, "forecast_issue_at": issue.isoformat(), "live": live},
                                   self.bundle)["stations"][0]
