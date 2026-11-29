"""Analyze stored test signals with a registered reconstruction model."""

from copy import deepcopy
from dataclasses import dataclass
from itertools import islice
import logging
import math
from typing import Literal
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.utils import timezone

from algorithms.loading import load_model
from algorithms.model_cache import LoadedModel, ModelCache, model_cache as shared_model_cache
from algorithms.models import AnalysisRun, SectionModelConfig, WindowResult
from algorithms.preprocessing import iter_preprocessed_windows
from algorithms.runtimes.contracts import ReconstructionRuntime
from devices.models import SignalTrace, TestRun


logger = logging.getLogger(__name__)


class AnalysisExecutionError(Exception):
    """Identify a persisted failed attempt while preserving its original cause."""

    def __init__(self, analysis_run_id: UUID):
        self.analysis_run_id = analysis_run_id
        super().__init__("Analysis execution failed.")


@dataclass(frozen=True, slots=True)
class WindowScore:
    """One window's MSE, decision and half-open original-sample bounds."""

    start_sample: int
    end_sample: int
    start_time_s: float
    end_time_s: float
    score: float
    status: Literal["normal", "anomaly"]


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    """CPU-native results and the execution options needed to interpret them."""

    test_run_id: UUID
    config_id: UUID
    section_id: UUID
    model_version_id: UUID
    features: tuple[str, ...]
    signal_ids: tuple[UUID, ...]
    source_sample_rate_hz: float
    stride: int
    batch_size: int
    inference_params: dict
    threshold: float
    windows: tuple[WindowScore, ...]


def _read_signals(test_run: TestRun, signal_ids: tuple[UUID, ...]) -> list[list[float]]:
    """Read explicitly bound signals in model feature order, independently of names."""
    traces = SignalTrace.objects.filter(
        test_run=test_run, signal_definition_id__in=signal_ids,
    ).values_list("signal_definition_id", "samples")
    signals = dict(traces)
    missing = [str(signal_id) for signal_id in signal_ids if signal_id not in signals]
    if missing:
        raise ValueError(f"Missing measured signal(s): {', '.join(missing)}.")
    columns = [signals[signal_id] for signal_id in signal_ids]
    if not columns[0] or any(len(column) != len(columns[0]) for column in columns):
        raise ValueError("Model input signals must be non-empty and have equal sample counts.")
    return columns


def _read_configuration(test_run_id, config_id):
    """Snapshot and validate metadata before loading weights or allocating GPU data.

    Under autocommit, locks last only for these reads. Locking the configuration
    also prevents new input bindings during the snapshot (through its FK).
    Call outside caller-owned transactions to release locks before inference.
    """
    with transaction.atomic():
        test_run = TestRun.objects.get(pk=test_run_id)
        config = SectionModelConfig.objects.select_related(
            "section", "model_version__algorithm", "model_version__weights",
        ).select_for_update(of=("self", "section", "model_version", "model_version__algorithm")).get(pk=config_id)
        config.section.full_clean()
        config.model_version.full_clean()
        config.full_clean()
        if test_run.test_id != config.section.test_id:
            raise ValidationError("The test run must belong to the section's test definition.")

        bindings = list(config.inputs.select_related("signal").select_for_update(of=("self", "signal")))
        features = config.model_version.input_spec["features"]
        by_feature = {}
        for binding in bindings:
            binding.config = config
            binding.full_clean()
            by_feature[binding.feature_name] = binding
        if set(by_feature) != set(features):
            raise ValidationError("Every model feature must have exactly one explicit signal binding.")
        ordered_bindings = tuple(by_feature[feature] for feature in features)
    return test_run, config, ordered_bindings


def analyze_test(test_run_id, config_id) -> AnalysisResult:
    """Analyze one stored section configuration against a matching test run.

    The database supplies section bounds, signal bindings, model, threshold,
    stride, batch size and algorithm-specific inference settings. There are no
    fallback thresholds or inferred input mappings. ModelVersion supplies the
    trained preprocessing and feature order. TestRun supplies the recorded rate.

    Bounds refer to original samples, while stride counts processed samples.
    One joint MSE per window is anomalous only when strictly above threshold.
    Results are returned without persistence; source data is never modified.
    The model loads once and batches follow its device and dtype automatically.
    Missing IDs raise DoesNotExist; invalid configurations raise ValidationError.
    """
    return _analyze_prepared(*_read_configuration(test_run_id, config_id))


def _analyze_prepared(test_run, config, bindings, *, model_cache: ModelCache | None = None) -> AnalysisResult:
    """Execute the already-read settings; do not re-read mutable configuration."""
    try:
        signal_ids = tuple(binding.signal_id for binding in bindings)
        columns = _read_signals(test_run, signal_ids)
        version = config.model_version
        features = version.input_spec["features"]
        start_sample, end_sample = config.section.start_sample, config.section.end_sample
        stride, batch_size = config.stride, config.batch_size
        threshold = config.threshold
        source_length = len(columns[0])
        if not start_sample < end_sample <= source_length:
            raise ValueError("The selected sample range must be inside the measured signals.")
        samples = zip(*(column[start_sample:end_sample] for column in columns), strict=True)
        windows = iter_preprocessed_windows(
            samples, preprocessing=version.preprocessing, input_spec=version.input_spec,
            stride=stride, offset=start_sample, source_sample_rate_hz=test_run.sample_rate_hz,
        )
        batch = list(islice(windows, batch_size))
        if not batch:
            raise ValueError("The selected sample range does not contain a complete model window.")

        loaded = model_cache.get(version, loader=load_model) if model_cache is not None else LoadedModel(load_model(version))
        runtime = loaded.runtime
        if not isinstance(runtime, ReconstructionRuntime):
            raise ValueError("This model runtime does not support reconstruction-based analysis.")
        results = []
        while batch:
            with loaded.inference_lock:
                prediction = runtime.predict(
                    [window.values for window in batch], **config.inference_params,
                )
                if "reconstruction_repeats" in config.inference_params and (
                    prediction.reconstruction_repeats != config.inference_params["reconstruction_repeats"]
                ):
                    raise ValueError("The runtime did not use the requested reconstruction repeat count.")
                scores = prediction.scores.detach().cpu().tolist()
                del prediction  # Release the GPU reconstruction before unlocking.
            if not isinstance(scores, list) or len(scores) != len(batch) or any(
                type(score) not in (int, float) or not math.isfinite(score) or score < 0 for score in scores
            ):
                raise ValueError("The model must return one finite, non-negative score per window.")
            for window, score in zip(batch, scores, strict=True):
                results.append(WindowScore(
                    start_sample=window.start, end_sample=window.end,
                    start_time_s=window.start / test_run.sample_rate_hz,
                    end_time_s=window.end / test_run.sample_rate_hz, score=float(score),
                    status="anomaly" if score > threshold else "normal",
                ))
            batch = list(islice(windows, batch_size))
        return AnalysisResult(
            test_run_id=test_run.pk, config_id=config.pk, section_id=config.section_id,
            model_version_id=version.pk, features=tuple(features), signal_ids=signal_ids,
            source_sample_rate_hz=test_run.sample_rate_hz, stride=stride, batch_size=batch_size,
            inference_params=dict(config.inference_params), threshold=threshold, windows=tuple(results),
        )
    except ValueError as error:
        raise ValidationError(str(error)) from error


def _settings_snapshot(config, bindings) -> dict:
    """Copy versioned metadata and ordered bindings, without copying signal data."""
    version = config.model_version
    section = config.section
    return deepcopy({
        "schema_version": 1,
        "config_name": config.name,
        "section": {
            "id": str(section.pk), "test_definition_id": str(section.test_id),
            "name": section.name, "start_sample": section.start_sample, "end_sample": section.end_sample,
        },
        "model": {
            "algorithm_key": version.algorithm.key, "version": version.version,
            "architecture_params": version.architecture_params,
            "input_spec": version.input_spec, "preprocessing": version.preprocessing,
            "weights": None if version.weights is None else {
                "id": str(version.weights_id), "file": version.weights.file.name,
                "size_bytes": version.weights.size_bytes,
            },
        },
        "inputs": [
            {"feature_name": binding.feature_name, "signal_id": str(binding.signal_id), "signal_name": binding.signal.name}
            for binding in bindings
        ],
        "stride": config.stride,
        "batch_size": config.batch_size,
        "inference_params": config.inference_params,
        "scoring": {"method": "mse", "aggregation": "joint", "threshold_comparison": "gt"},
    })


def run_analysis(test_run_id, config_id, *, model_cache: ModelCache = shared_model_cache, batch_task_id=None) -> AnalysisRun:
    """Execute and persist one analysis attempt using a single settings snapshot.

    Call under autocommit, outside request/caller-owned transactions. The running
    record commits before model execution. Successful windows and the succeeded
    state commit together; a failed attempt keeps no windows and raises
    AnalysisExecutionError with its ID and the original exception as __cause__.
    Invalid IDs/configuration create no attempt and keep their validation errors.

    Loaded weights are reused across calls in this process. Each analysis still
    reads and saves its own configuration, threshold, data and window results.

    Repeated calls create independent history. A process killed before completion
    can leave a running record; worker recovery is outside this synchronous step.
    """
    if not transaction.get_autocommit():
        raise RuntimeError("run_analysis must be called outside a database transaction.")
    test_run, config, bindings = _read_configuration(test_run_id, config_id)
    analysis = AnalysisRun(
        batch_task_id=batch_task_id,
        test_run=test_run, config=config, model_version=config.model_version,
        threshold=config.threshold, source_sample_rate_hz=test_run.sample_rate_hz,
        settings_snapshot=_settings_snapshot(config, bindings),
    )
    analysis.full_clean()
    analysis.save(force_insert=True)
    try:
        result = _analyze_prepared(test_run, config, bindings, model_cache=model_cache)
        with transaction.atomic():
            WindowResult.objects.bulk_create([
                WindowResult(
                    analysis_run=analysis, start_sample=window.start_sample, end_sample=window.end_sample,
                    score=window.score, status=window.status,
                )
                for window in result.windows
            ], batch_size=1000)
            analysis.status = AnalysisRun.Status.SUCCEEDED
            analysis.finished_at = timezone.now()
            analysis.save(update_fields=["status", "finished_at"])
    except Exception as error:
        analysis.status = AnalysisRun.Status.FAILED
        analysis.finished_at = timezone.now()
        message = "; ".join(error.messages) if isinstance(error, ValidationError) else str(error)
        analysis.error_message = message.strip()[:4000] or type(error).__name__
        try:
            analysis.save(update_fields=["status", "finished_at", "error_message"])
        except DatabaseError:
            # A database outage must not hide the original execution failure.
            logger.exception("Could not record failure for analysis %s.", analysis.pk)
        raise AnalysisExecutionError(analysis.pk) from error
    return analysis
