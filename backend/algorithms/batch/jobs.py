"""Database-backed batch queue with one coordinator per application process.

The coordinator shares the process's model cache with ordinary analysis. Its
bounded analysis threads perform the actual work. A database claim prevents two
application processes from executing the same request. Queued requests survive
restarts; abandoned running requests become interrupted and are never replayed
automatically, because some analyses may already have committed.
"""

from datetime import timedelta
import logging
from threading import Event, Lock, Thread
from uuid import uuid4

from django.conf import settings
from django.db import DatabaseError, close_old_connections, connections, transaction
from django.utils import timezone

from algorithms.batch.execution import BatchAnalysisItem, _plan, execute_batch_plan
from algorithms.models import AnalysisRun, BatchAnalysisRun, BatchAnalysisTask, BatchAnalysisTestSelection, SectionModelConfig
from devices.models import MeasurementBatch


logger = logging.getLogger(__name__)
_wake = Event()
_start_lock = Lock()
_thread = None


class BatchAlreadyRunning(Exception):
    def __init__(self, job_id):
        self.job_id = job_id
        super().__init__("This batch already has an active analysis.")


def create_batch_job(batch_id, test_ids, user, *, generate_images=False, generate_normal_images=False):
    """Persist the whole plan before returning; no inference runs in this call."""
    workers = getattr(settings, "ANALYSIS_BATCH_WORKERS", 4)
    if type(workers) is not int or workers < 1:
        raise ValueError("ANALYSIS_BATCH_WORKERS must be a positive integer.")
    with transaction.atomic():
        batch = MeasurementBatch.objects.select_for_update().get(pk=batch_id)
        active = BatchAnalysisRun.objects.filter(batch=batch, status__in=["queued", "running"]).first()
        if active is not None:
            raise BatchAlreadyRunning(active.pk)
        plan, tests = _plan(batch, test_ids, lock_definitions=True)
        test_names = {test.pk: test.name for test in tests}
        configs = SectionModelConfig.objects.select_related("section").in_bulk({item.config_id for item in plan if item.config_id})
        job = BatchAnalysisRun.objects.create(
            batch=batch, all_tests=test_ids is None, requested_by=user, max_workers=workers,
            generate_images=generate_images, generate_normal_images=generate_normal_images,
        )
        BatchAnalysisTestSelection.objects.bulk_create([
            BatchAnalysisTestSelection(job=job, test=test, test_name=test.name) for test in tests
        ], batch_size=1000)
        BatchAnalysisTask.objects.bulk_create([
            BatchAnalysisTask(
                job=job, position=index, device_run_id=item.device_run_id, serial_number=item.serial_number,
                test_id=item.test_id, test_name=test_names[item.test_id], test_run_id=item.test_run_id,
                config_id=item.config_id, status=item.status,
                section_name=configs[item.config_id].section.name if item.config_id else "",
                config_name=configs[item.config_id].name if item.config_id else "",
            ) for index, item in enumerate(plan)
        ], batch_size=1000)
        transaction.on_commit(_wake.set)
    return job


def _finish_abandoned_items(job_ids):
    """Reconcile committed analysis before marking the remaining work unknown."""
    unfinished = BatchAnalysisTask.objects.filter(job_id__in=job_ids, status__in=["pending", "running"])
    unfinished.filter(analysis__status="succeeded").update(status="succeeded", error_message="")
    unfinished.filter(analysis__status="failed").update(status="failed", error_message="Analysis execution failed.")
    unfinished.update(status="interrupted", error_message="Execution was interrupted. Review saved results before running again.")
    AnalysisRun.objects.filter(batch_task__job_id__in=job_ids, status="running").update(
        status="failed", finished_at=timezone.now(), error_message="Batch worker lease expired.",
    )


def interrupt_stale_jobs():
    """Resolve abandoned work conservatively; preserve committed analyses."""
    cutoff = timezone.now() - timedelta(seconds=getattr(settings, "ANALYSIS_BATCH_LEASE_SECONDS", 120))
    with transaction.atomic():
        jobs = list(BatchAnalysisRun.objects.select_for_update(skip_locked=True).filter(
            status="running", heartbeat_at__lt=cutoff,
        ).values_list("pk", flat=True))
        if jobs:
            BatchAnalysisRun.objects.filter(pk__in=jobs).update(status="interrupted", finished_at=timezone.now())
            _finish_abandoned_items(jobs)


def process_next_job() -> bool:
    """Claim and finish at most one queued job; also useful for integration tests."""
    interrupt_stale_jobs()
    with transaction.atomic():
        job = BatchAnalysisRun.objects.select_for_update(skip_locked=True).filter(status="queued").order_by("created_at", "id").first()
        if job is None:
            return False
        job.status = "running"
        job.started_at = job.heartbeat_at = timezone.now()
        job.run_token = uuid4()
        job.save(update_fields=["status", "started_at", "heartbeat_at", "run_token"])
    owned = BatchAnalysisRun.objects.filter(pk=job.pk, status="running", run_token=job.run_token)
    try:
        items = [BatchAnalysisItem(
            serial_number=item.serial_number, device_run_id=item.device_run_id, test_id=item.test_id,
            test_run_id=item.test_run_id, config_id=item.config_id, status=item.status, batch_task_id=item.pk,
        ) for item in job.items.order_by("position")]

        def heartbeat(*_):
            owned.update(heartbeat_at=timezone.now())

        def save_item(item):
            BatchAnalysisTask.objects.filter(
                pk=item.batch_task_id, job__status="running", job__run_token=job.run_token,
            ).update(status=item.status, error_message=item.error_message)
            heartbeat()

        execute_batch_plan(job.batch_id, items, max_workers=job.max_workers, on_progress=heartbeat,
                           on_item_finished=save_item, generate_images=job.generate_images,
                           generate_normal_images=job.generate_normal_images)
        owned.update(status="completed", finished_at=timezone.now(), heartbeat_at=timezone.now())
    except Exception:
        logger.exception("Batch analysis job %s failed.", job.pk)
        with transaction.atomic():
            if owned.update(status="failed", finished_at=timezone.now()):
                _finish_abandoned_items([job.pk])
    return True


def _worker_loop():
    unavailable = False
    while True:
        try:
            close_old_connections()
            if process_next_job():
                continue
            unavailable = False
        except DatabaseError:
            if not unavailable:
                logger.warning("Batch analysis queue is unavailable; the worker will retry.")
            unavailable = True
        except Exception:
            logger.exception("Batch analysis worker iteration failed.")
        finally:
            connections.close_all()
        _wake.wait(timeout=5)
        _wake.clear()


def start_batch_worker():
    """Start after Django application initialization, once per server process."""
    global _thread
    with _start_lock:
        if _thread is None or not _thread.is_alive():
            _thread = Thread(target=_worker_loop, name="batch-coordinator", daemon=True)
            _thread.start()
