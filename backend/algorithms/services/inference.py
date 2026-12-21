"""Analyze stored test signals with a registered reconstruction model."""

from copy import deepcopy
from dataclasses import dataclass, field
from itertools import islice
import logging
import math
from typing import TYPE_CHECKING, Literal
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.utils import timezone

from algorithms.analysis_jobs.labels import with_task_test_name
from algorithms.models import (
    AnalysisJob, AnalysisJobTask, AnalysisRun, SectionModelConfig, SectionModelInput, WindowResult,
)
from algorithms.preprocessing.pipeline import iter_preprocessed_windows
from algorithms.preprocessing.windowing import SampleWindow
from algorithms.runtimes.contracts import ReconstructionRuntime
from algorithms.services.loading import load_model
from algorithms.services.model_cache import LoadedModel, ModelCache, model_cache as shared_model_cache
from algorithms.services.signal_data import SignalData
from devices.models import TestRun

if TYPE_CHECKING:
    from algorithms.analysis_jobs.images import ReconstructionPlot


logger = logging.getLogger(__name__)


class AnalysisExecutionError(Exception):
    """Identify a persisted failed attempt while preserving its original cause."""

    def __init__(self, analysis_run_id: UUID):
        self.analysis_run_id = analysis_run_id
        super().__init__("Analysis execution failed.")


class AnalysisLeaseLostError(RuntimeError):
    """Raised when a batch job task or run is no longer active before commit."""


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
    return _analyze_prepared(PreparedSection(*_read_configuration(test_run_id, config_id)))


def _analyze_prepared(
    prepared: "PreparedSection", *, model_cache: ModelCache | None = None, signal_data: SignalData | None = None,
) -> AnalysisResult:
    """Execute the already-read settings; do not re-read mutable configuration."""
    try:
        config = prepared.config
        windows = prepared.iter_windows(signal_data)
        batch = list(islice(windows, config.batch_size))
        loaded = load_reconstruction_model(config.model_version, model_cache)
        while batch:
            scores, reconstructions = predict_windows(
                loaded, batch, config.inference_params, reconstruct=prepared.plot is not None,
            )
            prepared.record(batch, scores, reconstructions)
            batch = list(islice(windows, config.batch_size))
        return prepared.result()
    except ValueError as error:
        raise ValidationError(str(error)) from error


@dataclass(slots=True)
class PreparedSection:
    """The input snapshot and accumulated results for one analysis."""

    test_run: TestRun
    config: SectionModelConfig
    bindings: tuple[SectionModelInput, ...]
    plot: "ReconstructionPlot | None" = None
    scores: list[WindowScore] = field(default_factory=list)

    @property
    def signal_ids(self) -> tuple[UUID, ...]:
        return tuple(binding.signal_id for binding in self.bindings)

    def iter_windows(self, signal_data: SignalData | None):
        test_run, config = self.test_run, self.config
        if signal_data is None:
            columns = _read_signals(test_run, self.signal_ids)
        else:
            columns = signal_data.read(test_run.pk, self.signal_ids)
        start_sample, end_sample = config.section.start_sample, config.section.end_sample
        source_length = len(columns[0])
        if not start_sample < end_sample <= source_length:
            raise ValueError("The selected sample range must be inside the measured signals.")
        samples = zip(*(column[start_sample:end_sample] for column in columns), strict=True)
        windows = iter_preprocessed_windows(
            samples, preprocessing=config.model_version.preprocessing, input_spec=config.model_version.input_spec,
            stride=config.stride, offset=start_sample, source_sample_rate_hz=test_run.sample_rate_hz,
        )
        first = next(windows, None)
        if first is None:
            raise ValueError("The selected sample range does not contain a complete model window.")
        yield first
        yield from windows

    def enable_plot(self):
        from algorithms.analysis_jobs.images import ReconstructionPlot

        test_run, config = self.test_run, self.config
        version = config.model_version
        rate = version.input_spec.get("sample_rate_hz") if any(
            step["type"] == "resample" for step in version.preprocessing["steps"]
        ) else test_run.sample_rate_hz
        self.plot = ReconstructionPlot(
            features=[binding.signal.name for binding in self.bindings],
            start_time=config.section.start_sample / test_run.sample_rate_hz,
            end_time=config.section.end_sample / test_run.sample_rate_hz,
            sample_rate_hz=rate, stride=config.stride,
        )

    def record(self, windows: list[SampleWindow], scores: list[float], reconstructions):
        rate, threshold = self.test_run.sample_rate_hz, self.config.threshold
        for index, (window, score) in enumerate(zip(windows, scores, strict=True)):
            if self.plot is not None:
                self.plot.append(window.values, reconstructions[index])
            self.scores.append(WindowScore(
                start_sample=window.start, end_sample=window.end,
                start_time_s=window.start / rate,
                end_time_s=window.end / rate, score=float(score),
                status="anomaly" if score > threshold else "normal",
            ))

    def result(self) -> AnalysisResult:
        test_run, config = self.test_run, self.config
        if self.plot is not None:
            self.plot.finish()
        return AnalysisResult(
            test_run_id=test_run.pk, config_id=config.pk, section_id=config.section_id,
            model_version_id=config.model_version_id, features=tuple(config.model_version.input_spec["features"]),
            signal_ids=self.signal_ids, source_sample_rate_hz=test_run.sample_rate_hz,
            stride=config.stride, batch_size=config.batch_size, inference_params=dict(config.inference_params),
            threshold=config.threshold, critical_threshold=config.critical_threshold, windows=tuple(self.scores),
        )


def load_reconstruction_model(version, model_cache: ModelCache | None) -> LoadedModel:
    loaded = model_cache.get(version, loader=load_model) if model_cache is not None else LoadedModel(load_model(version))
    if not isinstance(loaded.runtime, ReconstructionRuntime):
        raise ValueError("This model runtime does not support reconstruction-based analysis.")
    return loaded


def predict_windows(loaded: LoadedModel, windows: list[SampleWindow], inference_params: dict, *, reconstruct: bool):
    """Score one bounded input group, returning its outputs in input order."""
    with loaded.inference_lock:
        prediction = loaded.runtime.predict([window.values for window in windows], **inference_params)
        repeats = inference_params.get("reconstruction_repeats")
        if repeats is not None and prediction.reconstruction_repeats != repeats:
            raise ValueError("The runtime did not use the requested reconstruction repeat count.")
        scores = prediction.scores.detach().cpu().tolist()
        reconstructions = prediction.reconstruction.detach().cpu().tolist() if reconstruct else None
        del prediction  # Release the GPU reconstruction before unlocking.
    if not isinstance(scores, list) or len(scores) != len(windows) or any(
        type(score) not in (int, float) or not math.isfinite(score) or score < 0 for score in scores
    ):
        raise ValueError("The model must return one finite, non-negative score per window.")
    if reconstruct and (not isinstance(reconstructions, list) or len(reconstructions) != len(windows)):
        raise ValueError("The model must return one reconstruction per window.")
    return scores, reconstructions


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
    test_run_id, config_id, *, model_cache: ModelCache = shared_model_cache, job_task_id=None,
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
    analysis, prepared = begin_analysis(test_run_id, config_id, job_task_id=job_task_id)
    try:
        if generate_image:
            prepared.enable_plot()
        result = _analyze_prepared(prepared, model_cache=model_cache, signal_data=signal_data)
        save_analysis_result(analysis, result, prepared.plot)
    except Exception as error:
        save_analysis_failure(analysis, error)
        raise AnalysisExecutionError(analysis.pk) from error
    return analysis


def _lock_active_job_task(job_task_id) -> None:
    """Lock job then task (matching interrupt_stale_jobs order) and require both running."""
    job_id = AnalysisJobTask.objects.filter(pk=job_task_id).values_list("job_id", flat=True).first()
    if job_id is None:
        raise AnalysisLeaseLostError("Batch worker lease expired.")
    if AnalysisJob.objects.select_for_update().filter(
        pk=job_id, status=AnalysisJob.Status.RUNNING,
    ).values_list("pk", flat=True).first() is None:
        raise AnalysisLeaseLostError("Batch worker lease expired.")
    if AnalysisJobTask.objects.select_for_update().filter(
        pk=job_task_id, status=AnalysisJobTask.Status.RUNNING,
    ).values_list("pk", flat=True).first() is None:
        raise AnalysisLeaseLostError("Batch worker lease expired.")


def begin_analysis(test_run_id, config_id, *, job_task_id=None) -> tuple[AnalysisRun, PreparedSection]:
    """Persist an attempt before any preprocessing or inference begins."""
    if not transaction.get_autocommit():
        raise RuntimeError("run_analysis must be called outside a database transaction.")
    test_run, config, bindings = _read_configuration(test_run_id, config_id)
    analysis = AnalysisRun(
        job_task_id=job_task_id,
        test_run=test_run, config=config, model_version=config.model_version,
        threshold=config.threshold, critical_threshold=config.critical_threshold,
        settings_snapshot=_settings_snapshot(config, bindings),
    )
    analysis.full_clean()
    if job_task_id is not None:
        with transaction.atomic():
            _lock_active_job_task(job_task_id)
            analysis.save(force_insert=True)
    else:
        analysis.save(force_insert=True)
    return analysis, PreparedSection(test_run, config, bindings)


def save_analysis_result(analysis: AnalysisRun, result: AnalysisResult, plot) -> None:
    """Commit the window rows and successful outcome together."""
    if analysis.job_task_id is not None and not AnalysisJobTask.objects.filter(
        pk=analysis.job_task_id, status=AnalysisJobTask.Status.RUNNING, job__status=AnalysisJob.Status.RUNNING,
    ).exists():
        raise AnalysisLeaseLostError("Batch worker lease expired.")
    if plot is not None:
        from algorithms.analysis_jobs.images import save_analysis_image

        try:
            task = (
                with_task_test_name(AnalysisJobTask.objects.select_related("device_run")).get(pk=analysis.job_task_id)
                if analysis.job_task_id else None
            )
            save_analysis_image(
                analysis, result, plot,
                serial_number=task.device_run.serial_number if task else analysis.test_run.device_run.serial_number,
                test_name=task.test_name if task else analysis.test_run.test.name,
            )
        except Exception:
            logger.exception("Image generation failed for analysis %s; preserving scored results.", analysis.pk)
            analysis.image_error = True
    try:
        with transaction.atomic():
            if analysis.job_task_id is not None:
                _lock_active_job_task(analysis.job_task_id)
            if AnalysisRun.objects.select_for_update().filter(
                pk=analysis.pk, status=AnalysisRun.Status.RUNNING,
            ).values_list("pk", flat=True).first() is None:
                raise AnalysisLeaseLostError("Analysis run is no longer active.")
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
    except AnalysisLeaseLostError:
        if analysis.image:
            try:
                analysis.image.delete(save=False)
            except Exception:
                logger.exception("Could not remove uncommitted image for analysis %s.", analysis.pk)
            analysis.image = ""
        raise


def save_analysis_failure(analysis: AnalysisRun, error: Exception) -> None:
    if analysis.image:
        try:
            analysis.image.delete(save=False)
        except Exception:
            logger.exception("Could not remove uncommitted image for analysis %s.", analysis.pk)
        analysis.image = ""
    if isinstance(error, AnalysisLeaseLostError):
        return
    analysis.status = AnalysisRun.Status.FAILED
    analysis.finished_at = timezone.now()
    message = "; ".join(error.messages) if isinstance(error, ValidationError) else str(error)
    analysis.error_message = message.strip()[:4000] or type(error).__name__
    try:
        with transaction.atomic():
            if analysis.job_task_id is not None:
                _lock_active_job_task(analysis.job_task_id)
            if AnalysisRun.objects.select_for_update().filter(
                pk=analysis.pk, status=AnalysisRun.Status.RUNNING,
            ).values_list("pk", flat=True).first() is None:
                return
            analysis.save(update_fields=["status", "finished_at", "error_message"])
    except AnalysisLeaseLostError:
        return
    except DatabaseError:
        # A database outage must not hide the original execution failure.
        logger.exception("Could not record failure for analysis %s.", analysis.pk)
