# Agent Walkthrough and Source Map

This is the short reading path for a coding agent or an engineer arriving without context. Use the linked files for the exact contract; this guide explains what connects to what and which behavior must stay intact. Start from the [repository README](../../README.md) or the [documentation index](../README.md).

## Read This First

1. [System overview](../architecture/system-overview.md): components, data ownership, and authentication.
2. [User workflow](../guides/user-guide.md): catalog → DAT import → sections/models → batch analysis → reports.
3. [Source map](#source-map): choose a backend, frontend, and test entry point for the task.
4. [Testing guide](testing.md) and [isolated smoke test](smoke-test.md): choose the evidence needed for the change. Read the [Spark runbook](../operations/deployment-spark.md) separately for deployment work.

## Follow the Data

1. **Catalog and import.** Define device types, tests and expected signals. The browser sends the multipart DAT to Django through `/backend`. Django reads gzip + Protobuf, validates the file and matches catalog definitions. Preview does not persist data. Import writes accepted files to a shared `MeasurementBatch` and records `DeviceRun`, `TestRun`, and `SignalTrace` rows in PostgreSQL. [DAT contract](../reference/dat-format.md) · [Database schema](../architecture/database-models.md)
2. **Model and section.** Training is external. `ModelVersion` holds the architecture, ordered features, expected rate and preprocessing recipe. A private `ModelArtifact` holds the path to the checkpoint. After CPU validation, a **Ready** version can be bound to a `TestSection` via `SectionModelConfig`, including thresholds and signal mappings. [Model storage](../operations/model-storage.md) · [Algorithm and preprocessing](../reference/algorithms-and-preprocessing.md)
3. **Queue and inference.** Starting analysis creates durable job/task rows and returns `202`. The embedded Django worker claims a job, streams preprocessed windows through PyTorch, and saves `AnalysisRun` snapshots, `WindowResult` rows, and optional diagnostic PNGs. Repeated recordings produce tasks for each run, not just the newest. [Batch execution](../architecture/batch-execution.md)
4. **Read and export.** The app reads saved results through job/task/report endpoints. The server builds anomaly PDFs from saved results on demand; the browser handles raw-measurement Excel and browser-print exports. Neither viewing results nor exporting the anomaly PDF should rerun inference. [REST contract](../reference/rest-api.md) · [Frontend architecture](frontend.md)

## Source Map

| If you need to change… | Start here | Relevant verification |
| --- | --- | --- |
| Routing, sessions, permissions | [Django URL tree](../../backend/config/urls.py), [auth views](../../backend/accounts/views.py), [Umi routes](../../frontend/config/routes.ts), [UI access rules](../../frontend/src/access.ts), [HTTP client](../../frontend/src/services/client.ts) | [Auth API](../../backend/accounts/tests/test_api.py), [frontend client](../../frontend/src/services/client.test.ts), [browser login](../../frontend/e2e/login.spec.ts) |
| Catalog, traces, or historical sample rate | [Device models](../../backend/devices/models.py), [views](../../backend/devices/views.py), [serializers](../../backend/devices/serializers.py), [test-run client](../../frontend/src/services/testRuns.ts) | [Devices API](../../backend/devices/tests/test_api.py), [test runs](../../backend/devices/tests/test_runs.py), [serial results UI](../../frontend/e2e/serial-results.spec.ts) |
| DAT limits, validation, or import outcome | [DAT views](../../backend/dat_imports/views.py), [reader](../../backend/dat_imports/reader.py), [preview validation flow](../../backend/dat_imports/preview.py), [import transactions](../../backend/dat_imports/importer.py), [DAT client](../../frontend/src/services/datPreview.ts) | [Reader/preview](../../backend/dat_imports/tests/test_reader_and_preview.py), [generated DAT import](../../backend/sample_data/tests/test_importer.py), [upload UI (stubbed)](../../frontend/e2e/dat-upload-flow.spec.ts) |
| Model registration, checkpoint or preprocessing | [Model API](../../backend/algorithms/api/model_management.py), [readiness](../../backend/algorithms/services/model_versions.py), [artifact storage](../../backend/algorithms/services/artifacts.py), [pipeline](../../backend/algorithms/preprocessing/pipeline.py), [runtime registry](../../backend/algorithms/runtimes/registry.py), [model client](../../frontend/src/services/modelManagement.ts) | [Model API](../../backend/algorithms/tests/test_model_management_api.py), [artifacts](../../backend/algorithms/tests/test_artifacts.py), [preprocessing](../../backend/algorithms/tests/test_preprocessing.py), [LSTM runtime](../../backend/algorithms/tests/test_lstm_inference.py) |
| Sections, reorder, feature bindings or chart behavior | [Section views](../../backend/algorithms/api/configuration_views.py), [serializers](../../backend/algorithms/api/configuration_serializers.py), [section client](../../frontend/src/services/sectionConfiguration.ts), [drawer](../../frontend/src/pages/TestDefinitions/SectionsDrawer.tsx), [SignalChart](../../frontend/src/components/SignalChart/index.tsx) | [Configuration API](../../backend/algorithms/tests/test_configuration_api.py), [signal zoom](../../frontend/e2e/signal-zoom.spec.ts), [test switch](../../frontend/e2e/signal-test-switch.spec.ts), [isolated smoke test](smoke-test.md) |
| Queue, worker lease, or inference | [ASGI startup](../../backend/config/asgi.py), [job claims and recovery](../../backend/algorithms/analysis_jobs/jobs.py), [planner and executor](../../backend/algorithms/analysis_jobs/execution.py), [inference and persistence](../../backend/algorithms/services/inference.py) | [Batch worker](../../backend/algorithms/tests/test_batch.py), [batch API/lease](../../backend/algorithms/tests/test_batch_api.py), [isolated smoke test](smoke-test.md) |
| Reports, filters, polling, PNG or PDF | [Job API](../../backend/algorithms/api/analysis_job_views.py), [report queries](../../backend/algorithms/analysis_jobs/reports.py), [PDF](../../backend/algorithms/analysis_jobs/pdf.py), [job client](../../frontend/src/services/analysisJobs.ts), [job results](../../frontend/src/pages/BatchAnalysis/BatchJobResults.tsx) | [Batch report](../../backend/algorithms/tests/test_batch_reports.py), [API/PDF](../../backend/algorithms/tests/test_batch_api.py), [report UI (stubbed)](../../frontend/e2e/batch-analysis.spec.ts) |
| Local infrastructure or offline release | [Dev Compose](../../compose.yaml), [GPU overlay](../../compose.gpu.yaml), [Spark Compose](../../compose.offline.yaml), [Umi proxy](../../frontend/config/proxy.ts), [release Nginx](../../frontend/nginx.release.conf) | [Configuration](../reference/configuration.md), [local setup](getting-started.md), [GPU verification](../operations/deployment-gpu.md), [Spark release checks](../operations/deployment-spark.md) |

## Invariants to Preserve

- **Authorization:** Session and CSRF are same-origin through the frontend proxy. The browser may hide an action, but the backend remains the authorization boundary. DAT Preview and Import require different permissions.
- **Units and history:** Section and saved window bounds are half-open in original recording samples. Window size and stride are processed-sample counts. Reports use the sample rate recorded on `TestRun` and the saved analysis settings, not today's editable definitions.
- **Weights:** Attached weights are not necessarily validated. Only **Ready** versions are selectable. Do not overwrite registered bytes; keep PostgreSQL metadata and private media backups aligned. Never use synthetic smoke weights for domain decisions.
- **Atomicity and isolation:** A DAT request has one outer transaction plus a savepoint per file. Reorder compares the entire previous order under a lock. Queue planning prevents overlapping active work on the same device runs; a stale worker must not finish an interrupted job.
- **Result meaning:** A `completed` job can have unassessed tasks. `needs_review` means anomalous or unassessed, not a stored decision. PNG failure does not invalidate saved scores. Historical reports are read-only.

## Change Checklist

- [ ] Follow the affected route through UI/client, API permissions and validation, service, and persistence or output.
- [ ] Identify the invariants above and read the matching tests before changing behavior. If docs and code differ, record which was verified and resolve the discrepancy within scope.
- [ ] Run the smallest relevant suite in [Testing & Verification](testing.md). Use disposable PostgreSQL and private media for write-capable checks. For an end-to-end backend change, also run the [isolated smoke test](smoke-test.md).
- [ ] Update the affected reference, workflow, or operations page. Link to the authoritative page instead of duplicating long contracts.
- [ ] Report exactly what passed: static config, backend/API, browser, or actual Spark hardware. Note checks not run. Do not stage unrelated changes or use production data as a test fixture.
