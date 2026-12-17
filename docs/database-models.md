# Database Models

A practical guide to where the application stores definitions, imported measurements, model settings, and anomaly results. The backend uses PostgreSQL. User and authentication tables are outside this guide.

## Follow the data

| In the app | What happens | Start here in the database |
| --- | --- | --- |
| **Device types → Test definitions → Signal definitions** | Define the device family, its tests and sample rates, and the channels each test can record. | `DeviceType`, `TestDefinition`, `SignalDefinition` |
| **DAT Preview → Import** | Preview validates files without writing measurement records. One import request creates one batch if at least one file succeeds. Files save independently, so a batch can contain the successful files even if others were skipped or rejected. | `MeasurementBatch`, `DeviceRun`, `TestRun`, `SignalTrace` |
| **Models → New model version** | Register the trained model's input order, sample rate, and preprocessing, then upload and validate its weights. | `ModelVersion`, `ModelArtifact` |
| **Test definitions → Sections** | Set sample boundaries. Add one or more model configurations per section, map each model input to a test signal, and set warning and critical thresholds. | `TestSection`, `SectionModelConfig`, `SectionModelInput` |
| **Serial batches → Anomaly detection** | Queue an analysis job for selected devices and tests. Reports read saved results without running inference again. | `AnalysisJob`, `AnalysisJobTask`, `AnalysisRun`, `WindowResult` |

## Definitions and recordings

Definitions describe what a test can record. Recordings contain the measurements for a particular serial and test execution.

| Model | PostgreSQL table | What it stores |
| --- | --- | --- |
| `DeviceType` | `device_types` | A device family, such as Demo Pump Station. |
| `TestDefinition` | `test_definitions` | A named test and its sample rate, under one device type. |
| `SignalDefinition` | `signal_definitions` | A named channel within one test, such as `speed_rpm`. |
| `MeasurementBatch` | `measurement_batches` | An import's receipt time (`created_at`) and the user who uploaded it (`recorded_by`). |
| `DeviceRun` | `device_runs` | One device type and serial number within a batch. |
| `TestRun` | `test_runs` | One execution on a device: acquisition time (`executed_at`), source operator, flat results, and the sample rate copied from the test definition at import. |
| `SignalTrace` | `signal_traces` | The full sample array for one channel in one test run. |

A serial can occur in multiple batches, and a device run can include repeated executions of the same test. Use the batch and test run IDs when looking up a specific recording. Reimporting the same DAT in another request creates a separate batch.

## Models and section settings

| Model | PostgreSQL table | What it stores |
| --- | --- | --- |
| `Algorithm` | `algorithms` | The algorithm family used to select the runtime, such as `lstm_ae`. |
| `ModelArtifact` | `model_artifacts` | A checkpoint's file reference and size. The checkpoint bytes live in file storage. |
| `ModelVersion` | `model_versions` | The trained version's architecture, ordered inputs, expected sample rate, preprocessing, and weights validation timestamp. |
| `TestSection` | `test_sections` | A named interval in a test definition, with inclusive start and exclusive end sample indices. |
| `SectionModelConfig` | `section_model_configs` | A model version assigned to a section, with thresholds, stride, and execution settings. |
| `SectionModelInput` | `section_model_inputs` | The mapping from one trained input name to a signal defined for that test. |

**Sample units:** Section bounds and saved result bounds use original recording samples. Window size and stride use samples after preprocessing and any configured resampling. For example, a 24-sample window after resampling from 1,000 Hz to 500 Hz covers 48 ms. Chart times for saved bounds use the test run's original sample rate.

## Jobs and saved results

| Model | PostgreSQL table | What it stores |
| --- | --- | --- |
| `AnalysisJob` | `analysis_jobs` | A queued request, its progress state, and image generation options. |
| `AnalysisJobDeviceSelection` | `analysis_job_device_selections` | The device runs targeted by the job. This links jobs to batches through the selected devices. |
| `AnalysisJobTestSelection` | `analysis_job_test_selections` | The test definitions selected for a job and their names at queue time. |
| `AnalysisJobTask` | `analysis_job_tasks` | A planned execution for one test run and configuration, or a recorded gap for a missing test or missing configuration. |
| `AnalysisRun` | `analysis_runs` | One execution, including the model version, settings snapshot, thresholds, outcome, and optional diagnostic PNG reference. |
| `WindowResult` | `window_results` | One scored window: its original sample bounds, score, and stored normal/anomaly status. |

A job can be **Completed** even if some tasks failed or were skipped. Those tasks do not count as healthy results. A window is anomalous when its score is strictly greater than the saved warning threshold and critical when it also strictly exceeds the saved critical threshold. Changing a configuration affects later analyses; existing runs keep their saved scores and thresholds.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| DAT previews but won't import | Check that it uses the current supported DAT format, that device, test, and signal names match the definitions, and that the acquisition date includes a time zone. |
| A model can't be selected for a section | Check that its weights show **Ready** in **Models**. Verify the signal mappings for each trained input before running analysis. |
| A serial or test has no result | Open the job's **Sections** tab. Check whether the test is missing, has no configuration, or failed during execution. For failures, check section bounds against trace length and confirm the mapped signals are present. |
| A saved chart's time looks wrong | Check `TestRun.sample_rate_hz`. Editing the definition's rate does not change the rate already stored on imported runs. |
| A definition or model can't be deleted | Check which recordings, configurations, or analyses still reference it. Django blocks deletion when a protected reference still exists. |

## Source of truth

Use the Django models and their migrations for exact column types, defaults, constraints, and delete behavior.

- [Definitions and recorded measurements](../backend/devices/models.py)
- [Model registry, sections, jobs, and analysis results](../backend/algorithms/models.py)
- [DAT import rules](../backend/dat_imports/importer.py)
- [Analysis jobs](../backend/algorithms/analysis_jobs/jobs.py) and [saved reports](../backend/algorithms/analysis_jobs/reports.py)
