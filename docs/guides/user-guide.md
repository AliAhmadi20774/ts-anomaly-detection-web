# User Guide

This guide walks through the full operational workflow from catalog configuration and DAT file ingestion to section modeling, batch anomaly detection, and report exports.

> [!NOTE]
> The **Demo Pump Station** walkthrough values below refer to an external demo dataset (`PUMP-LOT-073.dat` and matching weights) that is not bundled in a fresh repository clone. For built-in synthetic `.dat` test files, see [DAT Format & Sample Data](../reference/dat-format.md#synthetic-sample-data-generators-backendsample_data).

## Workflow Overview

```mermaid
flowchart LR
    S1["1. Catalog Setup: Device Types, Tests, Signals"] --> S2["2. Preview & Import: .dat Batch"]
    S2 --> S3["3. Inspect Raw Data: Charts, Excel, PDF"]
    S2 --> S4["4. Define Sections: Sample Bounds"]
    S5["5. Register & Validate Model Weights"] --> S6["6. Configure Section Model & Thresholds"]
    S4 --> S6
    S6 --> S7["7. Run Batch Analysis & Inspect Reports"]
```

---

## 1. Sign In and Set Up the Catalog

Sign in with your personnel code and password. Administrators manage accounts under **Users**. Available menus and buttons reflect your Django permissions: for instance, viewing **Models** does not permit registering weights unless `algorithms.manage_models` is granted.

1. **Device types:** Select **New device type** and enter the exact `deviceSeries` string carried in your `.dat` files.
2. **Test definitions:** Select **New test**, pick the device type, and enter the exact `testName` and actual recorder acquisition rate in **Hz**. The importer copies this rate onto each `TestRun` at import time.
3. **Signal definitions:** Select **New signal**, choose the test definition, and register one entry per recorded channel name in that test.

### Demo Pump Station Reference Catalog

| Device type | Test | Acquisition rate | Signals |
| --- | --- | ---: | --- |
| `Demo Pump Station` | `Pump Load Cycle` | `1,000 Hz` | `current_a`, `voltage_v`, `speed_rpm`, `pressure_bar` |
| `Demo Pump Station` | `Pump Coastdown` | `1,000 Hz` | `current_a`, `voltage_v`, `speed_rpm`, `pressure_bar` |

---

## 2. Preview and Import DAT Files

1. Open **DAT file preview** (`/dat-preview`).
2. Select the target **Device type**, add up to `100` `.dat` files (`<= 32 MiB` per file, `<= 128 MiB` per upload), and click **Preview files**.
3. Inspect **Selection summary** and expand individual files to verify serial numbers, tests, sample counts, invalid (`NaN`/`Inf`) counts, and sample flat result rows:
   - **Ready:** Matches catalog definitions with no warnings.
   - **Warning:** Readable file, but missing a matching test/signal definition, operator name, or date, or containing invalid table dimensions or signal samples. Files with warnings will be **skipped** during import.
   - **Error:** Unreadable file, device type mismatch, duplicate signal names, overlong serial/operator name, or a supplied date that is invalid or has no time zone. See [DAT validation rules](../reference/dat-format.md#preview-vs-import-rules-datpreviewservice--datimportservice).
4. Click **Import N ready files**. When the **Batch imported** receipt appears, verify the counts and select **Open serial batch**. Importing the same files again creates a separate batch.

---

## 3. Inspect Raw Measurements

Open **Serial batches**, select a batch, and choose a serial and test to review metadata and `flatResultDataTable` summaries before running anomaly detection:

- **Plot signals:** Opens the interactive full-viewport waveform viewer. Toggle signals in the legend, zoom with scroll wheel or left-drag box, pan with right-drag or middle-click anchor, place `A`/`B` measurements with `Shift + Left-click`, annotate with drawing tools, or download a PNG screenshot. See [Frontend Architecture](../development/frontend.md#interactive-signal-chart-srccomponentssignalchart).
- **Excel:** Exports a multi-sheet `.xlsx` file for the selected test or **All tests**, including raw samples (un-downsampled) and parameter tables.
- **PDF report:** Opens a print-ready HTML view of test metadata and parameter tables; select **Save as PDF** in the browser print dialog. (For anomaly charts and scored windows, use the batch analysis PDF in Step 6.)

---

## 4. Define Test Sections

1. In **Test definitions**, open **Sections** for a test.
2. Inspect the **Reference signal preview** (populated from the latest recorded `TestRun` of that test). Click **Fullscreen** for detailed inspection.
3. Click **New section**, enter a name, an inclusive **Start sample**, and an exclusive **End sample** (`[start_sample, end_sample)`).
   - Section bounds always use **original recording samples** (at `1,000 Hz`, sample `2,048` corresponds to `2.048 s`). Verify recording trace lengths so sections stay within recorded samples.
4. To change the display and planning order, drag the section handles or use the up/down arrows, then click **Save order**. This changes ordering, not sample bounds. If the list was changed elsewhere, reload the current order before retrying.

### Demo Pump Station Sections

| Demo test | Section | Start sample | End sample (exclusive) |
| --- | --- | ---: | ---: |
| `Pump Load Cycle` | `Start and prime` | `0` | `2,048` |
| `Pump Load Cycle` | `Pressure hold` | `2,048` | `4,096` |
| `Pump Load Cycle` | `Step load` | `4,096` | `6,144` |
| `Pump Coastdown` | `Controlled coast` | `0` | `2,048` |
| `Pump Coastdown` | `Standby` | `2,048` | `4,096` |

---

## 5. Register a Model and Assign It to a Section

1. Open **Models** (`/models`) and click **New model version**.
2. Enter the LSTM autoencoder parameters (`hidden_size`, `num_layers`, `dropout`), input feature names in exact training order, expected model sample rate (`Hz`), and the ordered preprocessing recipe (`resample`, `normalize`, `window`). Optionally provide a display name and link the target `trained_for` section.
3. Select **Upload weights** (`<= 100 MiB`) and validate the checkpoint. Only versions showing **Ready** can be assigned to sections. (Legacy pre-loaded versions showing **Needs validation** can be validated in place.)
   - Model metadata and weights are immutable after validation; create a new version number to change architecture, preprocessing, or weights. Only `display_name` and `trained_for` can be edited via metadata.
4. In **Test definitions -> Sections**, expand a section and add a **Model configuration**:
   - Select a **Ready** model version.
   - Bind every trained input feature to a `SignalDefinition` of the same test.
   - Configure **Warning threshold** (`threshold`), **Critical threshold** (`critical_threshold >= threshold`), **Stride** (in **processed** samples after resampling), **Inference batch size**, and `reconstruction_repeats`.

### Example: Demo Pump Station (`Start and prime Legacy v11`)
- **Model version:** `hidden_size=16`, `num_layers=1`, `dropout=0`, feature `["current_a"]` at `500 Hz`, preprocessing: `resample (mean)` -> `window (size=24, tail="drop")`.
- **Section configuration:** Bind `current_a -> current_a`, `stride=16`, `batch_size=128`, `reconstruction_repeats=10`, warning threshold `0.73`, critical threshold `2.92`.

See [Algorithms & Preprocessing](../reference/algorithms-and-preprocessing.md) and [Model Storage & Registration](../operations/model-storage.md) for full details.

---

## 6. Run Batch Anomaly Detection and Review Results

1. Open a batch from **Serial batches** and click **Anomaly detection** (`/serial-batches/{batchId}/analysis`).
2. Select specific tests or check **All tests**, and choose optional image generation flags:
   - **Generate anomaly images** (on by default): renders Matplotlib comparison PNGs for anomalous sections.
   - **Generate normal images** (off by default): additionally stores PNGs for normal sections.
3. Click **Run analysis**. Jobs execute asynchronously in the backend—you can close the page and revisit past runs from **Batch analysis history**.
4. Inspect results across the tabs:
   - **Sections tab:** Shows task coverage (`succeeded`, `failed`, `missing_test`, `unconfigured`, `interrupted`). Expand evaluated rows to paginate scored windows (`start_sample`, `end_sample`, `score`, `severity`). A job marked **Completed** may still have skipped or failed tasks—verify **Sections** before assuming complete coverage.
   - **Report tab:** Lists every serial with whole-job summaries (`Anomaly`, `Normal`, `Unassessed`), search/status/test filters, sorting by serial or anomaly counts, and quick links to saved anomalous PNGs (opened links are tracked locally in browser storage).
   - **Serial Report view (`Open all charts`) & PDF download:** Displays interactive ECharts signal plots with yellow/red warning and critical interval overlays, section timelines, and a server-generated **PDF** download containing tabular results, merged intervals, and embedded anomalous comparison PNGs.

If expected results are missing, check [Database Troubleshooting](../architecture/database-models.md#troubleshooting-common-data-issues).
