# Batch Execution & Reporting

Batch anomaly detection runs asynchronously using a **database-backed queue and in-process coordinator** (`batch-coordinator`). No external broker (such as Redis, RabbitMQ, or Celery) is required.

## Queue & Execution Lifecycle

```mermaid
sequenceDiagram
    actor User
    participant API as "DRF API (/api/analysis-jobs/)"
    participant DB as "PostgreSQL"
    participant Coord as "batch-coordinator Thread"
    participant Pool as "ThreadPoolExecutor (ANALYSIS_BATCH_WORKERS)"
    participant Cache as "Process ModelCache (per-model Lock)"

    User->>API: POST /api/analysis-jobs/ {batch, tests, generate_images, generate_normal_images}
    API->>DB: Lock DeviceRuns, check no active job, lock TestDefinitions, insert Job + Selections + Tasks
    API-->>User: 202 Accepted + Location header (wakes coordinator on commit)

    loop Every 5s or on commit wake
        Coord->>DB: interrupt_stale_jobs() (heartbeat older than lease)
        Coord->>DB: SELECT ... FOR UPDATE SKIP LOCKED (oldest queued job)
        Coord->>DB: Set status='running', started_at, heartbeat_at
        Coord->>Pool: Load union of required SignalTraces once (SignalData)
        loop Per configuration group (up to ANALYSIS_BATCH_WORKERS)
            Pool->>DB: Create AnalysisRun (status='running', settings_snapshot)
            Pool->>Cache: Load / reuse validated runtime
            Pool->>Pool: Preprocess & pack windows up to batch_size across serials
            Pool->>Cache: Acquire inference_lock -> model.predict()
            opt Diagnostic plot requested & matches image selection
                Pool->>Pool: Render Matplotlib PNG under _render_lock -> MEDIA_ROOT
            end
            Pool->>DB: Atomic insert WindowResults + mark AnalysisRun 'succeeded'
            Pool-->>Coord: Update AnalysisJobTask status + refresh heartbeat_at
        end
        Coord->>DB: Mark AnalysisJob 'completed'
    end
```

## Job Planning & Concurrency Rules

### 1. Atomic Plan Creation (`create_analysis_job`)
Implemented in [backend/algorithms/analysis_jobs/jobs.py](../../backend/algorithms/analysis_jobs/jobs.py) and [execution.py](../../backend/algorithms/analysis_jobs/execution.py):

- Locks target `DeviceRun` rows (`SELECT FOR UPDATE`) and verifies none of them are already targeted by a `queued` or `running` `AnalysisJob`. A conflict returns **HTTP `409`** with `{ "detail": "...", "job_id": "..." }`.
- Locks selected `TestDefinition` rows (`lock_definitions=True`) to serialize against section/config mutations (`lock_test` in [configuration_views.py](../../backend/algorithms/api/configuration_views.py)).
- Builds ordered `AnalysisJobTask` rows per `(serial_number, test, test_run, section, config)`:
  - If a serial has no `TestRun` for a selected test, records a `missing_test` task.
  - All repeated `TestRun` records are evaluated, not just the latest. They are ordered by `executed_at`, then ID. If the test has no `SectionModelConfig`, records one `unconfigured` task per run.
  - Otherwise creates one `pending` task per run and configuration, with configurations ordered by `section.position`, `config.name`, and `config.id`.
- Commits the entire plan before returning `202 Accepted` and triggers `_wake.set()` via `transaction.on_commit`.

### 2. Coordinator & Worker Threads
- **Startup:** Both [backend/config/asgi.py](../../backend/config/asgi.py) and [backend/config/wsgi.py](../../backend/config/wsgi.py) invoke `start_analysis_worker()`, launching a daemon thread (`batch-coordinator`) once per Python process.
- **Claiming:** `process_next_job()` uses `SELECT ... FOR UPDATE SKIP LOCKED` on the oldest `queued` `AnalysisJob`, so multiple backend processes can safely claim separate batch jobs concurrently without double execution.
- **Worker concurrency:** `ANALYSIS_BATCH_WORKERS` (read when a job starts; default `1`) bounds the `ThreadPoolExecutor` processing configuration groups (`config_id`).

### 3. Lease Heartbeat & Stale Job Recovery
- While waiting on signal loading or long model calls, `execute_analysis_plan()` emits progress heartbeats at least every **5 seconds**, updating `AnalysisJob.heartbeat_at`.
- Before claiming a new job, `interrupt_stale_jobs()` checks for `running` jobs whose `heartbeat_at` is older than `ANALYSIS_BATCH_LEASE_SECONDS` (default **120 seconds**).
- For expired or crashed jobs:
  - `AnalysisJob.status` becomes `interrupted`.
  - Any `pending`/`running` `AnalysisJobTask` whose linked `AnalysisRun` already committed as `succeeded` or `failed` is reconciled to match; remaining unfinished tasks become `interrupted`.
  - Any stranded `AnalysisRun` still marked `running` becomes `failed` (`"Batch worker lease expired."`).
  - Jobs are **never automatically replayed** because partial runs may already be committed. Operators inspect saved results and explicitly trigger a new job if needed.

## Cross-Serial Batching, Caching & Memory Safety

### Shared Signal Snapshot (`SignalData`)
Before executing section tasks, `_load_signal_data()` loads the union of required `(test_run_id, signal_definition_id)` traces in a single query (`SignalData.load()`). The immutable mapping is shared across worker threads and released as soon as the job finishes—never retained globally between jobs. Unselected tests/signals are never loaded, and missing or unequal-length signals fail only the affected task without padding.

### Process-Local `ModelCache`
Defined in [backend/algorithms/services/model_cache.py](../../backend/algorithms/services/model_cache.py):
- Cache key includes `version.pk`, `algorithm.key`, `architecture_params`, `input_spec`, and `weights` `(id, file.name, size_bytes)`.
- Synchronizes first load so duplicate copies are not allocated concurrently; failed loads are never cached.
- Each cached `LoadedModel` owns an `inference_lock` (`threading.Lock`) serializing `predict()` and GPU-to-CPU scalar/reconstruction extraction, while preprocessing and database persistence remain parallel across configuration groups.
- Cache is **process-local** and never shared across separate OS processes or containers. Replacing weights in place at the same path is not tracked—register a new `ModelVersion` or call `model_cache.clear()` in code.

### Cross-Serial Window Packing & Failure Isolation
Within a configuration group (`_execute_group`):
1. Windows are streamed lazily per `TestRun` and packed across multiple serials up to `SectionModelConfig.batch_size` (flush also occurs if model instance, `inference_params`, `batch_size`, or processed window shape differs).
2. A single `predict_windows()` call scores the mixed batch and routes scores (and optional reconstructions) back to each contributing `AnalysisRun` before applying that analysis's thresholds.
3. If a mixed call raises an error, `_score_chunks()` retries each contributing chunk individually (`len(chunks) == 1`) so one malformed serial never fails healthy serials in the same batch.

## Diagnostic Plots & On-Demand PDF Reports

### Optional Analysis PNGs (`images.py`)
- Controlled per job by `generate_images` (default `true` in API serializer) and `generate_normal_images` (default `false`).
- Reuses predictions from the original inference pass—never reloads weights or runs inference twice.
- `ReconstructionPlot` keeps bounded CPU display buckets (`1600` buckets per series retaining first, min, max, and last points) in **preprocessing/model space** (including any normalization). For overlapping windows (`stride < window_size`), it retains the first `stride` samples of each window and the full tail of the final window.
- Matplotlib (`FigureCanvasAgg`) renders under a module-level `_render_lock` (`300 DPI`, `12x6` inches), drawing yellow warning bands (`threshold < score <= critical_threshold`) and red critical bands (`score > critical_threshold`) plus sampled dashed window boundaries and score annotations.
- Images save to `MEDIA_ROOT/analysis-images/YYYY/MM/<analysis_id>.png`.
- If image rendering or saving fails, `AnalysisRun.image_error` is set to `True` and logged, while the scored `AnalysisRun` and `WindowResult` rows are preserved as `succeeded`.
- Only anomalous succeeded sections are surfaced in the **Images** column of the batch report UI (`GET /api/analysis-jobs/{id}/image/?analysis=<uuid>`). Normal PNGs, if requested, remain stored privately without cluttering the anomaly image list.

### Read-Only Report Queries & On-Demand PDF (`reports.py`, `pdf.py`)
- **Report endpoints never load weights or invoke PyTorch.**
- `GET /api/analysis-jobs/{id}/serials/` computes exact job-wide serial decisions (`anomaly`, `normal`, `unassessed`) and supports sorting by `serial`, `anomalous_sections`, or `severity` (test count).
- `needs_review` is a query filter selecting anomalous and unassessed rows, not a stored decision. In the UI, the active job progress still polls while running. The **Sections** list refreshes when visible as progress changes; the **Report** avoids refetching all serial rows on each poll. Click **Refresh report** while running to fetch a current snapshot; it also reloads on job completion.
- `GET /api/analysis-jobs/{id}/report/?device_run=<uuid>` combines saved `settings_snapshot` bounds/thresholds with downsampled original traces (`_signal_points`, capped at ~`12,000` points using min/max per bucket to preserve short spikes).
- `GET /api/analysis-jobs/{id}/pdf/?device_run=<uuid>` builds a landscape A4 PDF entirely **in memory** with ReportLab (embedding `DejaVuSans` bundled with Matplotlib for portable Unicode text), summarizing test tables, merged warning/critical intervals, and any available saved PNGs for anomalous sections. Missing images never block exporting numerical tables.
