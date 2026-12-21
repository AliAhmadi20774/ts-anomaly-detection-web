# DAT Format & Sample Data

The application ingests measurement recordings packaged as **gzip-compressed Protocol Buffers** (`.dat`) matching the current schema in [backend/dat_imports/proto/dat.proto](../../backend/dat_imports/proto/dat.proto).

## Protocol Buffers Schema

```protobuf
syntax = "proto3";

package anomaly_dat_current;

message Array_ProtoDevice {
    repeated ProtoDevice items = 1;
}

message GenericTableData {
    repeated string ColumnNames = 1;
    repeated string FlattendRows = 2;
    int32 ColumnCount = 3;
}

message ProtoDevice {
    string deviceSeries = 1;
    string serialNumber = 2;
    repeated ProtoTestResult testResult = 3;
}

message ProtoSignal {
    string name = 1;
    repeated double data = 2 [packed = false];
}

message ProtoTestResult {
    string testName = 1;
    string operatorName = 2;
    string date = 3;
    repeated ProtoSignal signals = 4;
    GenericTableData flatResultDataTable = 5;
}
```

Compiled Python bindings live at [backend/dat_imports/proto/dat_pb2.py](../../backend/dat_imports/proto/dat_pb2.py). Notice that the schema does **not** carry a `sample_rate_hz` field or physical unit field; sample rate comes from the matching `TestDefinition` in PostgreSQL at preview/import time.

## Upload Limits & Reader Validation (`DatReader`)

Implemented in [backend/dat_imports/reader.py](../../backend/dat_imports/reader.py) and [serializers.py](../../backend/dat_imports/serializers.py):

| Limit / Rule | Value |
| --- | --- |
| File extension | Must end with `.dat` (case-insensitive) |
| Files per request | Minimum `1`, maximum `100` |
| Total batch upload size | `128 MiB` (`128 * 1024 * 1024` bytes) across all files in one request |
| Compressed file size | `32 MiB` per `.dat` file |
| Decompressed Protobuf payload | `64 MiB` max; empty payloads rejected |
| Device & test content | At least one `ProtoDevice`, and at least one test containing signals, operator, date, or `flatResultDataTable` |
| Names (`deviceSeries`, `serialNumber`, `testName`, `signal.name`) | Required, non-whitespace, no ASCII control characters (`ord < 32`) |

## Preview vs. Import Rules (`DatPreviewService` & `DatImportService`)

### Preview (`POST /api/dat/preview/`)
Stateless inspection. Each uploaded file receives one status:
- **`error`**: Failed file extension, size limit, gzip/protobuf decode, invalid names, or `deviceSeries != selected_device_type.name` (or ambiguous duplicate `DeviceType` names in DB). Preview and Import also both reject duplicate signal names in one test, a serial longer than 128 characters, an operator name longer than 255 characters, or a supplied `date` that is not a timezone-aware ISO 8601 timestamp (e.g. `2026-11-20T10:30:00+03:30`). Missing date/operator metadata remains a warning, not an error. See the [preview](../../backend/dat_imports/preview.py) and [import](../../backend/dat_imports/importer.py) validation flows.
- **`warning`**: Readable file whose `deviceSeries` matches, but has one or more catalog/data warnings:
  - Device has zero tests.
  - No unique matching `TestDefinition` for `(device_type, testName)`.
  - A recorded signal has no unique matching `SignalDefinition` on that test.
  - Missing `operatorName` or missing `date`.
  - Test has zero signals, a signal has `0` samples, or any sample is `NaN` / `±Inf`.
  - `flatResultDataTable` has invalid column/cell dimensions (`ColumnCount < 0`, `len(ColumnNames) != ColumnCount`, or `len(FlattendRows) % ColumnCount != 0`).
- **`ready`**: Readable with zero warnings.

### Import (`POST /api/dat/import/`)
Processes each file under a savepoint in a single request transaction:
- Files with **`error`** fail without aborting valid files in the same upload.
- Files with **`warning`** are **`skipped`** (`test_runs: 0`) without writing records.
- Import re-runs the same validation; it does not depend on a prior Preview result. A database constraint violation while saving a file is reported as a per-file `error`.
- Successful files share one `MeasurementBatch` (`created_at` is the server receipt time; `recorded_by` is the requester). No batch is created if no file succeeds. If the database cannot finish the import, the endpoint can return `503`; check recent batches before retrying. Re-importing the same `.dat` file in another request creates a separate batch.
- Legacy non-current DAT files are not accepted for import.

## Synthetic Sample Data Generators (`backend/sample_data/`)

The repository includes CLI generators for local preview, import, and testing:

### Single-File Generator (`sample_data.generate_sample_dat`)
Generates `backend/sample_data/files/multi_signal_current.dat` (`device1`, serial `SN-MULTI-001`, tests `test1` and `test2`, `22,528` aligned samples per channel, `flatResultDataTable` with 12 columns and 20 summary rows):

| Test | Signal | Baseline + Waveform |
| --- | --- | --- |
| `test1` | `temperature_c` | `20 + 5 * step` |
| `test1` | `voltage_v` | `12 + sine` |
| `test1` | `pressure_kpa` | `100 + 3 * delayed_sine` |
| `test1` | `current_a` | `2 * delayed_step` |
| `test2` | `humidity_pct` | `40 + 20 * step` |
| `test2` | `vibration_mm_s` | `1.5 * sine` |
| `test2` | `flow_l_min` | `10 + 2 * delayed_sine` |
| `test2` | `speed_rpm` | `1500 * delayed_step` |

Run from `backend/` (with dependencies installed):
```powershell
python -m sample_data.generate_sample_dat
```
Supported CLI flags: `--output`, `--device-series`, `--serial-number`, `--tests`, `--operator`, `--date`, `--samples`, `--delay-samples`, `--sine-period`, `--step-level`, `--sine-amplitude`.

### Batch Generator (`sample_data.generate_sample_batch`)
Writes 6 distinct files (`SN-BATCH-001` through `SN-BATCH-006`) under `backend/sample_data/files/batch/` (overridable via `--output-dir`):

| File | Delay (samples) | Sine period | Step level | Sine amplitude |
| --- | ---: | ---: | ---: | ---: |
| `01_reference.dat` | 1,024 | 128 | 1.0 | 1.0 |
| `02_short_delay.dat` | 256 | 128 | 1.0 | 1.0 |
| `03_long_delay.dat` | 4,096 | 128 | 1.0 | 1.0 |
| `04_fast_sine.dat` | 1,024 | 64 | 1.0 | 1.0 |
| `05_slow_sine.dat` | 1,024 | 256 | 1.0 | 1.0 |
| `06_high_amplitude.dat` | 1,024 | 128 | 2.0 | 2.0 |

Run from `backend/`:
```powershell
python -m sample_data.generate_sample_batch
```

> [!TIP]
> To import the generated sample files without warnings, create device type `device1`, test definitions `test1` and `test2`, and register the four signal names listed above under each test first. Notice these synthetic waveforms are for import/chart verification, not labeled anomaly ground truth.
