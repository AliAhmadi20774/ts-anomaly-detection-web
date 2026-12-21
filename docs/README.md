# Time-Series Anomaly Detection Documentation

Welcome to the documentation for **Time-Series Anomaly Detection** (`ts-anomaly-detection-web`), a full-stack web platform for importing device test recordings (`.dat`), inspecting multi-channel time-series signals, configuring trained LSTM autoencoder checkpoints, and running asynchronous batch anomaly detection with interactive visual reports and PDF/Excel exports.

> [!NOTE]
> Model training happens **outside** this application. The platform manages test catalogs, DAT ingestion, model metadata and checkpoint validation, section-level inference configuration, asynchronous batch execution, and historical reporting.

> [!IMPORTANT]
> This documentation covers the reviewed workspace behavior. The documentation-only commit does not ship the matching implementation changes for stricter DAT validation and permissions, section reordering, artifact recovery, or report refresh behavior. Use a checkout that contains those implementation changes when running the smoke test or checking those contracts.

## Quick Navigation by Role

| Role | Start with | Then read |
| --- | --- | --- |
| **Test Engineer / Operator** | [User Guide](guides/user-guide.md) | [DAT Format & Sample Data](reference/dat-format.md) |
| **Coding Agent / New Contributor** | [Agent Walkthrough and Source Map](development/agent-guide.md) | [Isolated Login-to-PDF Smoke Test](development/smoke-test.md), [Testing & Verification](development/testing.md) |
| **Software Developer** | [System Overview](architecture/system-overview.md) | [Getting Started](development/getting-started.md), [REST API Reference](reference/rest-api.md), [Frontend Architecture](development/frontend.md), [Testing Guide](development/testing.md) |
| **ML / Algorithm Engineer** | [Algorithms & Preprocessing](reference/algorithms-and-preprocessing.md) | [Model Storage & Registration](operations/model-storage.md), [Batch Execution & Reporting](architecture/batch-execution.md) |
| **DevOps / Platform Engineer** | [Configuration & Environment](reference/configuration.md) | [CPU & GPU Deployment](operations/deployment-gpu.md), [Offline DGX Spark Runbook](operations/deployment-spark.md) |

## Documentation Structure

### Guides
- [User Guide](guides/user-guide.md) — End-to-end operational workflow from sign-in and catalog setup through DAT import, section definition, model registration, batch execution, and report export.

### Architecture
- [System Overview](architecture/system-overview.md) — High-level container topology, same-origin proxy & CSRF authentication, Django app boundaries, and immutable snapshot design.
- [Database Models & Schema](architecture/database-models.md) — PostgreSQL entity-relationship diagram, table specifications, constraints, deletion protection, and troubleshooting.
- [Batch Execution & Reporting](architecture/batch-execution.md) — Database-backed coordinator (`SKIP LOCKED`), lease/heartbeat recovery, cross-serial inference batching, diagnostic PNG generation, and on-demand PDF rendering.

### Technical Reference
- [REST API Reference](reference/rest-api.md) — Complete HTTP endpoint catalog, authentication/CSRF flow, permissions matrix, query filters, pagination, and status codes.
- [DAT Format & Sample Data](reference/dat-format.md) — Protocol Buffers schema (`dat.proto`), gzip/size limits, preview vs. import rules, `flatResultDataTable` format, and synthetic generators.
- [Algorithms & Preprocessing](reference/algorithms-and-preprocessing.md) — Runtime contracts (`ModelRuntime`, `ReconstructionRuntime`), LSTM-AE architecture and reverse decoding, Schema 1 preprocessing pipeline, dual thresholds, and extending with new algorithms.
- [Configuration & Environment](reference/configuration.md) — Environment variables, Docker Compose overlays, Django settings, Umi proxy timeouts, and upload/storage limits.

### Development
- [Agent Walkthrough and Source Map](development/agent-guide.md) — End-to-end data flow, source and test entry points, and the invariants to preserve.
- [Isolated Login-to-PDF Smoke Test](development/smoke-test.md) — Runnable backend check using a generated DAT, synthetic CPU checkpoint, and a disposable database.
- [Getting Started](development/getting-started.md) — Repository layout, Docker vs. bare-metal local setup, and code ownership map.
- [Frontend Architecture](development/frontend.md) — Umi Max routes, permission guards, `SignalChart` interactive controls, Excel/PDF client exports, and date/time formatting.
- [Testing & Verification](development/testing.md) — Full check matrix across Python `unittest`, PyTorch/CUDA tests, Django PostgreSQL tests, Vitest browser tests, Playwright E2E, Biome, and TypeScript.

### Operations
- [Model Storage & Registration](operations/model-storage.md) — Private `MEDIA_ROOT` layout, UI upload vs. CLI `register_model_weights`, validation states, backups, and network mounts.
- [CPU & GPU Deployment](operations/deployment-gpu.md) — CPU default build vs. CUDA GPU Compose overlay (`compose.gpu.yaml`), PyTorch device selection, and runtime verification.
- [Offline Deployment on NVIDIA DGX Spark](operations/deployment-spark.md) — Air-gapped ARM64 image build, SHA-256 verification, database migration, live health/CUDA checks, backup, and rollback runbook.
