# Algorithms App

Implements model version management, Schema 1 preprocessing, PyTorch inference runtimes, section configurations, durable PostgreSQL batch execution, and report generation.

## Code Layout

```text
algorithms/
├── api/             # HTTP ViewSets, serializers, permissions, and pagination
├── services/        # Weight validation, ModelLoader orchestration, ModelCache, SignalData, inference
├── analysis_jobs/   # Batch planner, SKIP LOCKED coordinator, parallel executor, PNG/PDF/report builders
├── preprocessing/   # Normalization, rational resampling, lazy windowing, and pipeline executor
├── runtimes/        # ModelRuntime/ReconstructionRuntime contracts, explicit registry, torch helpers, lstm_ae
├── management/      # CLI management commands (register_model_weights)
├── migrations/      # PostgreSQL schema migrations (keep validator/model paths stable)
├── tests/           # Subject-organized unit, integration, and migration tests
├── models.py        # Algorithm, ModelArtifact, ModelVersion, TestSection, SectionModelConfig, jobs & results
├── specifications.py# Framework-independent JSON validation rules
└── validators.py    # Migration-safe Django field validators
```

Package `__init__.py` files stay intentionally empty so tests and framework-independent preprocessing primitives can be imported without bootstrapping Django or PyTorch.

## Full Technical Documentation

Deep technical specifications have been consolidated into `docs/`:

- **[Algorithms, Preprocessing & Inference](../../docs/reference/algorithms-and-preprocessing.md)** — `ModelRuntime` / `ReconstructionRuntime` contracts, `lstm_ae` reverse autoregressive decoding, Schema 1 steps (`resample`, `normalize`, `window`), dual thresholds, and extending with new algorithms.
- **[Batch Execution & Reporting](../../docs/architecture/batch-execution.md)** — `AnalysisJob` planning, `batch-coordinator` lease/heartbeat recovery, cross-serial window batching, `ModelCache`, Matplotlib PNG overlays, and on-demand ReportLab PDFs.
- **[REST API Reference](../../docs/reference/rest-api.md)** — `/api/managed-models/`, `/api/model-versions/`, `/api/test-sections/`, `/api/section-configurations/`, `/api/analysis-jobs/`, and `/api/analysis-runs/`.
- **[Model Storage & Registration](../../docs/operations/model-storage.md)** — `MEDIA_ROOT` layout, upload vs. `register_model_weights` CLI, and version lifecycle states.
- **[Testing & Verification](../../docs/development/testing.md)** — Running standalone `unittest` suites, PyTorch/CUDA checks, and PostgreSQL integration tests.
