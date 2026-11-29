"""Run a batch's stored measurements concurrently with shared model weights."""

from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
import logging
from typing import Literal
from uuid import UUID

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import close_old_connections, connections, transaction

from algorithms.models import BatchAnalysisTask, SectionModelConfig, SectionModelInput
from algorithms.services.inference import AnalysisExecutionError, run_analysis
from algorithms.services.model_cache import ModelCache, model_cache as shared_model_cache
from algorithms.services.signal_data import SignalData
from devices.models import DeviceRun, MeasurementBatch, TestDefinition, TestRun


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BatchAnalysisItem:
    """One section/configuration result, or an explicitly unassessed test."""

    serial_number: str
    device_run_id: UUID
    test_id: UUID
    test_run_id: UUID | None = None
    config_id: UUID | None = None
    analysis_run_id: UUID | None = None
    status: Literal["pending", "succeeded", "failed", "missing_test", "unconfigured"] = "pending"
    error_message: str = ""
    batch_task_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class BatchAnalysisResult:
    batch_id: UUID
    items: tuple[BatchAnalysisItem, ...]

    @property
    def succeeded(self) -> int:
        return sum(item.status == "succeeded" for item in self.items)

    @property
    def failed(self) -> int:
        return sum(item.status == "failed" for item in self.items)

    @property
    def skipped(self) -> int:
        return sum(item.status in ("missing_test", "unconfigured") for item in self.items)


def _plan(batch: MeasurementBatch, test_id: UUID | str | None) -> list[BatchAnalysisItem]:
    serials = list(DeviceRun.objects.filter(batch=batch).order_by("serial_number", "id"))
    device_types = {serial.device_type_id for serial in serials}
    definitions = TestDefinition.objects.filter(device_type_id__in=device_types).order_by("name", "id")
    if test_id is not None:
        selected = TestDefinition.objects.get(pk=test_id)
        if selected.device_type_id not in device_types:
            raise ValidationError("The selected test does not belong to a device type in this batch.")
        definitions = definitions.filter(pk=selected.pk)
    definitions = list(definitions)
    definition_ids = [test.pk for test in definitions]
    tests_by_device = defaultdict(list)
    for definition in definitions:
        tests_by_device[definition.device_type_id].append(definition.pk)

    runs = defaultdict(list)
    for serial_id, definition_id, run_id in TestRun.objects.filter(
        device_run__batch=batch, test_id__in=definition_ids,
    ).order_by("executed_at", "id").values_list("device_run_id", "test_id", "id"):
        runs[serial_id, definition_id].append(run_id)
    configs = defaultdict(list)
    for config_id, definition_id in SectionModelConfig.objects.filter(
        section__test_id__in=definition_ids,
    ).order_by("section__position", "name", "id").values_list("id", "section__test_id"):
        configs[definition_id].append(config_id)

    items = []
    for serial in serials:
        for definition_id in tests_by_device[serial.device_type_id]:
            item = BatchAnalysisItem(serial.serial_number, serial.pk, definition_id)
            test_runs = runs[serial.pk, definition_id]
            if not test_runs:
                items.append(replace(item, status="missing_test"))
            for run_id in test_runs:
                if not configs[definition_id]:
                    items.append(replace(item, test_run_id=run_id, status="unconfigured"))
                for config_id in configs[definition_id]:
                    items.append(replace(item, test_run_id=run_id, config_id=config_id))
    return items


def _load_signal_data(items: list[BatchAnalysisItem]) -> SignalData:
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


def _execute(item: BatchAnalysisItem, model_cache: ModelCache, signal_data: SignalData, generate_images: bool) -> BatchAnalysisItem:
    """Own thread-local DB connections; reuse the batch's measured samples."""
    try:
        close_old_connections()
        if item.batch_task_id is not None:
            claimed = BatchAnalysisTask.objects.filter(
                pk=item.batch_task_id, status="pending", job__status="running",
            ).update(status="running")
            if not claimed:
                return replace(item, status="failed", error_message="This batch task is no longer active.")
        analysis = run_analysis(
            item.test_run_id, item.config_id, model_cache=model_cache,
            batch_task_id=item.batch_task_id, signal_data=signal_data,
            generate_image=generate_images,
        )
        return replace(item, analysis_run_id=analysis.pk, status="succeeded")
    except AnalysisExecutionError as error:
        return replace(item, analysis_run_id=error.analysis_run_id, status="failed", error_message="Analysis execution failed.")
    except (ValidationError, ObjectDoesNotExist):
        return replace(item, status="failed", error_message="The selected test or configuration is unavailable or invalid.")
    except Exception:
        logger.exception("Batch analysis failed for test run %s and configuration %s.", item.test_run_id, item.config_id)
        return replace(item, status="failed", error_message="Analysis could not be started.")
    finally:
        connections.close_all()


def run_batch_analysis(
    batch_id: UUID | str, *, test_id: UUID | str | None = None, max_workers: int = 4,
    model_cache: ModelCache = shared_model_cache,
    on_progress: Callable[[int, int], None] | None = None,
    generate_images: bool = False,
) -> BatchAnalysisResult:
    """Analyze one test definition, or all tests, across every serial in a batch.

    Every named section configuration is included. Work and queued futures are
    bounded by max_workers. Required signals are read once before any section;
    workers share that immutable snapshot, overlapping preprocessing and result
    writes; each model's predict calls are synchronized and still process window
    batches on its selected device. Threads share one cache, without duplicating
    GPU models in separate processes. Python-only preprocessing is subject to
    the GIL; this executor does not promise parallel Python bytecode execution.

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
    items = _plan(batch, test_id)
    return execute_batch_plan(batch.pk, items, max_workers=max_workers, model_cache=model_cache,
                              on_progress=on_progress, generate_images=generate_images)


def execute_batch_plan(
    batch_id: UUID, items: list[BatchAnalysisItem], *, max_workers: int,
    model_cache: ModelCache = shared_model_cache,
    on_progress: Callable[[int, int], None] | None = None,
    on_item_finished: Callable[[BatchAnalysisItem], None] | None = None,
    generate_images: bool = False,
) -> BatchAnalysisResult:
    """Execute an already planned batch; persistence callbacks must succeed."""
    jobs = iter((index, item) for index, item in enumerate(items) if item.status == "pending")
    completed = sum(item.status != "pending" for item in items)

    def progress():
        if on_progress is not None:
            try:
                on_progress(completed, len(items))
            except Exception:
                logger.exception("Batch analysis progress callback failed.")

    progress()
    worker_count = min(max_workers, len(items) - completed)
    if worker_count == 0:
        return BatchAnalysisResult(batch_id, tuple(items))
    with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="batch-analysis") as executor:
        loading = executor.submit(_load_signal_data, items)
        while not wait([loading], timeout=5)[0]:
            progress()  # Loading large batches must also keep the job lease alive.
        signal_data = loading.result()
        pending = {}

        def submit_next():
            job = next(jobs, None)
            if job is not None:
                index, item = job
                pending[executor.submit(_execute, item, model_cache, signal_data, generate_images)] = index

        for _ in range(worker_count):
            submit_next()
        while pending:
            finished, _ = wait(pending, timeout=5, return_when=FIRST_COMPLETED)
            if not finished:
                progress()  # Keep a durable job's lease alive during long inference.
            for future in finished:
                index = pending.pop(future)
                items[index] = future.result()
                if on_item_finished is not None:
                    on_item_finished(items[index])
                completed += 1
                progress()
                submit_next()
    return BatchAnalysisResult(batch_id, tuple(items))
