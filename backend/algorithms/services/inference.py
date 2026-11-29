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

from algorithms.models import AnalysisRun, SectionModelConfig, WindowResult
from algorithms.preprocessing.pipeline import iter_preprocessed_windows
from algorithms.runtimes.contracts import ReconstructionRuntime
from algorithms.services.loading import load_model
from algorithms.services.model_cache import LoadedModel, ModelCache, model_cache as shared_model_cache
from algorithms.services.signal_data import SignalData
from devices.models import TestRun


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
    critical_threshold: float
    windows: tuple[WindowScore, ...]


def _read_signals(test_run: TestRun, signal_ids: tuple[UUID, ...]) -> tuple[tuple[float, ...], ...]:
    """Read explicitly bound signals in model feature order, independently of names."""
    return SignalData.load({test_run.pk: set(signal_ids)}).read(test_run.pk, signal_ids)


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


def _analyze_prepared(
    test_run, config, bindings, *, model_cache: ModelCache | None = None, signal_data: SignalData | None = None,
    plot=None,
) -> AnalysisResult:
    """Execute the already-read settings; do not re-read mutable configuration."""
    try:
        signal_ids = tuple(binding.signal_id for binding in bindings)
        columns = signal_data.read(test_run.pk, signal_ids) if signal_data is not None else _read_signals(test_run, signal_ids)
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
                reconstructions = prediction.reconstruction.detach().cpu().tolist() if plot is not None else None
                del prediction  # Release the GPU reconstruction before unlocking.
            if not isinstance(scores, list) or len(scores) != len(batch) or any(
                type(score) not in (int, float) or not math.isfinite(score) or score < 0 for score in scores
            ):
                raise ValueError("The model must return one finite, non-negative score per window.")
            for index, (window, score) in enumerate(zip(batch, scores, strict=True)):
                if plot is not None:
                    plot.append(window.values, reconstructions[index])
                results.append(WindowScore(
                    start_sample=window.start, end_sample=window.end,
                    start_time_s=window.start / test_run.sample_rate_hz,
                    end_time_s=window.end / test_run.sample_rate_hz, score=float(score),
                    status="anomaly" if score > threshold else "normal",
                ))
            batch = list(islice(windows, batch_size))
        if plot is not None:
            plot.finish()
        return AnalysisResult(
            test_run_id=test_run.pk, config_id=config.pk, section_id=config.section_id,
            model_version_id=version.pk, features=tuple(features), signal_ids=signal_ids,
            source_sample_rate_hz=test_run.sample_rate_hz, stride=stride, batch_size=batch_size,
            inference_params=dict(config.inference_params), threshold=threshold,
            critical_threshold=config.critical_threshold, windows=tuple(results),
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


def run_analysis(
    test_run_id, config_id, *, model_cache: ModelCache = shared_model_cache, batch_task_id=None,
    signal_data: SignalData | None = None,
    generate_image: bool = False,
) -> AnalysisRun:
    """Execute and persist one analysis attempt using a single settings snapshot.

    Call under autocommit, outside request/caller-owned transactions. The running
    record commits before model execution. Successful windows and the succeeded
    state commit together; a failed attempt keeps no windows and raises
    AnalysisExecutionError with its ID and the original exception as __cause__.
    Invalid IDs/configuration create no attempt and keep their validation errors.

    Loaded weights are reused across calls in this process. Each analysis still
    reads and saves its own configuration, threshold and window results. A batch
    supplies one shared signal snapshot; standalone calls read current samples.

    Repeated calls create independent history. A process killed before completion
    can leave a running record; worker recovery is outside this synchronous step.
    """
    if not transaction.get_autocommit():
        raise RuntimeError("run_analysis must be called outside a database transaction.")
    test_run, config, bindings = _read_configuration(test_run_id, config_id)
    analysis = AnalysisRun(
        batch_task_id=batch_task_id,
        test_run=test_run, config=config, model_version=config.model_version,
        threshold=config.threshold, critical_threshold=config.critical_threshold,
        source_sample_rate_hz=test_run.sample_rate_hz,
        settings_snapshot=_settings_snapshot(config, bindings),
    )
    analysis.full_clean()
    analysis.save(force_insert=True)
    try:
        plot = None
        if generate_image:
            from algorithms.batch.images import ReconstructionPlot
            version = config.model_version
            rate = version.input_spec.get("sample_rate_hz") if any(
                step["type"] == "resample" for step in version.preprocessing["steps"]
            ) else test_run.sample_rate_hz
            plot = ReconstructionPlot(
                features=[binding.signal.name for binding in bindings],
                start_time=config.section.start_sample / test_run.sample_rate_hz,
                end_time=config.section.end_sample / test_run.sample_rate_hz,
                sample_rate_hz=rate, stride=config.stride,
            )
        result = _analyze_prepared(test_run, config, bindings, model_cache=model_cache, signal_data=signal_data, plot=plot)
        if plot is not None:
            from algorithms.batch.images import save_analysis_image
            try:
                task = analysis.batch_task if analysis.batch_task_id else None
                save_analysis_image(analysis, result, plot,
                                    serial_number=task.serial_number if task else test_run.device_run.serial_number,
                                    test_name=task.test_name if task else test_run.test.name)
            except Exception:
                logger.exception("Image generation failed for analysis %s; preserving scored results.", analysis.pk)
                analysis.image_error = True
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
            analysis.save(update_fields=["status", "finished_at", "image", "image_error"])
    except Exception as error:
        if analysis.image:
            try:
                analysis.image.delete(save=False)
            except Exception:
                logger.exception("Could not remove uncommitted image for analysis %s.", analysis.pk)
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
