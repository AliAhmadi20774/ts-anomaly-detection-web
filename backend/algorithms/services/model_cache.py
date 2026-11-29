"""Reuse loaded models inside one worker process, including concurrent callers."""

from collections.abc import Callable
from dataclasses import dataclass, field
import json
from threading import Lock

from algorithms.models import ModelVersion
from algorithms.runtimes.contracts import ModelRuntime
from algorithms.services.loading import load_model


@dataclass(slots=True)
class LoadedModel:
    runtime: ModelRuntime
    # A runtime may have mutable inference state. Share its weights, but do not
    # call that same runtime concurrently. Other analysis work remains parallel.
    inference_lock: Lock = field(default_factory=Lock)


class ModelCache:
    """Load each model metadata revision once and retain it until clear().

    The lock also protects first use: simultaneous requests cannot load duplicate
    copies. Metadata changes select a new entry. Model files must be immutable;
    replacing bytes at the same registered path requires explicit invalidation.
    Cache lifetime is process-local, never shared across Python processes.
    """

    def __init__(self):
        self._models: dict[str, LoadedModel] = {}
        self._lock = Lock()

    def get(
        self, version: ModelVersion, *, loader: Callable[[ModelVersion], ModelRuntime] | None = None,
    ) -> LoadedModel:
        weights = version.weights
        key = json.dumps({
            "id": str(version.pk), "algorithm": version.algorithm.key,
            "architecture": version.architecture_params, "input_spec": version.input_spec,
            "weights": None if weights is None else [str(weights.pk), weights.file.name, weights.size_bytes],
        }, sort_keys=True)
        with self._lock:
            if key not in self._models:
                # Failed loads are not cached, so storage can recover later.
                self._models[key] = LoadedModel((loader or load_model)(version))
            return self._models[key]

    def clear(self) -> None:
        """Release cached references; active analyses keep their own references."""
        with self._lock:
            self._models.clear()


model_cache = ModelCache()
