# Model Guide and Implementation Roadmap

The first release manages and runs the existing LSTM autoencoder (LSTM-AE). It supports creating a version, validating and attaching a checkpoint, assigning a ready version to a test section, and running batch analysis. Training remains outside the app. Add another algorithm only after the backend can validate its checkpoints and run and report its results.

## How the pieces fit

The [original Persian Word document](../legacy/output/documents/LSTM_Encoder_Decoder_FA.docx) explains the encoder, decoder, and linear output layer in the legacy implementation. The [backend guide](../backend/algorithms/README.md) describes the behavior of the web application.

| Component | Responsibility |
| --- | --- |
| [ModelVersion](../backend/algorithms/models.py) | Stores the version number, architecture, ordered input names, expected input rate, and preprocessing recipe. Version numbers are unique within each algorithm. |
| [ModelArtifact](../backend/algorithms/services/artifacts.py) | References the private checkpoint and its size. The LSTM-AE validator checks tensor names, shapes, data types, and finite values before attaching a new checkpoint. |
| [SectionModelConfig](../backend/algorithms/api/configuration_serializers.py) | Maps each model input to a signal from the test and defines thresholds, window stride, inference batch size, and reconstruction repeats. |
| [AnalysisRun and WindowResult](../backend/algorithms/services/inference.py) | Record the model version, a snapshot of the analysis settings, and each window's score and bounds. [Batch reports](../backend/algorithms/batch/reports.py) use these saved results. |

A section runs from an inclusive start sample to an exclusive end sample. The preprocessing recipe creates fixed-size windows within that section. The model receives a tensor shaped as `[batch, sample, feature]`. It reconstructs the sequence backward and returns it in the original order. When multiple reconstructions are requested, it averages them before calculating the mean squared error (MSE) for each window. MSE is an error score, not a probability of failure.

## Register and use a trained model

1. Collect the checkpoint and the settings used during training: `hidden_size`, `num_layers`, `dropout`, ordered input names, input rate, window settings, and fitted normalization coefficients if used. The checkpoint can verify the number of inputs; the training record supplies their names and order.
2. In **Models → New model version**, enter the training metadata. In **Preprocessing**, add and order the steps using the form. Include exactly one **Windowing** step. Add **Resampling** before it if training used resampling. The target is the model input rate. For normalization, enter the fitted coefficients in input order. Use **View details** to review what was saved.
3. Choose **Upload weights** to validate and attach a checkpoint. A version with a previously registered file may show **Needs validation**; choose **Validate weights** to check the stored file without uploading it again. Once the check succeeds, the version is **Ready**. Viewing Models requires `algorithms.view_modelversion`; creating, uploading, and validating also require `algorithms.manage_models`.
4. Open **Test Definitions → Sections**. Define the source sample range, choose a ready model version, and map each input to a test signal. Set the warning and critical thresholds, stride, batch size, and repeat count. The test rate is the rate of the recorded signal. If it differs from the model input rate, the recipe must contain compatible resampling.
5. Open **Serial batches → Anomaly detection** to run analysis and review the report. Create a new version whenever the weights, architecture, or input contract change. Changing a section's model assignment leaves previous reports tied to their original version and settings.

See the [weights storage guide](../backend/models/README.md) for file locations and backups. Before deploying to another environment, verify its migration state and review schema changes with the project owner. Back up both the database and `backend/models` before applying an approved migration.

## What has been verified

- The five existing LSTM-AE versions (6–10) passed checkpoint validation in the local environment. All five are ready and selectable in Sections. The five existing configurations and 310 saved analyses were preserved.
- One stored analysis per version was replayed without saving new results. All 63 window bounds and classifications per version matched the original report. Scores varied because the LSTM initializes recurrent states randomly. Replays with the same seed and settings produced identical scores in the same environment.
- The guided form passed a browser check with an isolated database: it rejected resampling after windowing, saved the reordered recipe, rejected duplicate versions and incompatible weights, and accepted the matching checkpoint. The new version was assigned in Sections and the batch report and signal chart opened with one evaluated test and zero failures. The two reported windows mapped back to source bounds `[0, 4)` and `[4, 8)` after resampling from 1,000 Hz to 500 Hz. The API allowed a read-only user to list versions but returned HTTP 403 for creation, upload, and validation.
- The registration-to-report workflow passed in an isolated browser test with generated weights and test data. API tests cover duplicate versions, invalid or incompatible weights, permissions, in-place validation, and the preservation of historical results after changing a section's model. The targeted API run passed 10 tests. An earlier full backend run passed 369 tests and skipped one.
- These checks establish that the software workflow works. They do not measure detection accuracy on labeled data.

Run the targeted backend suite against an isolated PostgreSQL instance using an account with permission to create a test database:

```powershell
docker compose exec -T backend python manage.py test algorithms.tests.test_model_management_api algorithms.tests.test_configuration_api --noinput
```

See the [backend development guide](../backend/README.md) before running tests against another environment.

## Next steps

- [x] Validate the existing versions locally and confirm they are selectable without recreating their records.
- [x] Add a guided preprocessing form, a read-only model details view, and searchable model and signal selection in Sections.
- [ ] Evaluate one selected model on labeled healthy and faulty runs. Compare the processed samples, window scores, and alert locations with the training reference when available.
- [ ] Set warning and critical thresholds on calibration data. Measure false alarms and detection on a separate labeled set. Record the model version, section settings, and dataset used.
- [ ] Review role permissions and verify restoration of the paired database and file backup in staging. Pilot version changes on one section before a broader rollout.
- [ ] Add UI for calibration and evaluation once the backend has a defined way to store or retrieve labels and evaluation results.

## Legacy import: one page for configuration and measurements

The proposed **Legacy import** page accepts a versioned JSON manifest, a checkpoint upload or a reference to a ready model version, and optional DAT files. A converter can extract the literal `CONFIG` value from [the legacy file](../legacy/src/config/global_config.py). It must never execute uploaded Python or open paths supplied by a config on the server. The page shows a preview first, then applies the approved changes and lists the resulting records and any rejected files.

| Source | Destination or use |
| --- | --- |
| Device and test keys, source sample rate, and explicit signal definitions or aliases | Device types, test definitions, and signal definitions |
| `sections_order`, `start`, and `end` | Section order and sample bounds, with an exclusive end |
| Checkpoint, architecture, ordered input names, model input rate, and preprocessing | One validated model version for each distinct checkpoint and input contract; reuse it across compatible sections |
| `threshold1`, `threshold2`, `step_window`, `batch_size`, reconstruction repeat count, and input mapping | Section model settings and signal bindings |
| DAT files | Measurement batches, device serials, test runs, raw traces and, where the format supplies them, execution date, source operator name, and result tables |
| Existing legacy reports and plots | Keep as reference files unless a separate history import can preserve the original run, model, thresholds, and results |

The checked-in config defines one device type, two tests, and 14 sections per test. All 28 sections share the same checkpoint. The backend validator accepted that file with one input, hidden size 300, one layer, and dropout 0.2. The legacy runner uses a 1 ms source interval and 1 ms mean resampling (1,000 Hz), a window of 50 samples, stride 25, and 10 reconstruction passes. The 1,000 Hz source rate is an assumption in the legacy runner; confirm that it matches the recorder before creating definitions. The loader selects `signal1` or `Signal1`; the checkpoint cannot tell which recorded signal either spelling represents. Current local definitions already have `device1 / test1` and `device1 / test2` at 1,000 Hz, but neither defines that signal. The existing model versions 6–10 use normalization and 48-sample windows, so the legacy sections must not be mapped to those versions by name alone.

The current DAT page can preview the legacy wire format, but [the importer](../backend/dat_imports/importer.py) accepts only the current format. An earlier audit, when the reader still used only the first device in each file, found 86 DAT fixtures under `legacy/data`: 74 decoded as legacy and contained 143 test entries with no recorded date or operator; 12 did not decode automatically. Some fixtures also had missing, empty, short, or non-finite signal data. The [DAT reader](../backend/dat_imports/reader.py) now reads every device in each file, and all devices must match the selected type for import. For old files, use a trusted metadata file that identifies each test run and provides its recorded date with timezone and its operator if available. Do not substitute the upload date or logged-in user for missing acquisition metadata. Preserve raw samples as recorded. The legacy loader pads short traces to `expected_len` for analysis, while the web runtime rejects a section that extends past the raw trace. Treat padding as an explicit analysis rule and compare behavior before claiming that reports match.

1. **Preview.** Show what will be created, reused, or blocked, with the reason and the affected file or record. For example, detect multiple device types with the same name, differences in section order or bounds, and unmapped signal names. Require an explicit choice for an ambiguous match; do not replace existing definitions, weights, or saved analyses. Validate a new checkpoint before marking its sections ready.
2. **Apply.** Recheck the preview before writing. Use the existing models and permissions. Save the configuration as a unit and clean up any newly staged weights if the write fails. If measurements are included, save them one file at a time and report partial success explicitly. Compare each decoded DAT's checksum and device/test indices to existing runs to flag repeated files in this workflow, without changing how the standalone DAT importer handles intentional repeats.
3. **Pilot.** In an isolated database, preview and apply one device, one test, one checkpoint, and one DAT with verified metadata. Compare raw samples and legacy versus web window bounds, scores, and classifications under controlled inference settings. Reapply the same package and check that it creates no duplicates. Include a format without dates, a multi-device file, a conflicting definition, and a user without permission.

No database schema change is planned for the preview. Before implementing the write step, decide which source can supply missing acquisition metadata and whether historical reports need to appear in the application's report pages.

## Before adding another algorithm

1. Define its input order and shape, architecture, preprocessing, checkpoint format, score, and classification rules. Keep valid and invalid checkpoint fixtures for tests.
2. Implement checkpoint validation and loading in [the runtimes package](../backend/algorithms/runtimes), using the [runtime contracts](../backend/algorithms/runtimes/contracts.py). Validate a checkpoint before attaching it.
3. Adapt batch execution and reporting to the algorithm's score and output. The existing path expects reconstruction and per-window MSE.
4. Expose the algorithm in the [backend registry](../backend/algorithms/runtimes/registry.py) and adapt the [Models](../frontend/src/pages/ModelManagement/index.tsx) and [Sections](../frontend/src/pages/TestDefinitions/SectionForms.tsx) forms to its settings only after the backend is ready.
5. Verify registration, invalid weights, permissions, section assignment, execution, and the original report after selecting another version.
