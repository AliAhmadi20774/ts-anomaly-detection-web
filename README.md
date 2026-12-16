# Time-Series Anomaly Detection

A web platform for analyzing device test signals and detecting anomalies, with support for multiple models, sensors, and features planned.

## Goals

- Separate the frontend from an object-oriented Python backend built with Django and Django REST Framework (DRF).
- Build a React/TypeScript interface using an open-source admin template; Ant Design Pro is the proposed starting point.
- Support interchangeable detection models, starting with an LSTM autoencoder.
- Extend analysis to multiple sensors and derived features.
- Provide interactive signal charts, configurable analysis, and comparison of models and runs.
- Run the application and its services with Docker Compose.

## Current Status

The Django and DRF backend, React frontend, PostgreSQL setup, health endpoint, and API are working together. Current-format DAT files can be previewed and imported. Each import request creates one measurement batch with device serials, tests, and signal traces. The batch has one receipt timestamp; each test retains its own execution timestamp. Imported test runs store their complete signal samples and flat results; the serial-batches page shows batches, serials, tests, and parameter tables. The same DAT may be imported again as a separate batch.

See the [DAT import data model](docs/dat-import-schema.md) for the database fields and relationships.

The serial-details toolbar plots signals in a zoomable dialog. Excel exports the selected test or all tests, including metadata, parameter tables and raw samples. PDF provides metadata and parameter tables without charts. Measurement data is cached, and signal samples load on demand.

The batch-details **Anomaly detection** action opens a full-page workspace for one, several or all tests defined for the device types in that batch. Parallel analysis shares loaded signals and models. The dashboard follows the legacy report's serial status, coverage, highlights and filters. Each serial opens a separate report inside the app, with a compact test selector and a large signal plot showing section names, boundaries and warning/critical intervals. Reports never rerun inference. Progress and history survive leaving the page. Optional PNG generation saves input/reconstruction plots and window scores during the original execution.

Serial details and anomaly reports use one shared signal chart, including mouse navigation, measurements, drawing and PNG screenshots. Standalone analysis execution is currently unavailable; saved section details are accessible from batch results.

In **Test Definitions → Sections**, define each section by its start sample and
exclusive end sample, and preview the boundaries against the latest recorded test.
Save a section first, then add one or more model configurations. Each configuration
selects a ready model version, maps its input features to test signals, and
sets warning and critical thresholds. Changes are blocked while a batch analysis
for the test is queued or running.

Development proceeds in small, explained steps, keeping the code simple, readable, and maintainable.

See [backend development](backend/README.md) for test organization and commands.
The default Docker build uses CPU for development; the
[GPU server overlay](backend/README.md#cpu-and-gpu-deployment) enables CUDA without
changing model files or database records.

## Model files

See the [model guide and implementation roadmap](docs/model-roadmap-fa.md)
for the current workflow, deployment checklist, and steps for adding algorithms.

In **Models → New model version**, enter the version number, trained LSTM-AE
architecture, input names in training order, sample rate and preprocessing
steps. Use **Upload weights** to validate the checkpoint and make the version
available in Sections. For new settings or weights, create a new version.
Listing models requires `algorithms.view_modelversion`; registration also
requires `algorithms.manage_models`.

Use the Models filters to find versions by current section use, status, name,
version or input. The **Used in** count opens the full section paths. **Edit
details** lets model managers set a display name and an optional **Trained for**
section independently of the sections that currently use the model.

New uploads go to `backend/models/<algorithm>/v<version>/weights.bin`.
Docker Compose mounts `./backend/models` at `/app/models` in the backend,
so local files are visible inside Docker. The database keeps the relative file
path for each version, including the existing paths of legacy weights.

See [the model storage walkthrough](backend/models/README.md) for the folder layout,
the local-to-container mapping and registration steps. Model binaries are ignored
by Git and should be backed up together with the database.

## Frontend code layout

- `src/components/SignalChart/`: shared chart, drawing, measurements, sampling and screenshots.
- `src/hooks/useTestData.ts`: cached measurement loading shared by pages.
- `src/pages/SerialDetail/`: serial measurements and export actions.
- `src/pages/BatchAnalysis/`: batch execution, progress and section results.
- `src/pages/BatchAnalysis/reports/`: report table, serial report page and chart data adapter.
- `src/services/` and `src/utils/`: API clients and general helpers.
