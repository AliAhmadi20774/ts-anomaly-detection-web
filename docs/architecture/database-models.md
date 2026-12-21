# Database Models & Schema

The backend stores all definitions, imported measurements, model metadata, job queues, and anomaly results in **PostgreSQL**. Binary model checkpoints and diagnostic PNG plots are stored in private file storage (`DJANGO_MEDIA_ROOT`) and referenced by relative path from database records.

## Entity-Relationship Diagram

```mermaid
erDiagram
    User ||--o{ MeasurementBatch : "records (PROTECT)"
    User ||--o{ AnalysisJob : "requests (PROTECT)"

    DeviceType ||--o{ TestDefinition : "defines (PROTECT)"
    DeviceType ||--o{ DeviceRun : "categorizes (PROTECT)"

    TestDefinition ||--o{ SignalDefinition : "contains (PROTECT)"
    TestDefinition ||--o{ TestSection : "segments (PROTECT)"
    TestDefinition ||--o{ TestRun : "executes as (PROTECT)"

    MeasurementBatch ||--o{ DeviceRun : "groups (PROTECT)"
    DeviceRun ||--o{ TestRun : "records (PROTECT)"
    TestRun ||--o{ SignalTrace : "stores (CASCADE)"
    SignalDefinition ||--o{ SignalTrace : "typed by (PROTECT)"

    Algorithm ||--o{ ModelVersion : "versions (PROTECT)"
    ModelArtifact |o--o{ ModelVersion : "weights (PROTECT)"
    TestSection |o--o{ ModelVersion : "trained_for (SET_NULL)"

    TestSection ||--o{ SectionModelConfig : "configures (PROTECT)"
    ModelVersion ||--o{ SectionModelConfig : "runs in (PROTECT)"
    SectionModelConfig ||--o{ SectionModelInput : "binds (CASCADE)"
    SignalDefinition ||--o{ SectionModelInput : "mapped to (PROTECT)"

    AnalysisJob ||--o{ AnalysisJobDeviceSelection : "targets (CASCADE)"
    DeviceRun ||--o{ AnalysisJobDeviceSelection : "selected in (PROTECT)"
    AnalysisJob ||--o{ AnalysisJobTestSelection : "includes (CASCADE)"
    TestDefinition ||--o{ AnalysisJobTestSelection : "selected in (PROTECT)"
    AnalysisJob ||--o{ AnalysisJobTask : "plans (CASCADE)"

    AnalysisJobTask |o--o| AnalysisRun : "produces (PROTECT)"
    TestRun ||--o{ AnalysisRun : "analyzed by (PROTECT)"
    SectionModelConfig ||--o{ AnalysisRun : "snapshot of (PROTECT)"
    ModelVersion ||--o{ AnalysisRun : "executed with (PROTECT)"
    AnalysisRun ||--o{ WindowResult : "scores (CASCADE)"
```

## Workflow-to-Table Mapping

| Application Screen | Operational Behavior | Primary Tables |
| --- | --- | --- |
| **Users** | Manage active personnel accounts (`username` as personnel code). | `accounts_user` (`accounts.User`) |
| **Device types -> Test definitions -> Signal definitions** | Define device families, acquisition rates (`Hz`), and expected channels per test. | `device_types`, `test_definitions`, `signal_definitions` |
| **DAT file preview -> Import** | Preview validates without writes. Import uses per-file savepoints in one request transaction; successful files commit together into one `MeasurementBatch`. | `measurement_batches`, `device_runs`, `test_runs`, `signal_traces` |
| **Models** | Register LSTM-AE architecture, ordered input spec, and preprocessing recipe; upload and validate `.bin`/`.pt` weights on CPU. | `algorithms`, `model_versions`, `model_artifacts` |
| **Test definitions -> Sections** | Define `[start_sample, end_sample)` intervals, assign validated models, bind inputs to test signals, and configure dual thresholds, stride, batch size, and repeats. | `test_sections`, `section_model_configs`, `section_model_inputs` |
| **Serial batches -> Anomaly detection -> Report** | Queue durable batch jobs, execute inference across serials, store per-window scores, and serve read-only dashboards, PNG overlays, and PDFs. | `analysis_jobs`, `analysis_job_device_selections`, `analysis_job_test_selections`, `analysis_job_tasks`, `analysis_runs`, `window_results` |

## Detailed Table Catalog

### 1. Accounts (`backend/accounts/models.py`)

| Model | Table | Key Columns & Constraints |
| --- | --- | --- |
| `User` | `accounts_user` | Extends `AbstractUser` with `email = None` and `username` labeled `"personnel code"` (up to 150 chars, unique, `UnicodeUsernameValidator`). `REQUIRED_FIELDS = []`. |

### 2. Catalog & Measurements (`backend/devices/models.py`)

| Model | Table | Key Columns, Types & Constraints |
| --- | --- | --- |
| `DeviceType` | `device_types` | `id` (UUID PK), `name` (Text, non-whitespace check `device_types_name_check`). |
| `TestDefinition` | `test_definitions` | `id` (UUID PK), `name`, `device_type` (FK `PROTECT`), `sample_rate_hz` (`float`, `0 < rate < inf`). Unique `(device_type, name)`. |
| `SignalDefinition` | `signal_definitions` | `id` (UUID PK), `name`, `test` (FK `PROTECT`). Unique `(test, name)`. |
| `MeasurementBatch` | `measurement_batches` | `id` (UUID PK), `created_at` (server receipt time, non-editable), `recorded_by` (FK `User`, `PROTECT`). |
| `DeviceRun` | `device_runs` | `id` (UUID PK), `batch` (FK `PROTECT`), `device_type` (FK `PROTECT`), `serial_number` (`varchar(128)`, non-blank). Unique `(batch, device_type, serial_number)`. |
| `TestRun` | `test_runs` | `id` (UUID PK), `test` (FK `PROTECT`), `device_run` (FK `PROTECT`), `sample_rate_hz` (`float`, non-editable, copied from `test.sample_rate_hz` on creation), `executed_at` (DateTime), `flat_result_data` (nullable JSON validated by `FlatResultDataValidator`), `source_operator_name` (`varchar(255)`). Enforces `test.device_type_id == device_run.device_type_id` on insert. |
| `SignalTrace` | `signal_traces` | `id` (UUID PK), `test_run` (FK `CASCADE`), `signal_definition` (FK `PROTECT`), `samples` (PostgreSQL `ArrayField(FloatField)`). Unique `(test_run, signal_definition)`. |

> [!NOTE]
> A serial number can appear in multiple batches, and a single `DeviceRun` can contain repeated executions of the same `TestDefinition`. Deleting a `TestRun` via `DELETE /api/test-runs/{id}/` runs a cleanup check that removes its parent `DeviceRun` and `MeasurementBatch` if they no longer contain any runs.

### 3. Models & Section Configurations (`backend/algorithms/models.py`)

| Model | Table | Key Columns, Types & Constraints |
| --- | --- | --- |
| `Algorithm` | `algorithms` | `id` (UUID PK), `key` (`varchar(64)` unique, lowercase slug `^[a-z][a-z0-9_]*$`), `name` (`varchar(160)`). Migration `0001_initial` seeds `key="lstm_ae"`, `name="LSTM Autoencoder"`. |
| `ModelArtifact` | `model_artifacts` | `id` (UUID PK), `file` (`FileField(max_length=255)` unique, relative to `MEDIA_ROOT`), `size_bytes` (`PositiveBigIntegerField > 0`). No content hash column. |
| `ModelVersion` | `model_versions` | `id` (UUID PK), `algorithm` (FK `PROTECT`), `version` (`PositiveInteger >= 1`), `display_name` (`varchar(160)`), `trained_for` (nullable FK `TestSection`, `SET_NULL`), `architecture_params` (`jsonb` object), `input_spec` (`jsonb` object), `preprocessing` (nullable `jsonb` object), `weights` (nullable FK `ModelArtifact`, `PROTECT`), `weights_validated_at` (nullable DateTime, non-editable). Unique `(algorithm, version)`. Enforces `weights_validated_at IS NULL OR weights IS NOT NULL`. Custom permission: `algorithms.manage_models`. |
| `TestSection` | `test_sections` | `id` (UUID PK), `test` (FK `PROTECT`), `name` (`varchar(160)`), `position` (`PositiveInteger`), `start_sample` / `end_sample` (`PositiveBigInteger`, check `end_sample > start_sample`). Unique `(test, name)` and `(test, position)`. |
| `SectionModelConfig` | `section_model_configs` | `id` (UUID PK), `section` (FK `PROTECT`), `name` (`varchar(160)`), `model_version` (FK `PROTECT`), `threshold` (finite `>= 0`), `critical_threshold` (finite `>= threshold`), `stride` (`PositiveInteger >= 1`), `batch_size` (`PositiveInteger >= 1`), `inference_params` (`jsonb` object). Unique `(section, name)`. |
| `SectionModelInput` | `section_model_inputs` | `id` (UUID PK), `config` (FK `CASCADE`), `feature_name` (`varchar(160)`, trimmed), `signal` (FK `SignalDefinition`, `PROTECT`). Unique `(config, feature_name)`. Validates that `feature_name` is in `model_version.input_spec["features"]` and `signal.test_id == config.section.test_id`. |

### 4. Analysis Jobs & Saved Results (`backend/algorithms/models.py`)

| Model | Table | Key Columns, Types & Constraints |
| --- | --- | --- |
| `AnalysisJob` | `analysis_jobs` | `id` (UUID PK), `requested_by` (FK `User`, `PROTECT`), `generate_images` (bool), `generate_normal_images` (bool), `status` (`queued`, `running`, `completed`, `failed`, `interrupted`), `created_at`, `started_at`, `finished_at`, `heartbeat_at`. Indexed on `(status, created_at)`. |
| `AnalysisJobDeviceSelection` | `analysis_job_device_selections` | `job` (FK `CASCADE`), `device_run` (FK `PROTECT`). Unique `(job, device_run)`. |
| `AnalysisJobTestSelection` | `analysis_job_test_selections` | `job` (FK `CASCADE`), `test` (FK `PROTECT`), `test_name` (Text snapshot at queue time). Unique `(job, test)`. |
| `AnalysisJobTask` | `analysis_job_tasks` | `id` (UUID PK), `job` (FK `CASCADE`), `position` (`PositiveInteger`), `device_run` (FK `PROTECT`), `test` (FK `PROTECT`), `test_run` (nullable FK `PROTECT`), `config` (nullable FK `PROTECT`), `status` (`pending`, `running`, `succeeded`, `failed`, `missing_test`, `unconfigured`, `interrupted`), `error_message` (`varchar(255)`). Unique `(job, position)`. |
| `AnalysisRun` | `analysis_runs` | `id` (UUID PK), `job_task` (nullable OneToOne `PROTECT`), `test_run` (FK `PROTECT`), `config` (FK `PROTECT`), `model_version` (FK `PROTECT`), `threshold` (finite `>= 0`), `critical_threshold` (nullable finite `>= threshold`), `settings_snapshot` (`jsonb` object), `status` (`running`, `succeeded`, `failed`), `started_at`, `finished_at`, `error_message` (Text), `image` (`FileField` under `analysis-images/%Y/%m/`), `image_error` (bool). Enforces status/timestamp/error consistency (`analysis_runs_status_consistent`) and time order (`finished_at >= started_at`). |
| `WindowResult` | `window_results` | `analysis_run` (FK `CASCADE`), `start_sample` / `end_sample` (`PositiveBigInteger`, `end_sample > start_sample`), `score` (finite `>= 0`), `status` (`normal`, `anomaly`). Unique `(analysis_run, start_sample, end_sample)`. Exposes computed `severity` (`normal`, `warning`, `critical`, or legacy `anomaly` when `critical_threshold` is `NULL`) and `start_time_s` / `end_time_s` derived from `analysis_run.test_run.sample_rate_hz`. |

## Sample Units & Decision Semantics

- **Sample domains:** `TestSection` and `WindowResult` bounds use **original recording sample indices**. `Window size` and `SectionModelConfig.stride` count **processed samples** after any configured resampling. For example, a 24-sample window after resampling from 1,000 Hz to 500 Hz spans 48 ms (`48` original samples).
- **Dual thresholds:**
  - `score <= threshold`: `normal`
  - `threshold < score <= critical_threshold`: `anomaly` (severity `warning`)
  - `score > critical_threshold`: `anomaly` (severity `critical`)
- **Job vs. Task outcomes:** An `AnalysisJob` reaches `completed` once all tasks finish processing, even if individual tasks are `failed`, `missing_test`, or `unconfigured`. Failed or skipped tasks never count as healthy (`normal`) in serial summaries; a serial is `normal` only when **every** planned task has `status="succeeded"` and at least one scored window.

## Troubleshooting Common Data Issues

| Symptom | Root Cause & Verification |
| --- | --- |
| **DAT previews with warnings and won't import** | Check matching `DeviceType` name, unique matching `TestDefinition` and `SignalDefinition` names, non-empty finite signals, valid `flatResultDataTable` dimensions, and a timezone-aware ISO 8601 `date` string. |
| **Model cannot be assigned to a section** | Verify `ModelVersion` shows **Ready** (`weights_validated_at` is set), its `preprocessing` contains a `window` step, `input_spec.sample_rate_hz` matches the test rate (or a `resample` step is configured), and section length satisfies window size and `tail="reject"` alignment. |
| **Serial or test shows as unassessed** | Open the job's **Sections** tab to inspect task statuses (`missing_test`, `unconfigured`, `failed`, or `interrupted`). Failures often come from traces shorter than `TestSection.end_sample` or missing bound signals. |
| **Saved chart time axis looks scaled incorrectly** | Inspect `TestRun.sample_rate_hz`. Editing `TestDefinition.sample_rate_hz` is blocked when the definition has analysis sections; otherwise a rate change affects future recordings only and does not alter existing runs. |
| **Cannot delete a definition, batch, model, or section (`409 Conflict`)** | Most foreign keys use `on_delete=PROTECT`. Remove dependent runs, section configurations, or analyses first, or keep historical definitions intact. |
| **Cannot edit or delete a section/config (`409 Conflict`)** | `lock_test` prevents editing `TestSection` or `SectionModelConfig` records while an `AnalysisJob` referencing that `TestDefinition` is `queued` or `running`. |

## Source of Truth

- [backend/accounts/models.py](../../backend/accounts/models.py)
- [backend/devices/models.py](../../backend/devices/models.py)
- [backend/algorithms/models.py](../../backend/algorithms/models.py)
- [backend/algorithms/migrations/](../../backend/algorithms/migrations/) & [backend/devices/migrations/](../../backend/devices/migrations/)
