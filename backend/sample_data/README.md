# Synthetic DAT Sample Generators

Generates gzip-compressed Protocol Buffers (`.dat`) test files matching `dat_imports/proto/dat.proto` for local DAT preview, import, and charting tests.

## Quick Usage

From `backend/` (with `requirements.txt` installed):

```powershell
# Single synthetic file: backend/sample_data/files/multi_signal_current.dat
python -m sample_data.generate_sample_dat

# Six batch scenario files under backend/sample_data/files/batch/
python -m sample_data.generate_sample_batch
```

Register `device1`, test definitions `test1` and `test2`, and their four channels per test before importing to avoid catalog warnings.

See **[DAT Format & Sample Data](../../docs/reference/dat-format.md)** for the complete Protobuf schema, upload/validation rules, sensor profiles, and all CLI flags (`--help`).
