"""Score windows from multiple serials with shared model weights."""

from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from itertools import chain, islice
import logging
from queue import Empty, SimpleQueue
from threading import Event
from typing import Literal
from uuid import UUID

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import close_old_connections, connections, transaction

from algorithms.models import AnalysisJob, AnalysisRun, AnalysisJobTask, SectionModelConfig, SectionModelInput
from algorithms.preprocessing.windowing import SampleWindow
from algorithms.services.inference import (
    AnalysisLeaseLostError, AnalysisResult, PreparedSection, begin_analysis, load_reconstruction_model,
    predict_windows, save_analysis_failure, save_analysis_result,
)
from algorithms.services.model_cache import ModelCache, model_cache as shared_model_cache
from algorithms.services.signal_data import SignalData
from devices.models import DeviceRun, MeasurementBatch, TestDefinition, TestRun


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PlannedAnalysisTask:
    """One section/configuration result, or an explicitly unassessed test."""

    serial_number: str
    device_run_id: UUID
    test_id: UUID
    test_run_id: UUID | None = None
    config_id: UUID | None = None
    analysis_run_id: UUID | None = None
    status: Literal["pending", "succeeded", "failed", "missing_test", "unconfigured"] = "pending"
    error_message: str = ""
    job_task_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class BatchAnalysisResult:
    batch_id: UUID
    items: tuple[PlannedAnalysisTask, ...]

    @property
    def succeeded(self) -> int:
        return sum(item.status == "succeeded" for item in self.items)

    @property
    def failed(self) -> int:
        return sum(item.status == "failed" for item in self.items)

    @property
    def skipped(self) -> int:
        return sum(item.status in ("missing_test", "unconfigured") for item in self.items)


def batch_test_definitions(batch):
    device_types = DeviceRun.objects.filter(batch=batch).order_by().values("device_type_id")
    return TestDefinition.objects.filter(device_type_id__in=device_types)


def plan_analysis(
    device_runs: list[DeviceRun], test_ids, *, lock_definitions=False,
) -> tuple[list[PlannedAnalysisTask], list[TestDefinition]]:
    definitions = TestDefinition.objects.filter(device_type_id__in={device.device_type_id for device in device_runs})
    if test_ids is not None:
        test_ids = {UUID(str(test_id)) for test_id in test_ids}
        if not test_ids:
            raise ValidationError("Select at least one test, or choose all tests.")
        definitions = definitions.filter(pk__in=test_ids)
    if lock_definitions:
        definitions = sorted(definitions.select_for_update().order_by("pk"), key=lambda test: (test.name, test.pk))
    else:
        definitions = list(definitions.order_by("name", "pk"))
    definition_ids = [test.pk for test in definitions]
    if test_ids is not None and test_ids != set(definition_ids):
        raise ValidationError("Each selected test must belong to a selected device type.")
    tests_by_device = defaultdict(list)
    for definition in definitions:
        tests_by_device[definition.device_type_id].append(definition.pk)

    runs = defaultdict(list)
    for serial_id, definition_id, run_id in TestRun.objects.filter(
        device_run_id__in=[device.pk for device in device_runs], test_id__in=definition_ids,
    ).order_by("executed_at", "id").values_list("device_run_id", "test_id", "id"):
        runs[serial_id, definition_id].append(run_id)
    configs = defaultdict(list)
    for config_id, definition_id in SectionModelConfig.objects.filter(
        section__test_id__in=definition_ids,
    ).order_by("section__position", "name", "id").values_list("id", "section__test_id"):
        configs[definition_id].append(config_id)

    items = []
    for serial in sorted(device_runs, key=lambda device: (device.serial_number, device.pk)):
        for definition_id in tests_by_device[serial.device_type_id]:
            item = PlannedAnalysisTask(serial.serial_number, serial.pk, definition_id)
            test_runs = runs[serial.pk, definition_id]
            if not test_runs:
                items.append(replace(item, status="missing_test"))
            for run_id in test_runs:
                if not configs[definition_id]:
                    items.append(replace(item, test_run_id=run_id, status="unconfigured"))
                for config_id in configs[definition_id]:
                    items.append(replace(item, test_run_id=run_id, config_id=config_id))
    return items, definitions


def _load_signal_data(items: list[PlannedAnalysisTask]) -> SignalData:
    """Snapshot the union of required inputs once, before processing sections."""
    try:
        close_old_connections()
        pending = [item for item in items if item.status == "pending"]
        inputs = defaultdict(set)
        for config_id, signal_id in SectionModelInput.objects.filter(
            config_id__in={item.config_id for item in pending},
        ).values_list("config_id", "signal_id"):
            inputs[config_id].add(signal_id)
        requirements = defaultdict(set)
        for item in pending:
            requirements[item.test_run_id].update(inputs[item.config_id])
        return SignalData.load(requirements)
    finally:
        connections.close_all()


@dataclass(frozen=True, slots=True)
class _ImageSelection:
    anomalous: bool
    normal: bool

    @property
    def enabled(self) -> bool:
        return self.anomalous or self.normal

    def includes(self, result: AnalysisResult) -> bool:
        if self.anomalous == self.normal:
            return self.enabled
        has_anomaly = any(window.status == "anomaly" for window in result.windows)
        return self.anomalous if has_anomaly else self.normal


@dataclass(slots=True)
class _SectionTask:
    index: int
    item: PlannedAnalysisTask
    analysis: AnalysisRun
    prepared: PreparedSection
    failed: bool = False

    def fail(self, error, report):
        self.failed = True
        save_analysis_failure(self.analysis, error)
        report(self.index, replace(
            self.item, analysis_run_id=self.analysis.pk, status="failed", error_message="Analysis execution failed.",
        ))

    def finish(self, report, images: _ImageSelection, cancel_event: Event | None = None):
        if cancel_event is not None and cancel_event.is_set():
            self.failed = True
            return
        try:
            result = self.prepared.result()
            plot = self.prepared.plot if images.includes(result) else None
            save_analysis_result(self.analysis, result, plot)
        except AnalysisLeaseLostError:
            self.failed = True
            if cancel_event is not None:
                cancel_event.set()
        except Exception as error:
            self.fail(error, report)
        else:
            report(self.index, replace(self.item, analysis_run_id=self.analysis.pk, status="succeeded"))


@dataclass(slots=True)
class _WindowChunk:
    task: _SectionTask
    windows: list[SampleWindow]
    is_last: bool


def _score_chunks(
    loaded, inference_params, chunks: list[_WindowChunk], images: _ImageSelection, report, cancel_event: Event,
):
    if cancel_event.is_set():
        return
    windows = [window for chunk in chunks for window in chunk.windows]
    try:
        scores, reconstructions = predict_windows(
            loaded, windows, inference_params, reconstruct=images.enabled,
        )
    except Exception as error:
        if cancel_event.is_set():
            return
        if len(chunks) == 1:
            chunks[0].task.fail(error, report)
            return
    else:
        if cancel_event.is_set():
            return
        start = 0
        for chunk in chunks:
            if cancel_event.is_set():
                return
            end = start + len(chunk.windows)
            try:
                chunk.task.prepared.record(
                    chunk.windows, scores[start:end], reconstructions[start:end] if reconstructions is not None else None,
                )
            except Exception as error:
                chunk.task.fail(error, report)
            else:
                if chunk.is_last:
                    chunk.task.finish(report, images, cancel_event)
            start = end
        return

    # Isolate failures before recording scores and release the failed call's traceback.
    for chunk in chunks:
        if cancel_event.is_set():
            return
        _score_chunks(loaded, inference_params, [chunk], images, report, cancel_event)


def _begin_task(index, item, report, cancel_event: Event) -> _SectionTask | None:
    if cancel_event.is_set():
        return None
    try:
        if item.job_task_id is not None:
            with transaction.atomic():
                # Lock only the job in the join, before attempting to lock its task.
                active = AnalysisJob.objects.select_for_update(of=("self",)).filter(
                    items__pk=item.job_task_id, status="running",
                ).exists()
                started = active and AnalysisJobTask.objects.filter(
                    pk=item.job_task_id, status="pending",
                ).update(status="running")
            if not started:
                cancel_event.set()
                return None
        analysis, prepared = begin_analysis(item.test_run_id, item.config_id, job_task_id=item.job_task_id)
        return _SectionTask(index, item, analysis, prepared)
    except AnalysisLeaseLostError:
        cancel_event.set()
    except (ValidationError, ObjectDoesNotExist):
        if not cancel_event.is_set():
            report(index, replace(item, status="failed", error_message="The selected test or configuration is unavailable or invalid."))
    except Exception:
        logger.exception("Batch analysis failed for test run %s and configuration %s.", item.test_run_id, item.config_id)
        if not cancel_event.is_set():
            report(index, replace(item, status="failed", error_message="Analysis could not be started."))
    return None


def _execute_group(
    group, model_cache: ModelCache, signal_data: SignalData, images: _ImageSelection, report, cancel_event: Event,
):
    """Fill model calls across serials, retaining at most one incomplete input group."""
    chunks: list[_WindowChunk] = []
    buffered_windows = 0
    buffered_model = None
    buffered_settings = None

    def flush():
        nonlocal buffered_windows
        if chunks and not cancel_event.is_set():
            inference_params = chunks[0].task.prepared.config.inference_params
            _score_chunks(buffered_model, inference_params, chunks, images, report, cancel_event)
        chunks.clear()
        buffered_windows = 0

    try:
        close_old_connections()
        for index, item in group:
            if cancel_event.is_set():
                chunks.clear()
                return
            task = _begin_task(index, item, report, cancel_event)
            if task is None:
                continue
            prepared = task.prepared
            config = prepared.config
            try:
                if images.enabled:
                    prepared.enable_plot()
                windows = prepared.iter_windows(signal_data)
                first = next(windows)
                windows = chain((first,), windows)
                loaded = load_reconstruction_model(config.model_version, model_cache)
                # Use the actual snapshots in case settings are edited mid-job.
                shape = (len(first.values), len(first.values[0]))
                settings = (config.inference_params, config.batch_size, shape)
                if loaded is not buffered_model or settings != buffered_settings:
                    flush()
                    buffered_model, buffered_settings = loaded, settings
                while not task.failed:
                    if cancel_event.is_set():
                        chunks.clear()
                        return
                    capacity = config.batch_size - buffered_windows
                    section_windows = list(islice(windows, capacity))
                    if not section_windows:
                        task.finish(report, images, cancel_event)
                        break
                    is_last = len(section_windows) < capacity
                    chunks.append(_WindowChunk(task, section_windows, is_last))
                    buffered_windows += len(section_windows)
                    if is_last:
                        break
                    flush()
            except Exception as error:
                if not cancel_event.is_set():
                    task.fail(error, report)
        if not cancel_event.is_set():
            flush()
        else:
            chunks.clear()
    finally:
        connections.close_all()


def run_batch_analysis(
    batch_id: UUID | str, *, test_id: UUID | str | None = None, max_workers: int = 4,
    model_cache: ModelCache = shared_model_cache,
    on_progress: Callable[[int, int], None] | None = None,
    generate_images: bool = False,
    generate_normal_images: bool = False,
) -> BatchAnalysisResult:
    """Analyze one test definition, or all tests, across every serial in a batch.

    Every named section configuration is included. Workers process configuration
    groups using shared signals and model weights. Each model call can contain
    windows from multiple serials in the same configuration group.

    Each successful/failed inference keeps the existing AnalysisRun history.
    Missing tests and unconfigured tests are explicit skips, never healthy results.
    Item order is stable even when jobs finish out of order. Progress callbacks
    run on the calling thread; callback failures are logged without stopping work.
    This is a blocking backend service, not a background job or an HTTP endpoint.
    """
    if type(max_workers) is not int or max_workers < 1:
        raise ValueError("max_workers must be a positive integer.")
    if not transaction.get_autocommit():
        raise RuntimeError("run_batch_analysis must be called outside a database transaction.")
    batch = MeasurementBatch.objects.get(pk=batch_id)
    items, _ = plan_analysis(list(batch.devices.all()), None if test_id is None else [test_id])
    results = execute_analysis_plan(items, max_workers=max_workers, model_cache=model_cache,
                                 on_progress=on_progress, generate_images=generate_images,
                                 generate_normal_images=generate_normal_images)
    return BatchAnalysisResult(batch.pk, results)


def execute_analysis_plan(
    items: list[PlannedAnalysisTask], *, max_workers: int,
    model_cache: ModelCache = shared_model_cache,
    on_progress: Callable[[int, int], None] | None = None,
    on_item_finished: Callable[[PlannedAnalysisTask], None] | None = None,
    generate_images: bool = False,
    generate_normal_images: bool = False,
    cancel_event: Event | None = None,
) -> tuple[PlannedAnalysisTask, ...]:
    """Execute an already planned batch; persistence callbacks must succeed."""
    external_cancel = cancel_event if cancel_event is not None else Event()
    worker_stop = Event()
    groups = defaultdict(list)
    completed = 0
    for index, item in enumerate(items):
        if item.status == "pending":
            groups[item.config_id].append((index, item))
        else:
            completed += 1
    total = len(items)

    def cancelled() -> bool:
        if external_cancel.is_set():
            worker_stop.set()
            return True
        return worker_stop.is_set()

    def progress():
        if on_progress is not None:
            try:
                on_progress(completed, total)
            except Exception:
                logger.exception("Batch analysis progress callback failed.")

    progress()
    if cancelled():
        return tuple(items)
    worker_count = min(max_workers, len(groups))
    if worker_count == 0:
        return tuple(items)
    images = _ImageSelection(anomalous=generate_images, normal=generate_normal_images)
    with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="batch-analysis") as executor:
        try:
            loading = executor.submit(_load_signal_data, items)
            while not wait([loading], timeout=5)[0]:
                if cancelled():
                    return tuple(items)
                progress()  # Loading large batches must also keep the job lease alive.
            if cancelled():
                return tuple(items)
            signal_data = loading.result()
            events = SimpleQueue()
            jobs = iter(groups.values())

            def submit_group(group):
                future = executor.submit(
                    _execute_group, group, model_cache, signal_data, images,
                    lambda index, item: events.put((index, item)), worker_stop,
                )
                future.add_done_callback(events.put)

            for group in islice(jobs, worker_count):
                submit_group(group)
            active_groups = worker_count
            while active_groups and not cancelled():
                try:
                    event = events.get(timeout=5)
                except Empty:
                    progress()  # Keep a durable job's lease alive during long inference.
                    continue
                if cancelled():
                    break
                if isinstance(event, Future):
                    event.result()
                    if cancelled():
                        break
                    group = next(jobs, None)
                    if group is None:
                        active_groups -= 1
                    else:
                        submit_group(group)
                    continue
                if cancelled():
                    break
                index, item = event
                items[index] = item
                if on_item_finished is not None:
                    on_item_finished(item)
                completed += 1
                progress()
        finally:
            if worker_stop.is_set() and cancel_event is not None:
                cancel_event.set()
            worker_stop.set()
    return tuple(items)
