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
from time import monotonic
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import DatabaseError, close_old_connections, connections, transaction
from django.utils import timezone

from algorithms.analysis_jobs.execution import PlannedAnalysisTask, execute_analysis_plan, plan_analysis
from algorithms.models import (
    AnalysisRun, AnalysisJobDeviceSelection, AnalysisJob, AnalysisJobTask, AnalysisJobTestSelection,
)
from devices.models import DeviceRun


logger = logging.getLogger(__name__)
_wake = Event()
_start_lock = Lock()
_thread = None


class AnalysisAlreadyRunning(Exception):
    def __init__(self, job_id):
        self.job_id = job_id
        super().__init__("An active analysis already includes one or more selected device runs.")


def create_batch_job(batch_id, test_ids, user, *, generate_images=False, generate_normal_images=False):
    device_run_ids = DeviceRun.objects.filter(batch_id=batch_id).order_by().values_list("pk", flat=True)
    return create_analysis_job(device_run_ids, test_ids, user, generate_images=generate_images,
                               generate_normal_images=generate_normal_images)


def create_analysis_job(device_run_ids, test_ids, user, *, generate_images=False, generate_normal_images=False):
    """Persist the whole plan before returning; no inference runs in this call."""
    device_run_ids = {UUID(str(device_run_id)) for device_run_id in device_run_ids}
    if not device_run_ids:
        raise ValidationError({"device_runs": "Select at least one recorded device."})
    if not test_ids:
        raise ValidationError({"tests": "Select at least one test."})
    with transaction.atomic():
        device_runs = list(DeviceRun.objects.select_for_update().filter(pk__in=device_run_ids).order_by("pk"))
        if len(device_runs) != len(device_run_ids):
            raise ValidationError({"device_runs": "Some selected device runs no longer exist."})
        active = AnalysisJobDeviceSelection.objects.filter(
            device_run_id__in=device_run_ids, job__status__in=["queued", "running"],
        ).order_by("job__created_at", "job_id").values_list("job_id", flat=True).first()
        if active is not None:
            raise AnalysisAlreadyRunning(active)
        plan, tests = plan_analysis(device_runs, test_ids, lock_definitions=True)
        job = AnalysisJob.objects.create(
            requested_by=user,
            generate_images=generate_images, generate_normal_images=generate_normal_images,
        )
        AnalysisJobDeviceSelection.objects.bulk_create([
            AnalysisJobDeviceSelection(job=job, device_run=device_run) for device_run in device_runs
        ], batch_size=1000)
        AnalysisJobTestSelection.objects.bulk_create([
            AnalysisJobTestSelection(job=job, test=test, test_name=test.name) for test in tests
        ], batch_size=1000)
        AnalysisJobTask.objects.bulk_create([
            AnalysisJobTask(
                job=job, position=index, device_run_id=item.device_run_id,
                test_id=item.test_id, test_run_id=item.test_run_id,
                config_id=item.config_id, status=item.status,
            ) for index, item in enumerate(plan)
        ], batch_size=1000)
        transaction.on_commit(_wake.set)
    return job


def _finish_abandoned_items(job_ids):
    """Reconcile committed analysis before marking the remaining work unknown."""
    unfinished = AnalysisJobTask.objects.filter(job_id__in=job_ids, status__in=["pending", "running"])
    unfinished.filter(analysis__status="succeeded").update(status="succeeded", error_message="")
    unfinished.filter(analysis__status="failed").update(status="failed", error_message="Analysis execution failed.")
    unfinished.update(status="interrupted", error_message="Execution was interrupted. Review saved results before running again.")
    AnalysisRun.objects.filter(job_task__job_id__in=job_ids, status="running").update(
        status="failed", finished_at=timezone.now(), error_message="Batch worker lease expired.",
    )


def interrupt_stale_jobs():
    """Resolve abandoned work conservatively; preserve committed analyses."""
    cutoff = timezone.now() - timedelta(seconds=getattr(settings, "ANALYSIS_BATCH_LEASE_SECONDS", 120))
    with transaction.atomic():
        jobs = list(AnalysisJob.objects.select_for_update(skip_locked=True).filter(
            status="running", heartbeat_at__lt=cutoff,
        ).values_list("pk", flat=True))
        if jobs:
            AnalysisJob.objects.filter(pk__in=jobs).update(status="interrupted", finished_at=timezone.now())
            _finish_abandoned_items(jobs)


def process_next_job() -> bool:
    """Claim and finish at most one queued job; also useful for integration tests."""
    interrupt_stale_jobs()
    with transaction.atomic():
        job = AnalysisJob.objects.select_for_update(skip_locked=True).filter(status="queued").order_by("created_at", "id").first()
        if job is None:
            return False
        workers = settings.ANALYSIS_BATCH_WORKERS
        if type(workers) is not int or workers < 1:
            raise ValueError("ANALYSIS_BATCH_WORKERS must be a positive integer.")
        job.status = "running"
        job.started_at = job.heartbeat_at = timezone.now()
        job.save(update_fields=["status", "started_at", "heartbeat_at"])
    running_job = AnalysisJob.objects.filter(pk=job.pk, status="running")
    cancel_event = Event()
    lease_seconds = getattr(settings, "ANALYSIS_BATCH_LEASE_SECONDS", 120)
    last_heartbeat = monotonic()
    try:
        items = [PlannedAnalysisTask(
            serial_number=item.device_run.serial_number, device_run_id=item.device_run_id, test_id=item.test_id,
            test_run_id=item.test_run_id, config_id=item.config_id, status=item.status, job_task_id=item.pk,
        ) for item in job.items.select_related("device_run").order_by("position")]

        def heartbeat(*_):
            nonlocal last_heartbeat
            if cancel_event.is_set():
                return
            try:
                updated = running_job.update(heartbeat_at=timezone.now())
            except DatabaseError:
                if monotonic() - last_heartbeat >= lease_seconds:
                    logger.warning("Batch analysis job %s lost database heartbeat past lease.", job.pk)
                    cancel_event.set()
                raise
            if not updated:
                logger.warning("Batch analysis job %s lost its running lease.", job.pk)
                cancel_event.set()
                return
            last_heartbeat = monotonic()

        def save_item(item):
            if cancel_event.is_set():
                return
            with transaction.atomic():
                # Lock the job first, like recovery and inference, so the lease
                # check cannot use an old snapshot while waiting on a task row.
                updated = running_job.select_for_update().exists() and AnalysisJobTask.objects.filter(
                    pk=item.job_task_id, job_id=job.pk,
                ).update(status=item.status, error_message=item.error_message)
            if not updated:
                logger.warning("Batch analysis job %s is no longer running while saving task %s.", job.pk, item.job_task_id)
                cancel_event.set()
                return
            heartbeat()

        execute_analysis_plan(
            items, max_workers=workers, on_progress=heartbeat,
            on_item_finished=save_item, generate_images=job.generate_images,
            generate_normal_images=job.generate_normal_images,
            cancel_event=cancel_event,
        )
        if cancel_event.is_set():
            close_old_connections()
            with transaction.atomic():
                if running_job.update(status="interrupted", finished_at=timezone.now()):
                    _finish_abandoned_items([job.pk])
        else:
            running_job.update(status="completed", finished_at=timezone.now(), heartbeat_at=timezone.now())
    except Exception:
        cancel_event.set()
        logger.exception("Batch analysis job %s failed.", job.pk)
        close_old_connections()
        with transaction.atomic():
            if running_job.update(status="failed", finished_at=timezone.now()):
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


def start_analysis_worker():
    """Start after Django application initialization, once per server process."""
    global _thread
    with _start_lock:
        if _thread is None or not _thread.is_alive():
            _thread = Thread(target=_worker_loop, name="batch-coordinator", daemon=True)
            _thread.start()
