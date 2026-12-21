# Time-Series Anomaly Detection

A web application for importing device test recordings from `.dat` files, inspecting multi-channel signals, configuring section-based LSTM autoencoder models, and running asynchronous batch anomaly detection with interactive charts and PDF/Excel reports. Model training happens outside the application; the React/Umi Max interface communicates with a Django REST API backed by PostgreSQL and PyTorch.

## Quick Start (Local Docker)

Prerequisites: Docker with Compose and a PostgreSQL service reachable from Docker.

1. Copy [`.env.example`](.env.example) to `.env` and configure `POSTGRES_NETWORK`, `PGHOST`, `PGDATABASE`, `PGUSER`, and `PGPASSWORD` for an existing development database.
2. Start the backend, apply migrations, and start the frontend:

   ```sh
   docker compose up -d --build backend
   docker compose exec backend python manage.py migrate
   docker compose up -d --build frontend
   docker compose ps
   ```

3. On a fresh database, create an administrator account:

   ```sh
   docker compose exec backend python manage.py createsuperuser
   ```

4. Open <http://localhost:3000> and sign in.

The default build uses CPU PyTorch. For GPU servers, use [CPU & GPU Deployment](docs/operations/deployment-gpu.md); for air-gapped ARM64 servers, follow the [DGX Spark Runbook](docs/operations/deployment-spark.md).

## Documentation

Start at the **[Documentation Hub](docs/README.md)**. For a first pass through the repository, use the [Agent Walkthrough and Source Map](docs/development/agent-guide.md), then follow the [isolated login-to-PDF smoke test](docs/development/smoke-test.md) to check the backend with synthetic data.

| Category | Guide | Purpose |
| --- | --- | --- |
| **Guides** | [User Guide](docs/guides/user-guide.md) | Catalog setup, DAT preview/import, section bounds, model registration, and reports. |
| **Architecture** | [System Overview](docs/architecture/system-overview.md) | Container topology, same-origin proxy & CSRF auth, and app boundaries. |
| | [Database Models & Schema](docs/architecture/database-models.md) | PostgreSQL ER diagram, tables, constraints, and troubleshooting. |
| | [Batch Execution & Reporting](docs/architecture/batch-execution.md) | `SKIP LOCKED` job coordinator, lease recovery, batching, PNGs, and PDFs. |
| **Reference** | [REST API Reference](docs/reference/rest-api.md) | Endpoints, permissions, filters, pagination, and status codes. |
| | [DAT Format & Sample Data](docs/reference/dat-format.md) | Protobuf schema, validation limits, and synthetic `.dat` generators. |
| | [Algorithms & Preprocessing](docs/reference/algorithms-and-preprocessing.md) | Runtime contracts, LSTM-AE topology, Schema 1 preprocessing, dual thresholds. |
| | [Configuration & Environment](docs/reference/configuration.md) | Environment variables, Compose files, timeouts, and upload limits. |
| **Development** | [Getting Started](docs/development/getting-started.md) | Local Docker/bare-metal setup and repository ownership map. |
| | [Frontend Architecture](docs/development/frontend.md) | Umi Max routes, `SignalChart`, Excel/PDF exports, and timestamps. |
| | [Testing & Verification](docs/development/testing.md) | Unittest, PyTorch/CUDA, Django PostgreSQL, Vitest, and Playwright E2E checks. |
| **Operations** | [Model Storage & Registration](docs/operations/model-storage.md) | `MEDIA_ROOT` layout, UI upload vs. CLI registration, and backups. |
| | [CPU & GPU Deployment](docs/operations/deployment-gpu.md) | CUDA Compose overlay, PyTorch device placement, and GPU checks. |
| | [Offline DGX Spark Deployment](docs/operations/deployment-spark.md) | ARM64 image build, offline transfer, deployment, backup, and rollback. |

## Data and Model Files

Keep real `.dat` files, database dumps, trained model weights, generated diagnostic images, and secrets out of Git. Locally, Compose bind-mounts [`backend/models/`](backend/models/README.md) to `/app/models` for checkpoints and `analysis-images/`, while measurements, jobs, and window scores live in PostgreSQL. Always back up PostgreSQL and `MEDIA_ROOT` together.
