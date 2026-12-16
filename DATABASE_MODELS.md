# Database Models, UI Workflows, and Schema Reference

This document is a comprehensive technical guide to all **19 domain database models** and **every database column** in the **Time-Series Anomaly Detection** platform. It begins from the end-user experience in the React/Ant Design Pro UI—explaining what each screen reads, validates, computes, and writes—and then provides deep coverage of the mathematical/time-domain mechanics, concurrency locks, historical immutability guarantees, and a complete field-by-field reference.

> **Scope Note:** User-account and authentication model internals are intentionally excluded. Where domain tables carry an auditing foreign key (`recorded_by_id` or `requested_by_id`), only that column's role on the domain table is documented.

---

## Table of Contents

1. [System Architecture & Layer Map](#1-system-architecture--layer-map)
   - [1.1 Four-Layer Domain Breakdown](#11-four-layer-domain-breakdown)
   - [1.2 End-to-End Lifecycle Diagram](#12-end-to-end-lifecycle-diagram)
   - [1.3 UI Screen → API Endpoint → Database Models Matrix](#13-ui-screen--api-endpoint--database-models-matrix)
2. [UI-First Walkthrough: How Every Screen Uses the Database](#2-ui-first-walkthrough-how-every-screen-uses-the-database)
   - [2.1 Equipment & Signal Catalog (`/device-types`, `/test-definitions`, `/signal-definitions`)](#21-equipment--signal-catalog-device-types-test-definitions-signal-definitions)
   - [2.2 Model Registry & Weight Validation (`/models`)](#22-model-registry--weight-validation-models)
   - [2.3 Test Sectioning, Reference Preview & Model Assignments (`Test Definitions → Sections`)](#23-test-sectioning-reference-preview--model-assignments-test-definitions--sections)
   - [2.4 DAT File Preview & Measurement Import (`/dat-preview`)](#24-dat-file-preview--measurement-import-dat-preview)
   - [2.5 Browsing Batches, Serials, Signal Charts & Exports (`/serial-batches/...`)](#25-browsing-batches-serials-signal-charts--exports-serial-batches)
   - [2.6 Batch Anomaly Detection, Background Execution & Reports (`/serial-batches/:batchId/analysis`)](#26-batch-anomaly-detection-background-execution--reports-serial-batchesbatchidanalysis)
3. [Data Pipeline, Math & Sample-Domain Mechanics](#3-data-pipeline-math--sample-domain-mechanics)
   - [3.1 Sample Indices, Time Conversion & Half-Open Bounds](#31-sample-indices-time-conversion--half-open-bounds)
   - [3.2 Preprocessing Pipeline (`resample`, `normalize`, `window`)](#32-preprocessing-pipeline-resample-normalize-window)
   - [3.3 LSTM-AE Inference, Repeat Averaging & Scoring](#33-lstm-ae-inference-repeat-averaging--scoring)
   - [3.4 Dual Thresholds & Window Severity](#34-dual-thresholds--window-severity)
4. [Lifecycle States, Concurrency & Historical Immutability](#4-lifecycle-states-concurrency--historical-immutability)
   - [4.1 Why Historical Reports Never Drift](#41-why-historical-reports-never-drift)
   - [4.2 Referential Integrity (`PROTECT` vs `CASCADE`)](#42-referential-integrity-protect-vs-cascade)
   - [4.3 Concurrency Locking & Worker Lease Recovery](#43-concurrency-locking--worker-lease-recovery)
5. [Complete Model & Field Reference](#5-complete-model--field-reference)
   - [5.1 `devices` App — Equipment Catalog & Imported Measurements](#51-devices-app--equipment-catalog--imported-measurements)
     - [`DeviceType` (`device_types`)](#devicetype-device_types)
     - [`TestDefinition` (`test_definitions`)](#testdefinition-test_definitions)
     - [`SignalDefinition` (`signal_definitions`)](#signaldefinition-signal_definitions)
     - [`MeasurementBatch` (`measurement_batches`)](#measurementbatch-measurement_batches)
     - [`DeviceRun` (`device_runs`)](#devicerun-device_runs)
     - [`TestRun` (`test_runs`)](#testrun-test_runs)
     - [`SignalTrace` (`signal_traces`)](#signaltrace-signal_traces)
   - [5.2 `algorithms` App — Model Registry & Section Configuration](#52-algorithms-app--model-registry--section-configuration)
     - [`Algorithm` (`algorithms`)](#algorithm-algorithms)
     - [`ModelArtifact` (`model_artifacts`)](#modelartifact-model_artifacts)
     - [`ModelVersion` (`model_versions`)](#modelversion-model_versions)
     - [`TestSection` (`test_sections`)](#testsection-test_sections)
     - [`SectionModelConfig` (`section_model_configs`)](#sectionmodelconfig-section_model_configs)
     - [`SectionModelInput` (`section_model_inputs`)](#sectionmodelinput-section_model_inputs)
   - [5.3 `algorithms` App — Analysis Jobs, Execution & Saved Results](#53-algorithms-app--analysis-jobs-execution--saved-results)
     - [`AnalysisJob` (`analysis_jobs`)](#analysisjob-analysis_jobs)
     - [`AnalysisJobDeviceSelection` (`analysis_job_device_selections`)](#analysisjobdeviceselection-analysis_job_device_selections)
     - [`AnalysisJobTestSelection` (`analysis_job_test_selections`)](#analysisjobtestselection-analysis_job_test_selections)
     - [`AnalysisJobTask` (`analysis_job_tasks`)](#analysisjobtask-analysis_job_tasks)
     - [`AnalysisRun` (`analysis_runs`)](#analysisrun-analysis_runs)
     - [`WindowResult` (`window_results`)](#windowresult-window_results)
6. [Permissions Matrix (Domain Models)](#6-permissions-matrix-domain-models)

---

## 1. System Architecture & Layer Map

### 1.1 Four-Layer Domain Breakdown

All 19 domain models live in two Django apps—`devices` and `algorithms`—backed by PostgreSQL (`USE_TZ = True`, `TIME_ZONE = "UTC"`):

| Layer | App | Models | Responsibility |
| --- | --- | --- | --- |
| **1. Equipment & Test Catalog** | `devices` | `DeviceType`, `TestDefinition`, `SignalDefinition` | Defines hardware families, the tests each family performs (plus nominal sample rate), and the named channels measured during each test. |
| **2. Imported Measurements** | `devices` | `MeasurementBatch`, `DeviceRun`, `TestRun`, `SignalTrace` | Stores actual device recordings imported from `.dat` files: batch envelope, device serial numbers, per-test metadata/tables, and raw `float8[]` signal arrays. |
| **3. ML Registry & Section Config** | `algorithms` | `Algorithm`, `ModelArtifact`, `ModelVersion`, `TestSection`, `SectionModelConfig`, `SectionModelInput` | Manages algorithm families, checkpoint files, versioned preprocessing/input contracts, sample intervals on tests, thresholds/runtime params, and feature-to-signal bindings. |
| **4. Analysis Queue & Results** | `algorithms` | `AnalysisJob`, `AnalysisJobDeviceSelection`, `AnalysisJobTestSelection`, `AnalysisJobTask`, `AnalysisRun`, `WindowResult` | Manages async analysis jobs, deterministic per-serial/section plans, immutable execution snapshots, optional diagnostic PNG references, and per-window anomaly scores. |

### 1.2 End-to-End Lifecycle Diagram

```mermaid
flowchart TD
    subgraph Setup ["1. Catalog & Model Setup (UI Admin / Engineers)"]
        DT[DeviceType] --> TD[TestDefinition]
        TD --> SD[SignalDefinition]
        ALG[Algorithm] --> MV[ModelVersion]
        MA[ModelArtifact] --> MV
        TD --> TS[TestSection]
        TS --> SMC[SectionModelConfig]
        MV --> SMC
        SMC --> SMI[SectionModelInput]
        SD --> SMI
    end

    subgraph Ingest ["2. DAT Import (UI Operators)"]
        DAT[".dat Files (Gzip Protobuf)"] -->|"POST /api/dat/import/"| MB[MeasurementBatch]
        MB --> DR[DeviceRun]
        DT --> DR
        DR --> TR[TestRun]
        TD --> TR
        TR --> ST[SignalTrace]
        SD --> ST
    end

    subgraph Execution ["3. Durable Batch Execution (Background Coordinator)"]
        DR --> BADS[AnalysisJobDeviceSelection]
        BAR[AnalysisJob] --> BADS
        BAR --> BATS[AnalysisJobTestSelection]
        TD --> BATS
        BAR --> BAT[AnalysisJobTask]
        DR --> BAT
        TR --> BAT
        SMC --> BAT
        BAT -->|"1:1 Execution"| AR[AnalysisRun]
        AR --> WR[WindowResult]
    end

    Setup --> Execution
    Ingest --> Execution
```

### 1.3 UI Screen → API Endpoint → Database Models Matrix

| UI Page / Action | Route | Primary API Endpoint(s) | Models Read | Models Written / Deleted |
| --- | --- | --- | --- | --- |
| **Device types** | `/device-types` | `/api/device-types/` | `DeviceType` | `DeviceType` (CRUD) |
| **Test definitions** | `/test-definitions` | `/api/test-definitions/` | `TestDefinition`, `DeviceType` | `TestDefinition` (CRUD) |
| **Signal definitions** | `/signal-definitions` | `/api/signal-definitions/` | `SignalDefinition`, `TestDefinition`, `DeviceType` | `SignalDefinition` (CRUD) |
| **Models** (list, create, details) | `/models` | `/api/managed-models/` | `ModelVersion`, `Algorithm` | `ModelVersion` (Create) |
| **Models** (upload/validate weights) | `/models` | `/api/managed-models/{id}/weights/`, `/validate-weights/` | `ModelVersion`, `Algorithm`, `ModelArtifact` | `ModelArtifact` (Create), `ModelVersion` (`weights`, `weights_validated_at`) |
| **Sections** drawer (bounds + preview) | `/test-definitions` | `/api/test-sections/`, `/api/test-runs/?test=...`, `/api/test-runs/{id}/signals/...` | `TestSection`, `SectionModelConfig`, `TestRun`, `SignalTrace`, `SignalDefinition`, `AnalysisJobTask`, `AnalysisJob` | `TestSection` (CRUD) |
| **Sections** drawer (model configs) | `/test-definitions` | `/api/section-configurations/`, `/api/model-versions/`, `/api/signal-definitions/` | `SectionModelConfig`, `SectionModelInput`, `ModelVersion`, `Algorithm`, `SignalDefinition`, `AnalysisJobTask`, `AnalysisJob` | `SectionModelConfig` (CRUD), `SectionModelInput` (Create/Update/Cascade Delete) |
| **DAT file preview** (Preview) | `/dat-preview` | `POST /api/dat/preview/` | `DeviceType`, `TestDefinition`, `SignalDefinition` | *None* (in-memory validation only) |
| **DAT file preview** (Import) | `/dat-preview` | `POST /api/dat/import/` | `DeviceType`, `TestDefinition`, `SignalDefinition` | `MeasurementBatch`, `DeviceRun`, `TestRun`, `SignalTrace` (Create) |
| **Serial batches** | `/serial-batches` | `/api/measurement-batches/` | `MeasurementBatch`, `DeviceRun`, `DeviceType`, `TestRun`, `TestDefinition` | *None* (Read-only) |
| **Batch details** | `/serial-batches/:batchId` | `/api/measurement-batches/{id}/` | `MeasurementBatch`, `DeviceRun`, `DeviceType`, `TestRun`, `TestDefinition` | *None* (Read-only) |
| **Serial details** (table, plot, Excel, PDF) | `/serial-batches/:batchId/serials/:deviceId` | `/api/measurement-batches/{id}/`, `/api/test-runs/{id}/`, `/signals/`, `/signals/{traceId}/` | `MeasurementBatch`, `DeviceRun`, `TestRun`, `SignalTrace`, `SignalDefinition` | *None* (Client-side Excel & Print PDF) |
| **Batch Anomaly Dashboard** (queue & poll) | `/serial-batches/:batchId/analysis` | `GET /options/`, `GET /`, `POST /api/analysis-jobs/` | `MeasurementBatch`, `DeviceRun`, `TestDefinition`, `TestRun`, `SectionModelConfig`, `AnalysisJob`, `AnalysisJobDeviceSelection`, `AnalysisJobTestSelection`, `AnalysisJobTask` | Creates the job, its device and test selections, and its tasks; the worker updates the job and tasks and creates `AnalysisRun` and `WindowResult`. |
| **Batch Dashboard → Report tab** | `/serial-batches/:batchId/analysis` | `/api/analysis-jobs/{id}/serials/` | `AnalysisJob`, `AnalysisJobTask`, `AnalysisJobTestSelection`, `DeviceRun`, `TestDefinition`, `SectionModelConfig`, `AnalysisRun`, `WindowResult` | *None* |
| **Batch Dashboard → Sections tab** | `/serial-batches/:batchId/analysis` | `/api/analysis-jobs/{id}/items/`, `/api/analysis-runs/{id}/`, `/windows/` | `AnalysisJobTask`, `AnalysisJobTestSelection`, `DeviceRun`, `TestDefinition`, `SectionModelConfig`, `AnalysisRun`, `WindowResult` | *None* |
| **Batch Dashboard → Image / PDF** | `/serial-batches/:batchId/analysis` | `/api/analysis-jobs/{id}/image/?analysis=...`, `/pdf/?device_run=...` | `AnalysisJob`, `AnalysisJobTask`, `AnalysisJobTestSelection`, `DeviceRun`, `DeviceType`, `AnalysisRun`, `WindowResult` | *None* (PNG read from `MEDIA_ROOT`; PDF built in memory) |
| **Serial Report** (charts) | `/serial-batches/:batchId/analysis/:jobId/serials/:deviceId` | `/api/analysis-jobs/{id}/report/?device_run=...`, `/api/test-runs/{id}/signals/...` | `AnalysisJob`, `AnalysisJobTask`, `AnalysisJobTestSelection`, `DeviceRun`, `DeviceType`, `AnalysisRun`, `WindowResult`, `TestRun`, `SignalTrace` | *None* |

---

## 2. UI-First Walkthrough: How Every Screen Uses the Database

### 2.1 Equipment & Signal Catalog (`/device-types`, `/test-definitions`, `/signal-definitions`)

Before importing any `.dat` measurements or configuring anomaly models, engineers register the static physical structure of their test bench across three ProTable pages:

1. **Device types (`/device-types`)**:
   - Lists and creates **`DeviceType`** records (`name`).
   - Although `DeviceType.name` is not enforced `UNIQUE` at the PostgreSQL table level, `DatPreviewService` explicitly rejects preview/import if more than one `DeviceType` shares the same name (because `.dat` files identify device types only by their `deviceSeries` string).
   - Deleting a `DeviceType` that is already referenced by a `TestDefinition` or `DeviceRun` is blocked by `ON DELETE PROTECT` and returns HTTP `409 Conflict` (`RecordInUse`).
2. **Test definitions (`/test-definitions`)**:
   - Creates **`TestDefinition`** rows linking a `name`, parent `device_type`, and positive finite `sample_rate_hz` (in Hz).
   - `(device_type, name)` must be unique so a `.dat` test name unambiguously maps to one test blueprint for a given device type.
   - Each row also offers a **Sections** button opening the sectioning drawer (see [Section 2.3](#23-test-sectioning-reference-preview--model-assignments-test-definitions--sections)).
3. **Signal definitions (`/signal-definitions`)**:
   - Creates **`SignalDefinition`** rows linking a channel `name` (e.g., `current`, `pressure`) to a parent `TestDefinition` (`test_id`).
   - `(test, name)` must be unique. When `.dat` files are imported, every signal name inside a test must match one `SignalDefinition` under that test.

---

### 2.2 Model Registry & Weight Validation (`/models`)

External training scripts produce model checkpoints outside the web app. The **Models** page (`/models`) registers and validates them for production inference without exposing raw server filesystem paths to browser clients.

1. **Algorithm Family (`Algorithm`)**:
   - The `Algorithm` table decouples model families from individual trained versions (`key`, `name`).
   - Migration `0001_initial` seeds `key = "lstm_ae"`, `name = "LSTM Autoencoder"`.
   - In Python (`algorithms/runtimes/registry.py`), `Algorithm.key` acts as a strict dispatch switch (`CONFIGURABLE_ALGORITHMS = ("lstm_ae",)`), selecting the architecture validator, checkpoint validator, inference parameter validator, and runtime loader.
2. **Creating a Version (`New model version` → `ModelVersion`)**:
   - Clicking **New model version** opens a guided form that writes one **`ModelVersion`** row (defaulting to `algorithm` where `key = "lstm_ae"`):
     - **Version number** → `version` (positive integer unique within the algorithm).
     - **Hidden size / LSTM layers / Dropout** → `architecture_params` JSON object:
       ```json
       {"hidden_size": 300, "num_layers": 1, "dropout": 0.2}
       ```
     - **Input names in training order** (one per line) + **Model input rate (Hz)** → `input_spec` JSON object:
       ```json
       {"features": ["current_a", "pressure_bar"], "sample_rate_hz": 500}
       ```
       Because PyTorch checkpoint tensors only encode tensor shapes (not channel names), `input_spec.features` is the authoritative ordered list of input names.
     - **Preprocessing** (`PreprocessingFields` step builder) → `preprocessing` JSON object (`schema_version: 1`):
       - **Resampling** (`mean`, `min`, or `max`): must come *before* windowing; automatically targets `input_spec.sample_rate_hz`.
       - **Standardization**: `(x - mean) / scale`, storing comma-entered `mean` and `scale` vectors in `input_spec.features` order.
       - **Min-max scaling**: `x * scale + offset` (optionally clipped to `[lower, upper]`), storing `scale`, `offset`, `range`, and `clip` in `input_spec.features` order.
       - **Windowing** (required—exactly one step via UI): `size` in processed samples and `tail` policy (`"drop"` or `"reject"`).
   - At creation, `weights = NULL` and `weights_validated_at = NULL`. The UI derives `status = "awaiting_weights"` (**Awaiting weights**).
3. **Uploading & Validating Weights (`ModelArtifact` + `ModelVersion`)**:
   - Clicking **Upload weights** opens a modal asking for:
     - **Device folder** (`1–64` characters of letters, digits, `_`, or `-`) — used strictly to organize files inside `MEDIA_ROOT` (`<device_folder>/<algorithm_key>/v<version>/weights.bin`). It creates **no** foreign key to `DeviceType`.
     - **Weights file** (up to 100 MiB PyTorch `state_dict` or checkpoint dict containing `model_state_dict`).
   - `register_weights(..., validate=True)` reads the stream into a temporary snapshot, validates tensor keys (`encoder.lstm.*`, `decoder.lstm.*`, `decoder.linear.*`), shapes against `architecture_params` and `len(input_spec.features)`, dense CPU `float32` layout, and finiteness using `torch.load(..., map_location="cpu", weights_only=True)` (never executing unrestricted pickle).
   - On success, it saves the file into private storage, creates a **`ModelArtifact`** row (`file`, `size_bytes`), sets `ModelVersion.weights_id`, and stamps `ModelVersion.weights_validated_at = timezone.now()`.
   - Versions registered earlier via the CLI command `python manage.py register_model_weights` (which stores `ModelArtifact` without running PyTorch validation) display **Needs validation** (`weights != NULL`, `weights_validated_at == NULL`). Clicking **Validate weights** checks the existing artifact in place and stamps `weights_validated_at`.
   - Once `weights_validated_at` is set, the UI marks the version **Ready** (`ready`), making it selectable in **Sections**.
   - The display name and training section can be edited as catalog metadata. Changes to the architecture, inputs, preprocessing, or attached weights require a new `ModelVersion`.

---

### 2.3 Test Sectioning, Reference Preview & Model Assignments (`Test Definitions → Sections`)

Clicking **Sections** on a test row in **Test definitions** opens `SectionsDrawer`, which orchestrates three configuration models plus a live waveform preview:

1. **Section Boundaries (`TestSection`)**:
   - Lists existing `TestSection` rows ordered by `position` and lets users create/edit intervals `[start_sample, end_sample)` in the **original recorded sample domain**.
   - **Reference signal preview**: Immediately loads the latest **`TestRun`** for that `TestDefinition` (`/api/test-runs/?test={id}&page_size=1`) and fetches all non-empty **`SignalTrace`** records for that run.
     - Displays `DeviceRun.serial_number` and `TestRun.sample_rate_hz` (`Reference signal preview`).
     - If `TestRun.sample_rate_hz !== TestDefinition.sample_rate_hz`, shows a warning banner explaining that the reference recording used a different rate than the current test definition.
     - Passes `TestSection` intervals converted to seconds (`start_sample / TestRun.sample_rate_hz` to `end_sample / TestRun.sample_rate_hz`) into `SignalChart` + `SectionTimeline` so engineers can visually inspect where each section falls on actual waveforms.
   - Updating a section's `[start_sample, end_sample)` re-validates every existing `SectionModelConfig` attached to that section via `window_error()`.
2. **Model Assignment & Thresholds (`SectionModelConfig`)**:
   - Selecting a section displays its `SectionModelConfig` list. Clicking **Add configuration** loads:
     - `/api/model-versions/` → only **Ready** `ModelVersion`s (`weights` + `weights_validated_at` + configurable `Algorithm`).
     - `/api/signal-definitions/?test={test.id}` → `SignalDefinition`s belonging exclusively to this `TestDefinition`.
   - The modal captures:
     - **Configuration name** (`name`, unique within the section—allowing multiple configurations on the same section, e.g., different models or different signal subsets).
     - **Model version** (`model_version_id`).
     - **Warning threshold** (`threshold >= 0`) and **Critical threshold** (`critical_threshold >= threshold`).
     - **Stride** (`stride >= 1`, counted in **processed** samples after any resampling).
     - **Inference batch size** (`batch_size >= 1`, windows per model forward call).
     - **Reconstruction repeats** (`inference_params.reconstruction_repeats >= 1`, positive integer for `lstm_ae`).
   - Before saving, the backend enforces:
     - Target sampling compatibility: if `ModelVersion.preprocessing` has no `resample` step, `TestDefinition.sample_rate_hz` must equal `ModelVersion.input_spec.sample_rate_hz`. If resampling is present, `TestDefinition.sample_rate_hz >= input_spec.sample_rate_hz` (downsampling only).
     - Sufficient length: the processed section length must be `>= window.size` and, if `window.tail == "reject"`, `(processed_length - window.size) % stride == 0`.
     - When selecting or changing `model_version`, `validate_registered_checkpoint(version)` re-verifies the `ModelArtifact` on storage before committing.
3. **Feature-to-Signal Mapping (`SectionModelInput`)**:
   - For each feature name in `ModelVersion.input_spec.features`, `ConfigurationForm` renders a required **Signal for \<feature\>** select box.
   - On submit, `SectionModelConfigSerializer` atomically upserts one **`SectionModelInput`** row per feature (`feature_name` → `signal_id`), ensuring 1-to-1 coverage of `input_spec.features` and verifying every chosen `SignalDefinition` belongs to `section.test`.
   - Because `SectionModelInput` binds by `SignalDefinition.id` (UUID FK), later renaming a `SignalDefinition` never breaks the mapping.
4. **Active-Job Edit Lock (`409 Conflict`)**:
   - Every `POST`, `PATCH`, or `DELETE` on `TestSection` or `SectionModelConfig` acquires `SELECT ... FOR UPDATE` on the parent `TestDefinition` (`lock_test`) and rejects changes with HTTP `409 Conflict` if any `AnalysisJobTask` for that test belongs to a `queued` or `running` `AnalysisJob`.

---

### 2.4 DAT File Preview & Measurement Import (`/dat-preview`)

In **DAT file preview** (`/dat-preview`), operators inspect and ingest `.dat` files (gzipped Protocol Buffer payloads defined in `backend/dat_imports/proto/current.proto`):

1. **Upload Constraints & Format Detection**:
   - Must select a target **`DeviceType`** first.
   - Accepts `1..100` `.dat` files; each file must be `<= 32 MiB` compressed and `<= 64 MiB` decompressed; total upload must be `<= 128 MiB`.
   - `DatReader` tries both `current` and `legacy` Protobuf schemas (`auto` mode). Legacy files can be previewed (`status: "warning"` or `"ready"` depending on definitions), **but `POST /api/dat/import/` rejects `legacy` format**—only `current` format files can be imported.
2. **Preview Validation (`POST /api/dat/preview/`)**:
   - Checks without mutating the database:
     - Every `ProtoDevice.deviceSeries` must match `selected_device_type.name` (and `DeviceType.name` must be unique in DB).
     - Each `ProtoTestResult.testName` must uniquely match one `TestDefinition` under that `DeviceType`.
     - Each `ProtoSignal.name` must uniquely match one `SignalDefinition` under that `TestDefinition`.
     - Validates presence of `operatorName`, timezone-aware ISO 8601 `date`, non-empty finite signal arrays, and rectangular `GenericTableData` (`ColumnNames`, `FlattendRows`, `ColumnCount`).
   - Returns per-file summary statistics and first-5 sample/row previews.
3. **Atomic Import (`POST /api/dat/import/`)**:
   - Creates **one `MeasurementBatch`** for the entire import action (`created_at` = server receipt timestamp, `recorded_by_id` = logged-in user).
   - Processes each `ready` file inside an atomic transaction (`_save_file`):
     - Reuses or creates one **`DeviceRun`** per `(batch, device_type, ProtoDevice.serialNumber)`. Thus multiple `.dat` files for the same serial uploaded together coalesce into one `DeviceRun` inside the batch.
     - Creates one **`TestRun`** per `ProtoTestResult`:
       - `test_id` = matched `TestDefinition.id`
       - `sample_rate_hz` = snapshot of `TestDefinition.sample_rate_hz`
       - `executed_at` = parsed timezone-aware `ProtoTestResult.date`
       - `source_operator_name` = `ProtoTestResult.operatorName` (up to 255 chars, or `""`)
       - `flat_result_data` = `{"columns": [...], "column_count": int, "flattened_rows": [...]}` or `NULL`
     - Bulk-inserts one **`SignalTrace`** per `ProtoSignal`, linking `test_run_id` and `signal_definition_id`, and storing the entire `double` array into `samples` (`float8[]`).
   - Re-importing the same `.dat` file later is intentionally allowed: it creates a separate `MeasurementBatch` with its own `DeviceRun`, `TestRun`, and `SignalTrace` rows.

---

### 2.5 Browsing Batches, Serials, Signal Charts & Exports (`/serial-batches/...`)

1. **Serial batches (`/serial-batches`)**:
   - Queries `/api/measurement-batches/` (`MeasurementBatchViewSet`), displaying `created_at` (formatted in `Asia/Tehran` Solar Hijri via `formatTehranDateTime`), distinct `DeviceType.name` values across child `DeviceRun`s, count of `DeviceRun`s, and `recorded_by_code` (`recorded_by.username`).
   - Supports filtering by `DeviceType` (`devices__device_type`) and searching by `DeviceRun.serial_number`.
2. **Batch details (`/serial-batches/:batchId`)**:
   - Fetches `/api/measurement-batches/{id}/`, displaying batch summary metrics and a searchable grid of `DeviceRun` cards (`serial_number` + count of `TestRun`s).
   - Displays the **Anomaly detection** button (if user has `algorithms.view_analysisjob`) linking to `/serial-batches/:batchId/analysis`.
3. **Serial details (`/serial-batches/:batchId/serials/:deviceId`)**:
   - Left panel lists every **`TestRun`** on that `DeviceRun`, ordered by `-executed_at` (`TestDefinition.name` + `executed_at`).
   - Right panel (`TestResults` + `SerialActions`) uses `useTestData` to lazily fetch and cache per-run data:
     - **Parameter Table**: `GET /api/test-runs/{id}/` returns `source_operator_name` and `flat_result_data` (excluded from list endpoints via `defer("flat_result_data")` for speed). Renders `source_operator_name` and reshapes `flattened_rows` into a table of `column_count` columns.
     - **Plot signals**: Fetches `GET /api/test-runs/{id}/signals/` (list of `{id: SignalTrace.id, name, sample_count}`) and then `GET /api/test-runs/{id}/signals/{trace_id}/` in batches of 4 concurrent requests to load `SignalTrace.samples`. Renders `SignalChart` (ECharts) with client-side extrema downsampling (`signalPoints` in `sampling.ts`), pan/zoom, crosshair snapping to original sample index, point-to-point delta measurement, freehand/line annotations, and PNG screenshot capture.
     - **Excel export** (`completeExcel`): Fetches full details + raw `SignalTrace.samples` for the selected test (or all tests on that `DeviceRun`) and writes an `.xlsx` workbook with a `Summary` sheet (`TestRun` & `DeviceRun` metadata), `<Test> - Results` sheets (`flat_result_data`), and `<Test> - Raw Signals` sheets (all raw samples indexed `0..N-1`, automatically splitting across worksheets every 1,048,575 rows).
     - **PDF report** (`reportHtml` / `showPdfReport`): Builds a client-side print-ready HTML document containing `DeviceRun`/`TestRun` metadata and `flat_result_data` tables (without signal charts).
   - **Deletion note:** While the UI does not expose a delete button for `TestRun`, `TestRunViewSet.perform_destroy` deletes a `TestRun` (cascading to its `SignalTrace`s unless blocked by `AnalysisRun` / `AnalysisJobTask` `PROTECT` constraints) and cleans up the parent `DeviceRun` and `MeasurementBatch` if no sibling runs remain.

---

### 2.6 Batch Anomaly Detection, Background Execution & Reports (`/serial-batches/:batchId/analysis`)

Clicking **Anomaly detection** opens the standalone full-page **Batch Anomaly Dashboard** (`BatchAnalysisPage`). The batch groups the original measurements; the job records which `DeviceRun`s to analyze. The current UI still submits one batch and selects all its device runs. The internal service accepts device runs from more than one batch; the UI and job creation API do not expose that selection yet.

1. **Queuing an Analysis Job (`AnalysisJob`, `AnalysisJobDeviceSelection`, `AnalysisJobTestSelection`, `AnalysisJobTask`)**:
   - On load, `/api/analysis-jobs/options/?batch={batchId}` calls `batch_test_definitions(batch)` to return all `TestDefinition`s belonging to any `DeviceType` present in the batch's `DeviceRun`s (even if some serials are missing a `TestRun` for one of those tests).
   - The user chooses:
     - **All tests** (`tests: null`, `all_tests: true`) or specific tests (`tests: [<uuid>, ...]`, `all_tests: false`).
     - **Generate anomaly images** (`generate_images`, default `true` in UI/API).
     - **Generate normal images** (`generate_normal_images`, default `false`).
   - Clicking **Run analysis** sends `POST /api/analysis-jobs/`. `create_batch_job()` resolves the batch into device runs and passes them to `create_analysis_job()`:
     1. Locks the selected `DeviceRun` rows in ID order and rejects with HTTP `409` (returning `job_id`) if any selected device run already belongs to a queued or running job.
     2. Locks the selected `TestDefinition`s (`select_for_update()`) so sections/configs cannot change mid-planning.
     3. Creates **`AnalysisJob`** (`status="queued"`, `requested_by`, `all_tests`, image flags) and stores its devices in **`AnalysisJobDeviceSelection`**.
     4. Bulk-creates **`AnalysisJobTestSelection`** rows, capturing each selected `TestDefinition` and snapshotting its `test_name`.
     5. Plans tasks across the selected `DeviceRun`s (ordered by `serial_number`, `id`) and each chosen `TestDefinition` matching their device type (ordered by `name`, `id`):
        - No `TestRun` for `(serial, test)` → 1 **`AnalysisJobTask`** (`status="missing_test"`, `test_run=NULL`, `config=NULL`).
        - One or more `TestRun`s exist, but zero `SectionModelConfig`s exist on `test` → 1 **`AnalysisJobTask`** per `TestRun` (`status="unconfigured"`, `config=NULL`).
        - Otherwise → 1 **`AnalysisJobTask`** (`status="pending"`) for each `(TestRun, SectionModelConfig)` ordered by `executed_at`, `TestSection.position`, `SectionModelConfig.name`.
     6. Returns HTTP `202 Accepted` with `Location` header and wakes the embedded background coordinator thread (`_wake.set()`).
2. **Background Coordinator & Parallel Inference (`AnalysisRun`, `WindowResult`)**:
   - Each ASGI/WSGI server process starts one daemon thread (`start_analysis_worker()`), claiming one `queued` `AnalysisJob` at a time via `SELECT ... FOR UPDATE SKIP LOCKED` so multiple processes cannot claim the same job.
   - Transitioning `AnalysisJob` to `running` sets `started_at` and `heartbeat_at`.
   - `execute_analysis_plan` creates a `ThreadPoolExecutor(max_workers=ANALYSIS_BATCH_WORKERS)`:
     - **Single shared signal snapshot**: `_load_signal_data` queries `SignalTrace.samples` once for the union of all `(test_run_id, signal_id)` pairs required by `pending` tasks (`SignalData.load`).
     - **Shared process-local model cache**: Tasks are grouped by `config_id`. Each worker loads the `ModelVersion` once via `ModelCache.get()` (keyed by version ID, algorithm key, architecture, input_spec, and artifact ID/file/size), transferring weights to CUDA GPU if available or CPU otherwise, guarded per model by an `inference_lock`.
     - **Cross-serial window batching**: Within a `config_id` group, windows from multiple serials' `TestRun`s are packed up to `SectionModelConfig.batch_size` before calling `predict_windows()`—amortizing GPU/CPU inference overhead while routing scores/reconstructions back to each task's own `AnalysisRun`. If a mixed batch fails, `_score_chunks` retries each task individually to isolate the failing serial.
     - **Pre-execution commit**: `begin_analysis()` commits **`AnalysisRun`** (`status="running"`, copies of `threshold` & `critical_threshold`, and the full **`settings_snapshot`** JSON) *before* preprocessing or PyTorch execution starts, linking `job_task_id` 1:1 to `AnalysisJobTask`.
     - **Atomic completion**: `save_analysis_result()` optionally renders and saves the PNG plot (`AnalysisRun.image`, or sets `AnalysisRun.image_error=True` on plot failure without failing numerical scoring), bulk-inserts all **`WindowResult`** rows (`batch_size=1000`), and updates `AnalysisRun` (`status="succeeded"`, `finished_at`) atomically. `AnalysisJobTask` updates to `succeeded` and refreshes `AnalysisJob.heartbeat_at`.
     - **Failure isolation**: If one task fails (e.g., missing signal, NaN sample, section longer than recording), `save_analysis_failure()` rolls back/prevents window persistence, cleans up any uncommitted image, records `AnalysisRun.status="failed"` + diagnostic `error_message`, marks `AnalysisJobTask.status="failed"`, and lets all other tasks finish normally.
3. **Live Progress & History (`AnalysisJob` polling)**:
   - Leaving the dashboard never stops the job. Reopening it loads `/api/analysis-jobs/?batch={batchId}` and polls active (`queued`/`running`) jobs every 2 seconds for `total_count`, `completed_count`, `failed_count`, and `skipped_count`. The history lists jobs whose selected device runs all belong to that batch.
   - A job response includes a derived `batch` value when its selected device runs belong to exactly one batch; otherwise it returns `null`. Reports use the job ID and `DeviceRun` ID, so the same serial recorded in two batches remains two separate results.
4. **Report Tab (`BatchReport` via `/api/analysis-jobs/{id}/serials/`)**:
   - Displays one row per `DeviceRun` participating in the job, with search (matching `serial_number`, `test_name`, or `section_name`), status filter (`all`, `needs_review`, `anomaly`, `normal`, `unassessed`), test filter, and sort (`serial`, `anomalous_sections`, `severity` = distinct anomalous tests).
   - **Serial decision rule (`report_serials`)**:
     - `"anomaly"` if any `succeeded` task has `>= 1` `WindowResult` with `status="anomaly"`.
     - `"normal"` **only** if every planned `AnalysisJobTask` for that `DeviceRun` has `status="succeeded"` AND at least one `WindowResult` (so `missing_test`, `unconfigured`, `failed`, `interrupted`, `pending`, or `running` tasks prevent a false normal).
     - `"unassessed"` otherwise.
   - **Images column (`ImageLinks`)**: Lists PNG links (`/api/analysis-jobs/{id}/image/?analysis={analysis_id}`) *only* for `succeeded` tasks that have anomalous windows and a saved `AnalysisRun.image`. Shows up to 3 links inline with a `+N` expander; tracks which images the current user has opened in browser `localStorage` (`anomaly-images-opened:<userId>:<jobId>`) to mark visited links gray with a checkmark. If `image_error` occurred on an anomalous analysis, displays `Image generation failed (N)`.
   - **Reports column**: Links to **Open all charts** (`SerialReport`) and **PDF** (`SerialPdfButton` → `GET /api/analysis-jobs/{id}/pdf/?device_run={deviceId}`), which generates a landscape A4 PDF entirely in memory via ReportLab using saved `AnalysisRun` snapshots, `WindowResult` intervals, and saved anomalous PNGs.
5. **Sections Tab (`BatchJobResults` + `AnalysisResults`)**:
   - Paginated table of individual `AnalysisJobTask` rows (default filter: `needs_review`, showing anomalies + unassessed/failed/skipped items).
   - Expanding a row calls `GET /api/analysis-runs/{analysis_id}/` and `GET /api/analysis-runs/{analysis_id}/windows/` (page size 20 in UI, max 100 in API), letting the user filter windows by `All windows` / `Anomalies only` / `Normal only` and inspect `Start (s)`, `End (s)`, `Score`, and `Result` (`Normal`, `Warning`, `Critical`, or `Anomaly`).
6. **Serial Report Page (`/serial-batches/:batchId/analysis/:jobId/serials/:deviceId`)**:
   - Calls `GET /api/analysis-jobs/{id}/report/?device_run={deviceId}` (which groups tasks by `(test_run_id, test_id)`, builds merged `anomaly_ranges`, `warning_ranges`, `critical_ranges` from `WindowResult`, and identifies `SignalTrace` `trace_id`s from `AnalysisRun.settings_snapshot["inputs"]`).
   - Fetches raw `SignalTrace.samples` via `useTestData` and renders `SignalChart` with section boundaries and yellow (`warning`) / red (`critical`) interval bands—zero model weights loaded and zero inference re-executed.

---

## 3. Data Pipeline, Math & Sample-Domain Mechanics

### 3.1 Sample Indices, Time Conversion & Half-Open Bounds

- All sample boundaries (`TestSection.start_sample`, `TestSection.end_sample`, `WindowResult.start_sample`, `WindowResult.end_sample`) are **zero-based half-open intervals** `[start_sample, end_sample)` in the **original recorded sample domain** (`SignalTrace.samples`):
  - `start_sample` is **inclusive**; `end_sample` is **exclusive** (`end_sample > start_sample`).
  - Python slicing of raw traces uses `samples[start_sample:end_sample]`.
- Conversion to seconds always divides by the **recorded** `TestRun.sample_rate_hz` (never the current `TestDefinition.sample_rate_hz`, and never the model's resampled rate):
  $$\text{start\_time\_s} = \frac{\text{start\_sample}}{\text{TestRun.sample\_rate\_hz}}, \qquad \text{end\_time\_s} = \frac{\text{end\_sample}}{\text{TestRun.sample\_rate\_hz}}$$
- Even when `ModelVersion.preprocessing` downsamples the signal before windowing, `iter_preprocessed_windows` composes `source_bounds` back to the original sample indices. Consequently, `end_sample - start_sample` on a `WindowResult` reflects original samples covered (and may differ from `window.size`).

### 3.2 Preprocessing Pipeline (`resample`, `normalize`, `window`)

`algorithms/preprocessing/pipeline.py` executes `ModelVersion.preprocessing["steps"]` in exact declared order for each `SectionModelConfig`:

1. **Snapshot & Validation**: Slices `[TestSection.start_sample : TestSection.end_sample]` across bound `SignalTrace`s stacked in `ModelVersion.input_spec["features"]` column order. All samples in the section slice (even trailing samples later dropped) must be finite numbers.
2. **Pre-window Steps (`resample` and pre-window `normalize`)**:
   - `resample` (`mean`, `min`, or `max`): Only equal rates or **downsampling** are allowed (`target_rate <= source_rate`), computed via exact rational `Fraction` arithmetic (`ratio = Fraction(str(source_rate)) / Fraction(str(target_rate))`). Output bin $k$ covers $[k / f_{\text{target}}, (k + 1) / f_{\text{target}})$ over input indices $[\lceil k \cdot r \rceil, \min(N, \lceil (k + 1) \cdot r \rceil))$. A partial final bin uses available samples without padding. Resampling must precede windowing.
   - `normalize`: Uses externally fitted training coefficients in `input_spec.features` order (never fitted on test data):
     - `"none"`: identity.
     - `"standardize"`: $x' = (x - \text{mean}) / \text{scale}$ (`scale > 0`).
     - `"minmax"`: $x' = x \cdot \text{scale} + \text{offset}$ (`scale >= 0`), optionally clamped to `range = [lower, upper]` when `clip = true` (overflow is checked *before* clipping).
3. **Windowing (`window`)**:
   - Slides a window of `size` **processed** samples by `SectionModelConfig.stride` **processed** samples:
     $$\text{window\_count} = \max\left(0, \left\lfloor \frac{N_{\text{processed}} - \text{size}}{\text{stride}} \right\rfloor + 1\right)$$
   - If `tail == "drop"`, any trailing samples after the last full window are ignored without padding.
   - If `tail == "reject"`, `last_end = (count - 1) * stride + size` must equal `N_processed` (otherwise raises `ValidationError`).
   - Windows never cross `TestSection` boundaries.
4. **Post-window Steps (`normalize` after `window`)**: Executed lazily per window while preserving each window's mapped original `[start_sample, end_sample)` bounds.

### 3.3 LSTM-AE Inference, Repeat Averaging & Scoring

For `algorithm.key == "lstm_ae"` (`algorithms/runtimes/lstm_ae.py` & `torch_inference.py`):

1. **Tensor Shape**: Preprocessed windows are converted to a dense `float32` tensor of shape `[batch, window_size, num_features]` on the model's device (CUDA GPU if available, otherwise CPU).
2. **Stochastic Reconstruction (`LSTMAutoencoder.forward`)**:
   - Encoder (`nn.LSTM`, unidirectional, batch-first) initializes `(hidden, cell)` from $\mathcal{N}(0, 1)$ on each forward pass.
   - Decoder (`nn.LSTM` + `nn.Linear`) receives the encoder's final `(hidden, cell)` states and starts from the last observed sample `inputs[:, -1:, :]`, autoregressively feeding its own linear predictions backward from index `window_size - 1` down to `0` (without teacher forcing).
3. **Averaging & Scoring (`reconstruct_batch`)**:
   - Runs `reconstruction_repeats` passes under `torch.inference_mode()` (with dropout disabled via `model.eval()`), incrementally accumulating the mean reconstruction tensor $\bar{R}$ so GPU/CPU memory is $O(1)$ with respect to `reconstruction_repeats`.
   - Computes one joint **Mean Squared Error (MSE)** scalar per window across both time and feature dimensions:
     $$\text{score}_b = \frac{1}{T \cdot F} \sum_{t=0}^{T-1} \sum_{f=0}^{F-1} \left(X_{b,t,f} - \bar{R}_{b,t,f}\right)^2$$
   - Note: This is the **MSE of the mean reconstruction**, not the mean of individual-pass MSEs, and it is a reconstruction error magnitude (not a probability).
4. **Optional PNG Generation (`ReconstructionPlot` in `images.py`)**:
   - When enabled, keeps up to 1,600 display buckets (min/max/first/last envelope) of the **model-space** (post-preprocessing) input and mean reconstruction per bound signal—retaining the first `stride` samples of overlapping windows and the full tail of the final window—without calling the model a second time.

### 3.4 Dual Thresholds & Window Severity

Each `WindowResult` stores `status` (`"normal"` or `"anomaly"`), while `severity` is derived from `AnalysisRun.threshold` (lower) and `AnalysisRun.critical_threshold` (upper):

| Condition | Stored `WindowResult.status` | Computed `WindowResult.severity` | UI / Report Band Color |
| --- | --- | --- | --- |
| `score <= threshold` | `"normal"` | `"normal"` | Green (`Normal`) / No highlight |
| `threshold < score <= critical_threshold` | `"anomaly"` | `"warning"` | Orange/Yellow (`Warning`) |
| `score > critical_threshold` | `"anomaly"` | `"critical"` | Red (`Critical`, overrides warning on overlap) |
| `score > threshold` and `critical_threshold IS NULL` *(legacy runs)* | `"anomaly"` | `"anomaly"` | Red (`Anomaly`) |

---

## 4. Lifecycle States, Concurrency & Historical Immutability

### 4.1 Why Historical Reports Never Drift

The schema is explicitly designed so editing definitions, sections, thresholds, or model assignments **never corrupts or rewrites past results**:

- **`TestRun.sample_rate_hz`**: Copied from `TestDefinition.sample_rate_hz` on insert and marked `editable=False`. Changing a test definition's sampling rate later does not alter past waveforms or `WindowResult` timestamps.
- **`AnalysisJobTestSelection.test_name`**: Snapshots `TestDefinition.name` when the job is queued so renaming a test does not rename historical jobs.
- **`AnalysisRun.threshold`, `critical_threshold`, `model_version_id`, and `settings_snapshot`**: Copied atomically from `SectionModelConfig`, `TestSection`, `SectionModelInput`, and `ModelVersion` before execution begins. Even if a user later edits thresholds, changes section bounds, swaps a section's model version, or deletes an old `SectionModelConfig` (where allowed), past reports read their labels, bounds, signal names, and thresholds from `AnalysisRun`.
- **Normalized Schema Without Duplicate Live Fields**: Earlier migrations removed redundant columns (`AnalysisJobTask` label columns in `0020`, `AnalysisRun.source_sample_rate_hz` in `0021`); labels are resolved cleanly via SQL `Coalesce` preferring `AnalysisRun.settings_snapshot` / `AnalysisJobTestSelection.test_name` over live catalog names, and rates come directly from `TestRun.sample_rate_hz`.

### 4.2 Referential Integrity (`PROTECT` vs `CASCADE`)

- **Protected Links (`ON DELETE PROTECT`)**:
  - `DeviceType` ← `TestDefinition`, `DeviceRun`
  - `TestDefinition` ← `SignalDefinition`, `TestRun`, `TestSection`, `AnalysisJobTestSelection`, `AnalysisJobTask`
  - `SignalDefinition` ← `SignalTrace`, `SectionModelInput`
  - `MeasurementBatch` ← `DeviceRun`
  - `DeviceRun` ← `TestRun`, `AnalysisJobDeviceSelection`, `AnalysisJobTask`
  - `TestRun` ← `AnalysisJobTask`, `AnalysisRun`
  - `Algorithm` ← `ModelVersion`
  - `ModelArtifact` ← `ModelVersion`
  - `ModelVersion` ← `SectionModelConfig`, `AnalysisRun`
  - `TestSection` ← `SectionModelConfig`
  - `SectionModelConfig` ← `AnalysisJobTask`, `AnalysisRun`
  - `AnalysisJobTask` ← `AnalysisRun` (1:1)
  - Attempting to delete any protected parent returns HTTP `409 Conflict` (`RecordInUse`).
- **Cascading Links (`ON DELETE CASCADE`)**:
  - `TestRun` → `SignalTrace`
  - `SectionModelConfig` → `SectionModelInput`
  - `AnalysisJob` → `AnalysisJobDeviceSelection`, `AnalysisJobTestSelection`, `AnalysisJobTask` *(note: if tasks already produced `AnalysisRun`s, `AnalysisRun.job_task` `PROTECT` prevents accidental deletion)*
  - `AnalysisRun` → `WindowResult`
- **API Application-Level Cleanup (`TestRunViewSet.perform_destroy`)**:
   - Deleting a `TestRun` deletes its `SignalTrace`s (via `CASCADE`) and removes an empty parent `DeviceRun` and `MeasurementBatch`. A device selection or task can block deletion of the device run, in which case the transaction rolls back.

### 4.3 Concurrency Locking & Worker Lease Recovery

- **One active job per device run**: `create_analysis_job` locks the selected `DeviceRun` rows in ID order before checking for overlapping queued or running jobs and saving the selection.
- **Section Edit Lock**: Editing or deleting `TestSection` or `SectionModelConfig` locks `TestDefinition` (`select_for_update()`) and checks `AnalysisJobTask` for active (`queued`/`running`) jobs touching that test (`ConfigurationInUse` → HTTP `409`).
- **Stale Job Recovery (No Auto-Replay)**:
  - Before claiming the next `queued` job (`select_for_update(skip_locked=True)`), `interrupt_stale_jobs()` finds any `running` `AnalysisJob` whose `heartbeat_at < now() - ANALYSIS_BATCH_LEASE_SECONDS` (default 120s).
  - It marks those jobs `status="interrupted"`, `finished_at=now()`, reconciles any `AnalysisJobTask` whose linked `AnalysisRun` already committed as `succeeded` or `failed`, marks remaining `pending`/`running` tasks as `interrupted`, and fails any stranded `running` `AnalysisRun` with `"Batch worker lease expired."`.
  - Interrupted jobs are **never automatically replayed**; operators inspect saved results and explicitly trigger a new batch run if needed.

---

## 5. Complete Model & Field Reference

> **Notation:** Each field table lists the PostgreSQL column name followed by the Django ORM attribute name in parentheses when they differ (e.g., `device_type_id` (`device_type`)). All `UUIDField` primary keys use `default=uuid.uuid4, editable=False`.

---

### 5.1 `devices` App — Equipment Catalog & Imported Measurements

#### `DeviceType` (`device_types`)

- **Purpose:** Identifies a family/series of physical devices independently of individual serial numbers.
- **Ordering:** `["name", "id"]`
- **Constraints:** `CHECK (length(btrim(name)) > 0)` (`device_types_name_check`)
- **UI & API:** Full CRUD at `/api/device-types/` (**Device types** page). Referenced by `TestDefinition` and `DeviceRun` (`PROTECT`).

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Globally unique identifier for the device type. |
| `name` | `text` | Required; regex `\S`; SQL `CHECK (length(btrim(name)) > 0)` | Human-readable device family name. Matched against `ProtoDevice.deviceSeries` during `.dat` preview and import. Not `UNIQUE` in SQL, though `DatPreviewService.device_type_error` rejects duplicate names to prevent ambiguous imports. |

---

#### `TestDefinition` (`test_definitions`)

- **Purpose:** Defines a named test procedure for one `DeviceType` along with its nominal acquisition sampling rate.
- **Ordering:** `["name", "id"]`
- **Constraints:**
  - `UNIQUE (device_type_id, name)` (`test_definitions_device_type_name_unique`)
  - `CHECK (length(btrim(name)) > 0)` (`test_definitions_name_check`)
  - `CHECK (sample_rate_hz > 0 AND sample_rate_hz < 'Infinity')` (`test_definitions_sample_rate_valid`)
- **UI & API:** Full CRUD at `/api/test-definitions/` (**Test definitions** page). Parent of `SignalDefinition`, `TestRun`, `TestSection`, `AnalysisJobTestSelection`, and `AnalysisJobTask` (`PROTECT`).

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for the test blueprint. |
| `device_type_id` (`device_type`) | `uuid` | FK → `DeviceType.id`, `ON DELETE PROTECT`, required | Parent hardware family that executes this test. |
| `name` | `text` | Required; regex `\S`; unique per `device_type` | Test name (matched against `ProtoTestResult.testName` during `.dat` preview/import). |
| `sample_rate_hz` | `float8` | Required; finite `> 0` | Nominal sampling frequency in Hz. Copied into `TestRun.sample_rate_hz` when a run is recorded; used in `TestSection` UI duration previews and `window_error()` resampling ratio validation. |

---

#### `SignalDefinition` (`signal_definitions`)

- **Purpose:** Defines an expected physical sensor/channel name within a `TestDefinition`, separately from recorded sample vectors.
- **Ordering:** `["name", "id"]`
- **Constraints:**
  - `UNIQUE (test_id, name)` (`signal_definitions_test_name_unique`)
  - `CHECK (length(btrim(name)) > 0)` (`signal_definitions_name_check`)
- **UI & API:** Full CRUD at `/api/signal-definitions/` (**Signal definitions** page). Referenced by `SignalTrace` and `SectionModelInput` (`PROTECT`).

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for the physical channel definition. |
| `test_id` (`test`) | `uuid` | FK → `TestDefinition.id`, `ON DELETE PROTECT`, required | Parent `TestDefinition` to which this channel belongs. |
| `name` | `text` | Required; regex `\S`; unique per `test` | Channel name (matched against `ProtoSignal.name` during `.dat` preview/import). Can be renamed without breaking `SectionModelInput` bindings because inputs reference `id`. |

---

#### `MeasurementBatch` (`measurement_batches`)

- **Purpose:** Represents one received batch of measurement data (created when importing one or more `.dat` files together), grouping all imported `DeviceRun` serials under one receipt timestamp.
- **Ordering:** `["-created_at", "-id"]`
- **UI & API:** Read-only API `/api/measurement-batches/` (**Serial batches** & **Batch details** pages). Created by `POST /api/dat/import/` (or implicitly when creating a standalone `TestRun`). Groups the imported `DeviceRun` records.

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for the measurement batch. |
| `created_at` | `timestamptz` | `default=timezone.now`, non-editable | UTC timestamp when the batch was received/imported (displayed in UI in `Asia/Tehran` Solar Hijri format). Separate from each test's `executed_at`. |
| `recorded_by_id` (`recorded_by`) | `bigint` | FK → `AUTH_USER_MODEL`, `ON DELETE PROTECT`, required | Foreign key to the authenticated user who imported/recorded the batch (exposed to UI via `recorded_by_code`). |

---

#### `DeviceRun` (`device_runs`)

- **Purpose:** Represents one physical device unit (`device_type` + `serial_number`) inside one `MeasurementBatch`, grouping all `TestRun` recordings for that unit in that batch.
- **Ordering:** `["serial_number", "id"]`
- **Constraints:**
  - `UNIQUE (batch_id, device_type_id, serial_number)` (`device_runs_batch_type_serial_unique`)
  - `CHECK (length(btrim(serial_number)) > 0)` (`device_runs_serial_not_blank`)
- **UI & API:** Serialized nested inside `MeasurementBatchSerializer` (**Batch details** serial grid, **Serial details** header) and returned per-row in **Batch Anomaly Dashboard → Report** (`/serials/`) and **Serial Report**.

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for this unit's occurrence in the batch. |
| `batch_id` (`batch`) | `uuid` | FK → `MeasurementBatch.id`, `ON DELETE PROTECT`, required | Parent import batch. |
| `device_type_id` (`device_type`) | `uuid` | FK → `DeviceType.id`, `ON DELETE PROTECT`, required | Device type of the unit. Enforced in `TestRun.save()` to match `TestRun.test.device_type`. |
| `serial_number` | `varchar(128)` | Required; regex `\S`; unique per `(batch, device_type)` | Unit serial identifier (from `ProtoDevice.serialNumber`). Same serial can exist across multiple separate batches. |

---

#### `TestRun` (`test_runs`)

- **Purpose:** Records a single test execution on a `DeviceRun`, capturing the recording-time sampling rate, test execution timestamp, operator metadata, and optional tabular summary results.
- **Ordering:** `["-executed_at", "-id"]`
- **Constraints & Model Rules:**
  - `CHECK (sample_rate_hz > 0 AND sample_rate_hz < 'Infinity')` (`test_runs_sample_rate_valid`)
  - `TestRun.save()` validates `test.device_type_id == device_run.device_type_id` on insert and snapshots `sample_rate_hz = test.sample_rate_hz`.
  - Multiple `TestRun`s for the same `(device_run, test)` are permitted (no unique constraint).
- **UI & API:** `/api/test-runs/` (`list` action defers `flat_result_data` for performance; detail view serves `flat_result_data` and `source_operator_name`). Displayed in **Serial details**, **Reference signal preview**, **Excel/PDF** exports, and analyzed by `AnalysisRun`.

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for this recorded test execution. |
| `device_run_id` (`device_run`) | `uuid` | FK → `DeviceRun.id`, `ON DELETE PROTECT`, required | Parent unit within a `MeasurementBatch`. |
| `test_id` (`test`) | `uuid` | FK → `TestDefinition.id`, `ON DELETE PROTECT`, required | Test definition executed. Read-only/immutable after creation via API. |
| `sample_rate_hz` | `float8` | Required; non-editable; finite `> 0`; auto-copied from `TestDefinition` on insert | Recording-time sampling rate snapshot (Hz). Guarantees that editing `TestDefinition.sample_rate_hz` later never corrupts past charts or `WindowResult` seconds. |
| `executed_at` | `timestamptz` | `default=timezone.now`, required | Original execution timestamp of the test (parsed from timezone-aware ISO 8601 `ProtoTestResult.date`). |
| `flat_result_data` | `jsonb` | Nullable, `blank=True`, `FlatResultDataValidator` | Optional flattened parameter table from `GenericTableData`. Rendered as a table in **Serial details** and exported to Excel/PDF. |
| `source_operator_name` | `varchar(255)` | `blank=True` (`""` if absent) | Operator string recorded inside the `.dat` file (`ProtoTestResult.operatorName`), independent of `MeasurementBatch.recorded_by_id`. Displayed in **Serial details** and exported reports. |

**Example `TestRun.flat_result_data` JSON:**
```json
{
  "columns": ["Step", "Peak Current (A)", "Status"],
  "column_count": 3,
  "flattened_rows": ["1", "12.4", "PASS", "2", "14.1", "PASS"]
}
```
*(Validator rules: `columns` and `flattened_rows` must be lists of strings, `column_count` must be a non-negative `int` equal to `len(columns)`, and `flattened_rows` length must be a multiple of `column_count`—or empty if `column_count == 0`.)*

---

#### `SignalTrace` (`signal_traces`)

- **Purpose:** Stores the raw floating-point time-series vector for one `SignalDefinition` in one `TestRun`, separated from `TestRun` metadata so large arrays are loaded strictly on demand.
- **Ordering:** `["signal_definition__name", "id"]`
- **Constraints:** `UNIQUE (test_run_id, signal_definition_id)` (`signal_traces_run_definition_unique`)
- **UI & API:** Served via `/api/test-runs/{id}/signals/` (summaries with `sample_count`) and `/api/test-runs/{id}/signals/{signal_id}/` (full `samples` array, where `{signal_id}` is `SignalTrace.id`). Loaded once per batch by `SignalData.load()` during batch analysis.

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for the signal trace. Exposed as `id` in `/test-runs/{id}/signals/` and as `trace_id` in `/analysis-jobs/{id}/report/`. |
| `test_run_id` (`test_run`) | `uuid` | FK → `TestRun.id`, `ON DELETE CASCADE`, required | Owning test execution. Deleting a `TestRun` removes all its `SignalTrace` rows. |
| `signal_definition_id` (`signal_definition`) | `uuid` | FK → `SignalDefinition.id`, `ON DELETE PROTECT`, required | Identifies which physical channel these samples represent. |
| `samples` | `float8[]` | PostgreSQL `ArrayField(FloatField)`, required | Raw ordered floating-point sample array (`ProtoSignal.data`). Sliced by `[TestSection.start_sample : TestSection.end_sample]` during inference and required to be non-empty, finite, and equal-length across bound features. |

---

### 5.2 `algorithms` App — Model Registry & Section Configuration

#### `Algorithm` (`algorithms`)

- **Purpose:** Identifies a model algorithm family (e.g., `"lstm_ae"`) independently of individual trained checkpoints and versions.
- **Ordering:** `["name", "id"]`
- **Constraints:**
  - `key` is `UNIQUE`, regex `\A[a-z][a-z0-9_]*\Z` (`algorithms_key_format`)
  - `CHECK (name ~ '\S')` (`algorithms_name_not_blank`)
- **Seeding:** Migration `0001_initial` seeds `key="lstm_ae"`, `name="LSTM Autoencoder"`.
- **UI & API:** Read via `ModelVersion` endpoints (**Models**, **Sections**, **AnalysisResults**). Dispatches Python validators and loaders via `algorithms/runtimes/registry.py`.

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for the algorithm family. |
| `key` | `varchar(64)` | Unique; regex `\A[a-z][a-z0-9_]*\Z` | Programmatic dispatch key matched in `registry.py` (`validate_architecture`, `validate_checkpoint`, `get_model_loader`, `validate_inference_params`). Only `"lstm_ae"` is currently in `CONFIGURABLE_ALGORITHMS`. |
| `name` | `varchar(160)` | Required; non-blank | Human-readable display name shown across UI tables, drawers, and dropdowns. |

---

#### `ModelArtifact` (`model_artifacts`)

- **Purpose:** Tracks a private stored checkpoint file in Django storage (`MEDIA_ROOT`) independently of version metadata. Never exposes filesystem paths to API clients.
- **Constraints:**
  - `file` is `UNIQUE`, non-blank (`model_artifacts_file_not_blank`)
  - `CHECK (size_bytes > 0)` (`model_artifacts_size_positive`)
- **UI & API:** Created implicitly when uploading weights in **Models** (`POST /api/managed-models/{id}/weights/`) or via `python manage.py register_model_weights`.

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for the stored weights file record. |
| `file` | `varchar(255)` | `FileField`, unique, non-blank | Path relative to `MEDIA_ROOT` (typically `<device_folder>/<algorithm_key>/v<version>/weights.bin`). Opened via Django's `storage` API; never returned by `ManagedModelVersionSerializer` or public analysis APIs. |
| `size_bytes` | `bigint` | Required; `>= 1` | Registered byte count of the weights file. Verified byte-for-byte in `_copy_weights_to_snapshot()` before `torch.load()` deserializes the checkpoint. |

---

#### `ModelVersion` (`model_versions`)

- **Purpose:** Stores the complete trained contract for one version of an `Algorithm`: version number, network dimensions, ordered expected inputs and target sample rate, ordered preprocessing recipe, and validated weights reference.
- **Ordering:** `["algorithm", "version"]` (Managed Models API orders `["algorithm__name", "-version", "id"]`)
- **Custom Permission:** `algorithms.manage_models` ("Can register model versions and weights").
- **Constraints:**
  - `UNIQUE (algorithm_id, version)` (`model_versions_algorithm_version_unique`)
  - `CHECK (version > 0)` (`model_versions_version_positive`)
  - `CHECK (weights_validated_at IS NULL OR weights_id IS NOT NULL)` (`model_versions_validation_has_weights`)
  - `architecture_params` and `input_spec` must be JSON objects; `preprocessing` must be `NULL` or a JSON object.
  - `clean()` cross-checks fitted vector lengths in `preprocessing` against `len(input_spec["features"])` and requires `input_spec["sample_rate_hz"]` whenever a `resample` step is declared.
- **UI & API:** Managed at `/api/managed-models/` (**Models** page); read-only ready options exposed at `/api/model-versions/` for **Sections**.

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for this trained model version. |
| `algorithm_id` (`algorithm`) | `uuid` | FK → `Algorithm.id`, `ON DELETE PROTECT`, required | Algorithm family this version implements. |
| `version` | `int` | `PositiveIntegerField` (`>= 1`); unique per `algorithm` | Version number displayed as `v<version>`. Changing weights, architecture, inputs, or preprocessing requires creating a new version. |
| `display_name` | `varchar(160)` | Blank allowed | Optional name for finding and recognizing a version in the model catalog. |
| `trained_for_id` (`trained_for`) | `uuid` | FK → `TestSection.id`, `ON DELETE SET NULL`, nullable | Optional record of the section the version was trained for. Actual use is configured separately through `SectionModelConfig`. |
| `architecture_params` | `jsonb` | `default=dict`, `blank=True`, `JsonObjectValidator` | Algorithm-specific dimensions validated against the checkpoint. For `lstm_ae`: `{"hidden_size": int >= 1, "num_layers": int >= 1, "dropout": float 0..1}`. |
| `input_spec` | `jsonb` | Required JSON object (`InputSpecValidator`) | Declares `features` (non-empty unique list of trimmed feature names in exact tensor column order) and optional `sample_rate_hz` (required when registering through UI/API `validate_version_setup`). |
| `preprocessing` | `jsonb` | Nullable (`default=None`), `blank=True`, `PreprocessingValidator` | Schema-1 ordered preprocessing pipeline. `SQL NULL` means unconfigured (blocked from inference). UI registration requires at least one `window` step. |
| `weights_id` (`weights`) | `uuid` | FK → `ModelArtifact.id`, `ON DELETE PROTECT`, nullable, `blank=True` | Foreign key to the private weights artifact once uploaded or CLI-registered. `NULL` → UI status `"awaiting_weights"`. |
| `weights_validated_at` | `timestamptz` | Nullable, `blank=True`, non-editable | Timestamp when the checkpoint passed CPU tensor/shape validation (`read_lstm_checkpoint`). `NULL` with `weights_id` set → `"needs_validation"`; non-null → `"ready"` (selectable in Sections). |

**Example `ModelVersion` JSON fields:**
```json
// architecture_params (lstm_ae)
{"hidden_size": 128, "num_layers": 2, "dropout": 0.1}

// input_spec
{"features": ["current_a", "pressure_bar"], "sample_rate_hz": 500}

// preprocessing (schema_version 1)
{
  "schema_version": 1,
  "steps": [
    {"type": "resample", "method": "mean"},
    {"type": "normalize", "method": "standardize", "mean": [10.0, 2.5], "scale": [2.0, 0.5]},
    {"type": "window", "size": 50, "tail": "drop"}
  ]
}
```
*(Supported `normalize` variants: `{"type": "normalize", "method": "none"}`, `"standardize"` with `mean`/`scale` (`> 0`), or `"minmax"` with `scale` (`>= 0`), `offset`, `range: [low, high]`, `clip: bool`.)*

---

#### `TestSection` (`test_sections`)

- **Purpose:** Defines a reusable, named half-open sample interval `[start_sample, end_sample)` on a `TestDefinition`, representing a distinct operational phase of the test cycle. Sections may overlap or leave gaps.
- **Ordering:** `["test_id", "position", "id"]`
- **Constraints:**
  - `UNIQUE (test_id, name)` (`test_sections_name_unique`)
  - `UNIQUE (test_id, position)` (`test_sections_position_unique`)
  - `CHECK (name ~ '\S')` (`test_sections_name_not_blank`)
  - `CHECK (end_sample > start_sample)` (`test_sections_bounds`)
- **UI & API:** CRUD at `/api/test-sections/` inside **Test definitions → Sections** drawer (`SectionsDrawer` + `SectionForm`). Locked with `409 Conflict` if a batch analysis for `test` is `queued` or `running`.

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for the test section. |
| `test_id` (`test`) | `uuid` | FK → `TestDefinition.id`, `ON DELETE PROTECT`, required | Parent `TestDefinition`. Immutable after creation. |
| `name` | `varchar(160)` | Required; regex `\S`; unique per `test` | Section name (e.g., `"Step load"`). Copied into `AnalysisRun.settings_snapshot["section"]["name"]`. |
| `position` | `int` | `PositiveIntegerField` (`>= 0`); unique per `test` | Zero-based ordering index for UI lists and batch task planning. Auto-assigned as `max(position) + 1` (or `0` for the first section) if omitted on create. |
| `start_sample` | `bigint` | `PositiveBigIntegerField` (`>= 0`), required | Inclusive start sample index in the **original** recorded signal domain. |
| `end_sample` | `bigint` | `PositiveBigIntegerField` (`> start_sample`), required | Exclusive end sample index in the **original** recorded signal domain. UI previews duration as `(end_sample - start_sample) / TestDefinition.sample_rate_hz`. Updating bounds re-validates all child `SectionModelConfig`s via `window_error()`. |

---

#### `SectionModelConfig` (`section_model_configs`)

- **Purpose:** Assigns a ready `ModelVersion` to a `TestSection` with explicit warning/critical thresholds, sliding window stride, inference batch size, and algorithm runtime options. Multiple named configurations can exist per section.
- **Ordering:** `["section_id", "name", "id"]`
- **Constraints:**
  - `UNIQUE (section_id, name)` (`section_configs_name_unique`)
  - `CHECK (name ~ '\S')` (`section_configs_name_not_blank`)
  - `CHECK (threshold >= 0 AND threshold < 'Infinity')` (`section_configs_threshold_finite`)
  - `CHECK (critical_threshold >= threshold AND critical_threshold < 'Infinity')` (`section_configs_critical_order`)
  - `CHECK (stride > 0)` (`section_configs_stride_positive`)
  - `CHECK (batch_size > 0)` (`section_configs_batch_positive`)
  - `inference_params` must be a JSON object (`section_configs_params_object`), validated by `validate_inference_params(algorithm.key, ...)`.
- **UI & API:** CRUD at `/api/section-configurations/` inside **Test definitions → Sections → Model configurations** (`ConfigurationForm`). Locked with `409 Conflict` if a batch analysis for `section.test` is `queued` or `running`.

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for this section configuration. |
| `section_id` (`section`) | `uuid` | FK → `TestSection.id`, `ON DELETE PROTECT`, required | Target `TestSection`. Immutable after creation. |
| `model_version_id` (`model_version`) | `uuid` | FK → `ModelVersion.id`, `ON DELETE PROTECT`, required | Assigned `ModelVersion`. When created or changed, must be `ready`, pass `window_error()`, and pass `validate_registered_checkpoint()`. |
| `name` | `varchar(160)` | Required; regex `\S`; unique per `section` | Human-readable name identifying this model configuration within the section. |
| `threshold` | `float8` | Required; finite `>= 0` | **Warning threshold** (Threshold 1). Windows with `score > threshold` are classified `"anomaly"`. |
| `critical_threshold` | `float8` | Required; finite `>= threshold` | **Critical threshold** (Threshold 2). Windows with `score > critical_threshold` escalate from `"warning"` to `"critical"` in UI and reports. |
| `stride` | `int` | Required; `>= 1` | Step size between consecutive sliding windows, measured in **processed** (post-resampling) samples. |
| `batch_size` | `int` | Required; `>= 1` | Maximum number of windows batched per model forward call (grouped across serials in batch mode). |
| `inference_params` | `jsonb` | Required JSON object | Algorithm-specific runtime parameters. For `lstm_ae`, must be exactly `{"reconstruction_repeats": <positive int>}`. |

---

#### `SectionModelInput` (`section_model_inputs`)

- **Purpose:** Explicitly binds one named input feature from `ModelVersion.input_spec.features` to one physical `SignalDefinition` belonging to `SectionModelConfig.section.test`.
- **Ordering:** `["feature_name", "id"]`
- **Constraints:**
  - `UNIQUE (config_id, feature_name)` (`section_inputs_feature_unique`)
  - `CHECK (feature_name ~ '\A\S(?:.*\S)?\Z')` (`section_inputs_feature_trimmed`)
  - `clean()` and `SectionModelConfigSerializer` enforce: `feature_name` is in `model_version.input_spec["features"]`, every feature in `input_spec["features"]` is mapped exactly once, and `signal.test_id == section.test_id`.
- **UI & API:** Saved atomically inside `POST`/`PATCH /api/section-configurations/` via the `inputs` array (`Signal for <feature>` dropdowns in `ConfigurationForm`).

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for this input binding. |
| `config_id` (`config`) | `uuid` | FK → `SectionModelConfig.id`, `ON DELETE CASCADE`, required | Parent configuration. Deleting a configuration deletes its input bindings. |
| `feature_name` | `varchar(160)` | Required; trimmed non-blank; unique per `config` | Feature name matching an entry in `ModelVersion.input_spec.features`. Signals are stacked in `input_spec.features` order at runtime. |
| `signal_id` (`signal`) | `uuid` | FK → `SignalDefinition.id`, `ON DELETE PROTECT`, required | Physical `SignalDefinition` supplying the raw `SignalTrace.samples` for this feature. |

---

### 5.3 `algorithms` App — Analysis Jobs, Execution & Saved Results

#### `AnalysisJob` (`analysis_jobs`)

- **Purpose:** Durable asynchronous job record for anomaly detection over selected `DeviceRun` records, surviving browser navigation and server restarts.
- **Ordering:** `["-created_at", "-id"]`
- **Indexes & Constraints:**
  - Index on `(status, created_at)` (`analysis_job_queue_idx`)
  - `CHECK (status IN ('queued', 'running', 'completed', 'failed', 'interrupted'))` (`analysis_job_status_valid`)
  - ORM M2M: `tests = ManyToManyField("devices.TestDefinition", through="AnalysisJobTestSelection")`
  - ORM M2M: `device_runs = ManyToManyField("devices.DeviceRun", through="AnalysisJobDeviceSelection")`
- **UI & API:** `/api/analysis-jobs/` (**Batch Anomaly Dashboard**). The API still accepts `batch` to select all device runs in a batch; there is no `batch_id` column on the job.
- **Migration `0023_analysis_job_device_targets`:** Creates one selection for each device run in each old job's batch before removing the old `batch_id` foreign key. It keeps the existing job IDs, tasks, and saved analysis results.
- **Migration `0024_rename_analysis_jobs`:** Renames the four job models, their tables, and the `AnalysisRun.job_task` link in place. Existing job IDs, results, and permission grants are preserved.

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for the batch job. |
| `requested_by_id` (`requested_by`) | `bigint` | FK → `AUTH_USER_MODEL`, `ON DELETE PROTECT`, required | Foreign key to the authenticated user who clicked **Run analysis**. |
| `all_tests` | `boolean` | `default=True`, required | `true` when all test definitions for the selected device types were requested (`tests: null`); `false` when an explicit subset was chosen. |
| `generate_images` | `boolean` | DB `default=False` (API/UI default `true`) | Enables generating and storing `AnalysisRun.image` PNG plots for successful **anomalous** sections. |
| `generate_normal_images` | `boolean` | DB/API/UI `default=False` | Independently enables generating and storing `AnalysisRun.image` PNG plots for successful **normal** sections (omitted from the **Report → Images** table, stored privately on disk). |
| `status` | `varchar(16)` | `default="queued"`, choices: `queued`, `running`, `completed`, `failed`, `interrupted` | Job state. `queued` → `running` when claimed by coordinator; `completed` when all tasks finish (even if individual tasks failed or were skipped); `failed` on fatal coordinator error; `interrupted` when `heartbeat_at` lease expires. |
| `created_at` | `timestamptz` | `default=timezone.now`, non-editable | Timestamp when the job was queued. Used to order history and queue priority (`FIFO`). |
| `started_at` | `timestamptz` | Nullable, `blank=True` | Timestamp when the background coordinator claimed the job. |
| `finished_at` | `timestamptz` | Nullable, `blank=True` | Timestamp when the job entered `completed`, `failed`, or `interrupted`. |
| `heartbeat_at` | `timestamptz` | Nullable, `blank=True` | Lease timestamp initialized at `started_at` and refreshed during signal loading, every 5s while waiting on workers, and as each task finishes. Evaluated against `ANALYSIS_BATCH_LEASE_SECONDS` (default 120s). |

---

#### `AnalysisJobDeviceSelection` (`analysis_job_device_selections`)

- **Purpose:** Records which device runs were selected, including a device run with no task for the chosen tests. A `AnalysisJobTask` records a specific piece of work for one of those device runs.
- **Constraint:** Unique `(job_id, device_run_id)` (`analysis_job_device_unique`).

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `bigint` | PK, auto-generated | Unique selection row. |
| `job_id` (`job`) | `uuid` | FK → `AnalysisJob.id`, `ON DELETE CASCADE`, required | Job that selected the device run. |
| `device_run_id` (`device_run`) | `uuid` | FK → `DeviceRun.id`, `ON DELETE PROTECT`, required | Selected device recording. Its `batch_id` points to the original measurement batch. |

---

#### `AnalysisJobTestSelection` (`analysis_job_test_selections`)

- **Purpose:** Through-table connecting `AnalysisJob` to the `TestDefinition`s targeted by that job, freezing each test's name at the moment the job was queued.
- **Ordering:** `["test_name", "test_id"]`
- **Constraints:** `UNIQUE (job_id, test_id)` (`analysis_job_test_unique`)
- **UI & API:** Serialized in `AnalysisJob.tests` (`{id, name}`) for history labels, and queried by `with_task_test_name()` so **Report**, **Sections**, **Serial Report**, and **PDF** display the historical test name.

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `bigint` | PK (`BigAutoField`), auto-increment | Surrogate row identifier. |
| `job_id` (`job`) | `uuid` | FK → `AnalysisJob.id`, `ON DELETE CASCADE`, required | Owning batch analysis job. |
| `test_id` (`test`) | `uuid` | FK → `TestDefinition.id`, `ON DELETE PROTECT`, required | Selected `TestDefinition` included in the job plan. |
| `test_name` | `text` | Required | Snapshot of `TestDefinition.name` at queue time. |

---

#### `AnalysisJobTask` (`analysis_job_tasks`)

- **Purpose:** Represents one planned item inside a `AnalysisJob`—either an executable `(DeviceRun, TestRun, SectionModelConfig)` pair (`pending` → `running` → `succeeded`/`failed`/`interrupted`) or an explicit gap (`missing_test` or `unconfigured`) so missing data is never reported as healthy.
- **Ordering:** `["position"]`
- **Constraints:**
  - `UNIQUE (job_id, position)` (`analysis_job_task_position`)
  - `CHECK (status IN ('pending', 'running', 'succeeded', 'failed', 'missing_test', 'unconfigured', 'interrupted'))` (`analysis_job_task_status`)
- **UI & API:** Returned paginated by `/api/analysis-jobs/{id}/items/` (**Sections** tab) and aggregated per `DeviceRun` by `/serials/` (**Report** tab), `/report/` (**Serial Report**), and `/pdf/`.

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for the planned task. |
| `job_id` (`job`) | `uuid` | FK → `AnalysisJob.id`, `ON DELETE CASCADE`, required | Parent batch analysis job. |
| `position` | `int` | `PositiveIntegerField` (`>= 0`), unique per `job` | Deterministic zero-based plan order (serial → test → test run → section → config), independent of parallel thread completion order. |
| `device_run_id` (`device_run`) | `uuid` | FK → `DeviceRun.id`, `ON DELETE PROTECT`, required | Serial unit in the batch being evaluated. |
| `test_id` (`test`) | `uuid` | FK → `TestDefinition.id`, `ON DELETE PROTECT`, required | Target test definition. |
| `test_run_id` (`test_run`) | `uuid` | FK → `TestRun.id`, `ON DELETE PROTECT`, nullable, `blank=True` | Recorded `TestRun` supplying raw traces. `NULL` only when `status == "missing_test"`. |
| `config_id` (`config`) | `uuid` | FK → `SectionModelConfig.id`, `ON DELETE PROTECT`, nullable, `blank=True` | Section configuration to execute. `NULL` when `status` is `"missing_test"` or `"unconfigured"`. |
| `status` | `varchar(16)` | Required; 7 valid statuses | Task outcome: `missing_test` / `unconfigured` (plan-time skips counted in `skipped_count`), `pending` → `running` → `succeeded` / `failed` / `interrupted`. |
| `error_message` | `varchar(255)` | `blank=True` | Sanitized user-facing error or interruption explanation shown on the **Sections** tab tag tooltip. |

---

#### `AnalysisRun` (`analysis_runs`)

- **Purpose:** Records one execution attempt of a `SectionModelConfig` on a `TestRun`, preserving exact thresholds, model version, full configuration snapshot, execution status/timestamps, private failure diagnostics, and optional saved comparison PNG reference.
- **Ordering:** `["-started_at", "-id"]`
- **Indexes & Constraints:**
  - Index on `(test_run_id, -started_at)` (`analysis_runs_test_started_idx`)
  - `job_task_id` is `OneToOneField` (`UNIQUE` when non-null)
  - `CHECK (threshold >= 0 AND threshold < 'Infinity')` (`analysis_runs_threshold_finite`)
  - `CHECK (critical_threshold IS NULL OR (critical_threshold >= threshold AND critical_threshold < 'Infinity'))` (`analysis_runs_critical_order`)
  - `settings_snapshot` must be a JSON object (`analysis_runs_snapshot_object`)
  - `analysis_runs_status_consistent`:
    - `status = 'running'` ⇒ `finished_at IS NULL AND error_message = ''`
    - `status = 'succeeded'` ⇒ `finished_at IS NOT NULL AND error_message = ''`
    - `status = 'failed'` ⇒ `finished_at IS NOT NULL AND error_message <> ''`
  - `CHECK (finished_at IS NULL OR finished_at >= started_at)` (`analysis_runs_time_order`)
- **API & Security Notes:** Exposed read-only at `/api/analysis-runs/{id}/`. `AnalysisRunDetailSerializer` strips `settings_snapshot["model"]["weights"]` and replaces server `error_message` with `"Analysis execution failed."` when `status == "failed"`.
- **UI & API:** Expanded rows in **Sections** (`AnalysisResults`), image links in **Report**, section summaries in **Serial Report**, and embedded charts in **PDF**.

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, `default=uuid4`, non-editable | Unique identifier for this analysis execution. |
| `job_task_id` (`job_task`) | `uuid` | `OneToOneField` → `AnalysisJobTask.id`, `ON DELETE PROTECT`, nullable, unique | Links this execution to its originating `AnalysisJobTask` (also used to reconcile committed results if a coordinator crashes mid-batch). `NULL` for standalone service calls (`run_analysis`). |
| `test_run_id` (`test_run`) | `uuid` | FK → `TestRun.id`, `ON DELETE PROTECT`, required | Analyzed `TestRun`; supplies immutable `sample_rate_hz` for window time calculations. |
| `config_id` (`config`) | `uuid` | FK → `SectionModelConfig.id`, `ON DELETE PROTECT`, required | Section configuration used to start this run. |
| `model_version_id` (`model_version`) | `uuid` | FK → `ModelVersion.id`, `ON DELETE PROTECT`, required | Executed `ModelVersion`. |
| `threshold` | `float8` | Required; finite `>= 0` | Snapshot of `SectionModelConfig.threshold` used to decide `"normal"` vs `"anomaly"` on `WindowResult`. |
| `critical_threshold` | `float8` | Nullable; finite `>= threshold` | Snapshot of `SectionModelConfig.critical_threshold` used to distinguish `"warning"` vs `"critical"` windows. `NULL` only on legacy pre-0013 historical runs. |
| `settings_snapshot` | `jsonb` | Required JSON object | Self-contained `schema_version: 1` execution snapshot (section bounds/names, model contract/weights info, ordered signal bindings, stride, batch size, inference params, scoring policy). |
| `status` | `varchar(16)` | `default="running"`, choices: `running`, `succeeded`, `failed` | Execution lifecycle status. Saved as `running` before inference; transitioned atomically with `WindowResult` inserts on `succeeded`, or updated with `error_message` on `failed`. |
| `started_at` | `timestamptz` | `default=timezone.now`, non-editable | Timestamp when execution began. |
| `finished_at` | `timestamptz` | Nullable, `blank=True`, non-editable | Timestamp when execution finished (`succeeded` or `failed`). |
| `error_message` | `text` | `blank=True` | Detailed server-only diagnostic text (max 4,000 chars) on failure; empty otherwise. Masked by the public API. |
| `image` | `varchar(255)` | `FileField(upload_to="analysis-images/%Y/%m/")`, `blank=True` | Relative path in `MEDIA_ROOT` (`analysis-images/YYYY/MM/<analysis_id>.png`) to the saved model-space input vs mean-reconstruction PNG. Served exclusively via `/api/analysis-jobs/{id}/image/?analysis={id}` and embedded in serial PDFs. |
| `image_error` | `boolean` | `default=False` | `true` if PNG rendering or file saving failed while numerical `WindowResult`s still committed cleanly. Triggers the warning badge `Image generation failed (N)` in the **Report** tab. |

**Example `AnalysisRun.settings_snapshot` JSON:**
```json
{
  "schema_version": 1,
  "config_name": "Default LSTM-AE",
  "section": {
    "id": "b1c2...",
    "test_definition_id": "a9d0...",
    "name": "Step load",
    "start_sample": 4000,
    "end_sample": 6000
  },
  "model": {
    "algorithm_key": "lstm_ae",
    "version": 10,
    "architecture_params": {"hidden_size": 128, "num_layers": 2, "dropout": 0.1},
    "input_spec": {"features": ["current_a", "pressure_bar"], "sample_rate_hz": 500},
    "preprocessing": {"schema_version": 1, "steps": ["..."]},
    "weights": {"id": "f4e1...", "file": "pump/lstm_ae/v10/weights.bin", "size_bytes": 1048576}
  },
  "inputs": [
    {"feature_name": "current_a", "signal_id": "11a2...", "signal_name": "Current"},
    {"feature_name": "pressure_bar", "signal_id": "22b3...", "signal_name": "Pressure"}
  ],
  "stride": 10,
  "batch_size": 64,
  "inference_params": {"reconstruction_repeats": 10},
  "scoring": {"method": "mse", "aggregation": "joint", "threshold_comparison": "gt"}
}
```
*(Note: API serializers delete `model.weights` before sending `settings_snapshot` to the browser.)*

---

#### `WindowResult` (`window_results`)

- **Purpose:** Stores the joint MSE score and binary classification for one complete sliding window evaluated by an `AnalysisRun`, anchored in the original recorded sample domain.
- **Ordering:** `["start_sample", "end_sample"]`
- **Constraints:**
  - `UNIQUE (analysis_run_id, start_sample, end_sample)` (`window_results_bounds_unique`)
  - `CHECK (end_sample > start_sample)` (`window_results_bounds_valid`)
  - `CHECK (score >= 0 AND score < 'Infinity')` (`window_results_score_finite`)
  - `CHECK (status IN ('normal', 'anomaly'))` (`window_results_status_valid`)
- **Derived Properties (computed in Python/API, not stored in DB):**
  - `severity`: `"normal"`, `"warning"`, `"critical"`, or `"anomaly"` (see [Section 3.4](#34-dual-thresholds--window-severity)).
  - `start_time_s` / `end_time_s`: `start_sample / analysis_run.test_run.sample_rate_hz` and `end_sample / analysis_run.test_run.sample_rate_hz`.
- **UI & API:** Paginated at `/api/analysis-runs/{id}/windows/` (page size 50 default, max 100; UI requests 20) for the **Sections** expanded table; aggregated into contiguous `warning_ranges`, `critical_ranges`, and `anomaly_ranges` for **Serial Report** (`SignalChart`) and **PDF** downloads.

| Column (`ORM Field`) | Type | Constraints / Defaults | Role & Operational Details |
| --- | --- | --- | --- |
| `id` | `bigint` | PK (`BigAutoField`), auto-increment | Surrogate row identifier for the scored window. |
| `analysis_run_id` (`analysis_run`) | `uuid` | FK → `AnalysisRun.id`, `ON DELETE CASCADE`, required | Owning `AnalysisRun`. Deleting an analysis cascades and deletes all its window rows. |
| `start_sample` | `bigint` | `PositiveBigIntegerField` (`>= 0`), required | Inclusive start sample index in the **original** recorded signal domain (mapped back through any resampling offsets + section `start_sample`). |
| `end_sample` | `bigint` | `PositiveBigIntegerField` (`> start_sample`), required | Exclusive end sample index in the **original** recorded signal domain. |
| `score` | `float8` | Required; finite `>= 0` | Joint MSE reconstruction score across all bound model input features for this window. |
| `status` | `varchar(16)` | Required; choices: `normal`, `anomaly` | Binary decision recorded at inference time (`"anomaly"` strictly when `score > AnalysisRun.threshold`, else `"normal"`). |

---

## 6. Permissions Matrix (Domain Models)

Every UI route, button, and DRF endpoint checks standard Django model permissions (`<app>.<action>_<model>`) plus one custom model permission (`algorithms.manage_models`):

| UI Feature / API Action | Required Permissions |
| --- | --- |
| **Device types** (view / add / change / delete) | `devices.view_devicetype` (+ `add_`, `change_`, `delete_devicetype`) |
| **Test definitions** (view / add / change / delete) | `devices.view_testdefinition` (+ `view_devicetype` to add, `add_`, `change_`, `delete_testdefinition`) |
| **Signal definitions** (view / add / change / delete) | `devices.view_signaldefinition` (+ `view_testdefinition` to add, `add_`, `change_`, `delete_signaldefinition`) |
| **Models** (list & view details) | `algorithms.view_modelversion` |
| **Models** (create version, upload weights, validate weights) | `algorithms.view_modelversion` + `algorithms.manage_models` |
| **Sections** (view / add / edit / delete `TestSection`) | `devices.view_testdefinition` + `algorithms.view_testsection` (+ `add_`, `change_`, `delete_testsection`) |
| **Section Model Configs** (view / add / edit / delete `SectionModelConfig` & `SectionModelInput`) | `devices.view_testdefinition` + `algorithms.view_testsection` + `algorithms.view_sectionmodelconfig` + `algorithms.view_sectionmodelinput` (+ `algorithms.view_modelversion` & `devices.view_signaldefinition` & `add_`/`change_`/`delete_sectionmodelconfig`) |
| **DAT file preview & import** | `devices.add_testrun`, `devices.view_devicetype`, `devices.view_testdefinition`, `devices.view_signaldefinition` |
| **Serial batches / Batch details / Serial details** | `devices.view_measurementbatch` (+ `devices.view_testrun` for parameter tables, raw signals, Excel, and PDF) |
| **Batch Anomaly Dashboard** (view history & summary) | `devices.view_measurementbatch`, `algorithms.view_analysisjob` |
| **Batch Dashboard → Sections tab** (items) | Above + `algorithms.view_analysisjobtask` |
| **Batch Dashboard → Expanded analysis & windows** | Above + `algorithms.view_analysisrun`, `algorithms.view_windowresult` |
| **Batch Dashboard → Run analysis** (`POST`) | `devices.view_measurementbatch`, `devices.view_testrun`, `algorithms.view_analysisjob`, `algorithms.add_analysisjob`, `algorithms.view_analysisjobtask`, `algorithms.view_sectionmodelconfig`, `algorithms.view_analysisrun`, `algorithms.add_analysisrun` |
| **Serial Report / PNG Images / On-demand PDF** | `devices.view_measurementbatch`, `devices.view_testrun`, `devices.view_signaltrace`, `algorithms.view_analysisjob`, `algorithms.view_analysisjobtask`, `algorithms.view_analysisrun`, `algorithms.view_windowresult` |
