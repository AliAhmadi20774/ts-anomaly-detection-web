"""Build interactive reports from saved results without running models again."""

from collections import defaultdict
import math
from uuid import UUID

from django.db.models import Case, CharField, Count, Exists, F, Func, OuterRef, Subquery, Value, When

from algorithms.analysis_jobs.labels import task_section_name, with_task_labels
from algorithms.models import WindowResult
from algorithms.services.signal_data import SignalData
from devices.models import DeviceRun, SignalTrace


def report_serials(job, *, sort="serial"):
    """A serial is normal only when every planned analysis has scored windows."""
    tasks = job.items.filter(device_run_id=OuterRef("pk"))
    unassessed = tasks.annotate(
        has_windows=Exists(WindowResult.objects.filter(analysis_run__job_task_id=OuterRef("pk"))),
    ).exclude(status="succeeded", has_windows=True)
    anomalous = tasks.filter(status="succeeded", analysis__windows__status="anomaly")
    serials = DeviceRun.objects.filter(pk__in=job.items.values("device_run_id")).annotate(
        has_anomaly=Exists(anomalous),
        has_unassessed=Exists(unassessed),
    ).annotate(decision=Case(
        When(has_anomaly=True, then=Value("anomaly")),
        When(has_unassessed=True, then=Value("unassessed")),
        default=Value("normal"), output_field=CharField(),
    ))
    serial_order = ("serial_number", "id")
    if sort not in ("anomalous_sections", "severity"):
        return serials.order_by(*serial_order)

    # Use saved labels so two model configurations or repeated runs of the
    # same section count once, while identically named sections in two tests
    # remain distinct.
    identity = Func("test_id", task_section_name(), function="ROW") if sort == "anomalous_sections" else F("test_id")
    totals = anomalous.order_by().values("device_run_id").annotate(
        total=Count(identity, distinct=True),
    ).values("total")
    return serials.alias(anomaly_sort_count=Subquery(totals[:1])).order_by(
        F("anomaly_sort_count").desc(nulls_last=True), *serial_order,
    )


def serial_summaries(job, serials):
    """Provide legacy dashboard coverage and per-test highlights for this page."""
    serials = list(serials)
    by_serial = defaultdict(dict)
    images = defaultdict(list)
    image_failures = defaultdict(int)
    tasks = with_task_labels(job.items.filter(device_run_id__in=[serial.pk for serial in serials])).annotate(
        has_windows=Exists(WindowResult.objects.filter(analysis_run__job_task_id=OuterRef("pk"))),
        has_anomaly=Exists(WindowResult.objects.filter(analysis_run__job_task_id=OuterRef("pk"), status="anomaly")),
    ).values("device_run_id", "test_id", "test_name", "section_name", "config_name", "config_id", "status", "has_windows", "has_anomaly",
             "analysis__id", "analysis__image", "analysis__image_error")
    for task in tasks:
        # Like the legacy dashboard, list images only for anomalous sections.
        if task["status"] == "succeeded" and task["has_anomaly"] and task["analysis__image"]:
            images[task["device_run_id"]].append({
                "analysis_id": str(task["analysis__id"]), "test_name": task["test_name"],
                "section_name": task["section_name"], "config_name": task["config_name"],
            })
        if task["has_anomaly"] and task["analysis__image_error"]:
            image_failures[task["device_run_id"]] += 1
        test = by_serial[task["device_run_id"]].setdefault(task["test_id"], {
            "id": str(task["test_id"]), "name": task["test_name"], "total_sections": 0,
            "anomalous_sections": 0, "sections_with_anomaly": [], "status": "normal", "evaluated": True,
            "section_names": set(),
        })
        assessed = task["status"] == "succeeded" and task["has_windows"]
        test["evaluated"] = test["evaluated"] and assessed
        if task["config_id"] is not None:
            test["section_names"].add(task["section_name"])
        if assessed and task["has_anomaly"]:
            if task["section_name"] not in test["sections_with_anomaly"]:
                test["sections_with_anomaly"].append(task["section_name"])
        elif not assessed:
            test["status"] = task["status"]
    output = []
    for serial in serials:
        tests = list(by_serial[serial.pk].values())
        for test in tests:
            test["total_sections"] = len(test.pop("section_names"))
            test["anomalous_sections"] = len(test["sections_with_anomaly"])
            if test["anomalous_sections"]:
                test["status"] = "anomaly"
        output.append({
            "id": str(serial.pk), "serial_number": serial.serial_number, "decision": serial.decision,
            "has_unassessed": serial.has_unassessed, "test_count": len(tests),
            "evaluated_tests": sum(test["evaluated"] for test in tests), "tests": tests,
            "images": images[serial.pk], "image_failures": image_failures[serial.pk],
            "images_requested": job.generate_images or job.generate_normal_images,
        })
    return output


def _signal_points(samples, rate, limit=12000):
    """Keep bucket minima/maxima and source times so short peaks remain visible."""
    stride = max(1, math.ceil(len(samples) / (limit // 2)))
    indices = {0, len(samples) - 1} if samples else set()
    for start in range(0, len(samples), stride):
        bucket = range(start, min(start + stride, len(samples)))
        indices.add(min(bucket, key=samples.__getitem__))
        indices.add(max(bucket, key=samples.__getitem__))
    return [[index / rate, samples[index]] for index in sorted(indices)]


def _append_range(ranges, start, end):
    if ranges and start <= ranges[-1][1]:
        ranges[-1][1] = max(ranges[-1][1], end)
    else:
        ranges.append([start, end])


def section_report(task):
    analysis = getattr(task, "analysis", None)
    result = {
        "id": str(task.pk), "analysis_id": str(analysis.pk) if analysis else None,
        "name": task.section_name, "config_name": task.config_name, "status": task.status,
        "threshold": analysis.threshold if analysis else None,
        "critical_threshold": analysis.critical_threshold if analysis else None,
        "start_time_s": None, "end_time_s": None, "model": None,
        "window_count": 0, "anomaly_count": 0, "max_score": None,
        "anomaly_ranges": [], "warning_ranges": [],
        "critical_ranges": [] if analysis and analysis.critical_threshold is not None else None,
        "decision": "unassessed",
    }
    if analysis is None:
        return result
    settings = analysis.settings_snapshot
    section = settings["section"]
    rate = analysis.test_run.sample_rate_hz
    result.update(
        start_time_s=section["start_sample"] / rate, end_time_s=section["end_sample"] / rate,
        model={key: settings["model"][key] for key in ("algorithm_key", "version")},
    )
    if task.status != "succeeded" or analysis.status != "succeeded":
        return result
    windows = analysis.windows.order_by("start_sample", "end_sample")
    rows = windows.values_list("start_sample", "end_sample", "score", "status").iterator(chunk_size=2000)
    ranges = result["anomaly_ranges"]
    for start, end, score, status in rows:
        result["window_count"] += 1
        result["max_score"] = score if result["max_score"] is None else max(result["max_score"], score)
        if status == "anomaly":
            result["anomaly_count"] += 1
            start, end = start / rate, end / rate
            _append_range(ranges, start, end)
            if analysis.critical_threshold is not None:
                severity = "critical_ranges" if score > analysis.critical_threshold else "warning_ranges"
                _append_range(result[severity], start, end)
    if result["window_count"]:
        result["decision"] = "anomaly" if result["anomaly_count"] else "normal"
    return result


def serial_report_tasks(job, device_run_id):
    return with_task_labels(job.items.filter(device_run_id=device_run_id)).select_related(
        "analysis__test_run", "device_run__device_type",
    ).order_by("position")


def serial_report(job, device_run_id):
    """Return one serial's original signals and all saved section decisions.

    Bindings, bounds and thresholds come from analysis snapshots; sample rates
    come from the recorded test runs.
    Raw samples come from measurements. No model is invoked, and no checkpoint
    paths or internal failure diagnostics are exposed.
    """
    tasks = list(serial_report_tasks(job, device_run_id))
    if not tasks:
        return None
    groups = {}
    requirements = defaultdict(set)
    for task in tasks:
        key = task.test_run_id, task.test_id
        group = groups.setdefault(key, {
            "test_id": str(task.test_id),
            "test_run": str(task.test_run_id) if task.test_run_id else None,
            "test_name": task.test_name, "sample_rate_hz": None, "signals": {}, "sections": [],
        })
        group["sections"].append(section_report(task))
        analysis = getattr(task, "analysis", None)
        if analysis is not None:
            group["sample_rate_hz"] = analysis.test_run.sample_rate_hz
            for binding in analysis.settings_snapshot["inputs"]:
                signal_id = UUID(binding["signal_id"])
                requirements[task.test_run_id].add(signal_id)
                group["signals"][signal_id] = binding["signal_name"]
    data = SignalData.load(requirements)
    trace_ids = {
        (run_id, signal_id): str(trace_id)
        for run_id, signal_id, trace_id in SignalTrace.objects.filter(
            test_run_id__in=requirements,
            signal_definition_id__in={signal_id for ids in requirements.values() for signal_id in ids},
        ).values_list("test_run_id", "signal_definition_id", "id")
    }
    for (run_id, _), group in groups.items():
        signals = []
        for signal_id, name in group["signals"].items():
            samples = data.traces.get((run_id, signal_id), ())
            valid = bool(samples) and all(math.isfinite(value) for value in samples)
            signals.append({
                "id": str(signal_id), "trace_id": trace_ids.get((run_id, signal_id)),
                "name": name, "sample_count": len(samples),
                "points": _signal_points(samples, group["sample_rate_hz"]) if valid else [],
                "error_message": "" if valid else "Measured signal is missing, empty or contains invalid samples.",
            })
        group["signals"] = signals
    return {"device_run": str(device_run_id), "serial_number": tasks[0].serial_number,
            "device_type_name": tasks[0].device_run.device_type.name, "tests": list(groups.values())}
