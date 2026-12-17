# User guide

This guide takes a recording from DAT import to an anomaly report. See the [project README](../README.md) to start the application. The **Demo Pump Station** example uses a separate set of demo DAT files and model weights; a fresh installation does not include those files or their configurations.

## 1. Sign in and set up the catalog

Sign in with an active account. An administrator manages accounts through **Users**. Menus and actions follow your permissions: for example, viewing **Models** does not give you permission to register weights, and viewing a batch does not give you permission to run analysis. If an expected action is missing, ask the administrator for access to that action.

1. In **Device types**, select **New device type**. Use the device series name in the DAT.
2. In **Test definitions**, select **New test**, choose the device type, and enter the test name and acquisition rate in Hz. Use the recorder's actual rate; the application copies this rate into each test run at import.
3. In **Signal definitions**, select **New signal** and create one entry per recorded channel in each test. Match the test and signal names in the DAT.

For Demo Pump Station, use the following definitions:

| Device type | Test | Acquisition rate | Signals |
| --- | --- | --- | --- |
| Demo Pump Station | Pump Load Cycle | 1,000 Hz | `current_a`, `voltage_v`, `speed_rpm`, `pressure_bar` |
| Demo Pump Station | Pump Coastdown | 1,000 Hz | `current_a`, `voltage_v`, `speed_rpm`, `pressure_bar` |

## 2. Preview and import DAT files

1. Open **Import DAT files**. Choose the device type, add the files for one batch, and select **Preview files**. To try the demo with one serial, use `PUMP-LOT-073.dat` from your demo data folder.
2. Review **Selection summary**. Expand a file to inspect its serials, tests, signals, date, and any warnings. If no files are ready, check the selected device type, catalog names, and acquisition dates (which need a time zone). The importer accepts the current DAT format.
3. Select **Import N ready files**. When the **Batch imported** receipt appears, verify the file, test run, and serial counts, then select **Open serial batch**. Importing the same files again creates a separate batch.

## 3. Inspect raw measurements

In **Serial batches**, open the batch, then choose a serial and test. Check the test metadata and flat results before configuring anomaly detection.

- **Plot signals** opens the interactive chart. Select a signal in the legend to show or hide it.
- **Excel** exports the selected test or all tests for that serial, including raw signal samples.
- **PDF report** opens a print-ready view of test metadata and result tables. Choose **Save as PDF** in the browser's print dialog. For anomaly results and charts, use the separate report in step 6.

## 4. Define test sections

In **Test definitions**, open **Sections** for the test. Check the **Reference signal preview** against the most recent recording. Use **Fullscreen** if you need a larger preview.

Select **New section** and enter a name, a start sample, and an exclusive end sample. Use original recording samples: at 1,000 Hz, sample 2,048 is at 2.048 seconds. Check the recording length before saving.

| Demo test | Section | Start sample | End sample (exclusive) |
| --- | --- | ---: | ---: |
| Pump Load Cycle | Start and prime | 0 | 2,048 |
| Pump Load Cycle | Pressure hold | 2,048 | 4,096 |
| Pump Load Cycle | Step load | 4,096 | 6,144 |
| Pump Coastdown | Controlled coast | 0 | 2,048 |
| Pump Coastdown | Standby | 2,048 | 4,096 |

## 5. Register a model and assign it to a section

1. In **Models**, select **New model version**. Enter the LSTM autoencoder architecture, input names in training order, model input rate, and preprocessing from the checkpoint's training setup. Use a new version when weights or inference settings stored on the model version change.
2. Select **Upload weights** and validate the checkpoint. It must show **Ready** to be used in a section.
3. In the **Sections** drawer, select the section name and add a model configuration. Choose the version, map each trained input to a test signal, and enter the warning and critical thresholds, stride, inference batch size, and reconstruction repeats. Use thresholds calibrated for that model and section. Window size and stride use processed samples, after any configured resampling.

For example, the Demo Pump Station **Start and prime Legacy v11** configuration uses the matching v11 checkpoint:

- **Model version:** hidden size 16, one LSTM layer, dropout 0, and one input (`current_a`) at 500 Hz. Set mean resampling before windowing. Use a 24-sample window and drop incomplete tails.
- **Section configuration:** map the `current_a` input to the recorded `current_a` signal. Use stride 16, inference batch size 128, 10 reconstruction repeats, warning 0.73, and critical 2.92.

See the [algorithm guide](../backend/algorithms/README.md#section-analysis-configuration) for preprocessing, scoring, and thresholds, and the [model storage guide](../backend/models/README.md) for checkpoint files.

## 6. Run anomaly detection and review the result

1. Open the batch and select **Anomaly detection**. Select one or more tests, or **All tests**, and choose whether to generate normal or anomaly images. For the first v11 smoke test, choose **Pump Load Cycle**.
2. Select **Run analysis**. You can leave the page and reopen the saved run from **Batch analysis history**. In **Sections**, inspect coverage and expand evaluated results to see the window scores. A completed job can still contain skipped or failed tasks, so check **Sections** before treating an entire serial as healthy.
3. In **Report**, filter serials by status or test. Select **Open all charts** for a serial and choose a test. The initial chart shows the signals used by the models; use the legend to turn on the other recorded channels. Review the marked anomaly intervals and use the serial PDF action when you need a report to share.

If the result is missing, check whether the recording contains the selected test, whether its sections have model configurations, and whether the recorded traces reach each section's end sample. For the relationships behind these screens, see [Database models](database-models.md). For debugging and tests, see [Development](development.md).
