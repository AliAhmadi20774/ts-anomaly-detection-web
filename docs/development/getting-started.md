# Getting Started & Local Development

Use this guide to set up a local development environment, understand the repository layout, and locate where code changes belong.

## Prerequisites

- **Docker Engine + Docker Compose** (recommended local workflow), with a reachable PostgreSQL instance and Docker network (`POSTGRES_NETWORK`).
- **For bare-metal local execution/testing without Docker:**
  - Python **3.13** (`backend/requirements.txt` and `backend/requirements-dev.txt`)
  - Node.js **>= 22.0.0** (`frontend/package.json`)
  - PostgreSQL **17** (or compatible) for Django DB-backed tests and backend runtime.

## Quick Start with Docker Compose

The base [compose.yaml](../../compose.yaml) connects `backend` (CPU PyTorch) and `frontend` (Umi dev server with hot reload) to an existing external PostgreSQL Docker network. The target database and role must already exist.

1. Copy `.env.example` to `.env` and configure database connectivity:
   ```powershell
   Copy-Item .env.example .env
   ```
   Set `POSTGRES_NETWORK`, `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, and `PGPASSWORD` in `.env`. See [Configuration & Environment](../reference/configuration.md).
2. Start the backend, run migrations, and start the frontend:
   ```powershell
   docker compose up -d --build backend
   docker compose exec backend python manage.py migrate
   docker compose up -d --build frontend
   docker compose ps
   ```
3. Create an initial superuser on a fresh database:
   ```powershell
   docker compose exec backend python manage.py createsuperuser
   ```
4. Open <http://localhost:3000> and sign in using the personnel code you created.

> [!TIP]
> On NVIDIA GPU development servers, stack [compose.gpu.yaml](../../compose.gpu.yaml). See [CPU & GPU Deployment](../operations/deployment-gpu.md).

## Running Services Outside Docker

### Backend (`backend/`)
From the repository root with a Python 3.13 virtual environment active:
```powershell
python -m pip install -r backend/requirements-dev.txt --extra-index-url https://download.pytorch.org/whl/cpu
```
Set database environment variables (`PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`) in the backend shell; unlike Compose, these commands do not load the repository `.env` for you. Then enter `backend/`:
```powershell
python manage.py migrate
python -m uvicorn config.asgi:application --host 127.0.0.1 --port 8000 --reload
```
Note that both `config/asgi.py` and `config/wsgi.py` launch the `batch-coordinator` daemon thread automatically. Avoid running multiple dev processes against the same database if you want single-process predictability, though `SKIP LOCKED` safely coordinates concurrent claims.

### Frontend (`frontend/`)
From `frontend/` in a separate PowerShell, with port `3000` free (stop here if it belongs to another instance; do not use that stack for tests):
```powershell
npm ci
$env:PORT = '3000'
$env:BACKEND_URL = 'http://127.0.0.1:8000'
npm start
```
Open <http://127.0.0.1:3000/user/login>. Umi proxies `/backend/` to the backend on port `8000` using [frontend/config/proxy.ts](../../frontend/config/proxy.ts). If you explicitly choose another free frontend port, use that frontend URL for `E2E_BASE_URL` too.

## Repository Map & Ownership

| Area | Primary Location | Key Responsibilities |
| --- | --- | --- |
| **Root Infrastructure** | [compose.yaml](../../compose.yaml), [compose.gpu.yaml](../../compose.gpu.yaml), [compose.offline.yaml](../../compose.offline.yaml) | Container builds, GPU reservation, offline Spark stack |
| **Auth & Personnel Accounts** | `backend/accounts/` | Custom `User` (personnel code), session/CSRF views, `SuperuserOnly` user management |
| **Catalog & Measurements** | `backend/devices/` | `DeviceType`, `TestDefinition`, `SignalDefinition`, `MeasurementBatch`, `DeviceRun`, `TestRun`, `SignalTrace` |
| **DAT Parsing & Import** | `backend/dat_imports/` | Protobuf schema (`proto/dat.proto`), gzip reader, preview/import services |
| **Algorithms & Batch Jobs** | `backend/algorithms/` | Model registry, preprocessing, PyTorch `lstm_ae`, sections, `batch-coordinator`, reports, PNG/PDF |
| **Synthetic DAT Generators** | `backend/sample_data/` | CLI tools to generate `.dat` test fixtures |
| **Health Endpoint** | `backend/health/` | Unauthenticated `GET /health` liveness check |
| **UI Routing & Permissions** | `frontend/config/routes.ts`, `frontend/src/access.ts` | Menu hierarchy, page guards, landing page resolution |
| **API Clients & Hooks** | `frontend/src/services/`, `frontend/src/hooks/` | `fetch` + CSRF wrapper (`client.ts`), cached test/signal loader (`useTestData.ts`) |
| **Signal Chart & Exports** | `frontend/src/components/SignalChart/`, `frontend/src/utils/` | ECharts viewer, measurement/drawing overlays, ExcelJS, HTML print PDF, Tehran calendar |
| **Page Views** | `frontend/src/pages/` | Catalog CRUD, DAT preview, model catalog, batch analysis workspace & reports |

## Regenerating Protobuf Bindings

If [backend/dat_imports/proto/dat.proto](../../backend/dat_imports/proto/dat.proto) changes, install `backend/requirements-dev.txt` (which includes `grpcio-tools`) and regenerate `dat_pb2.py` from `backend/`:
```powershell
python -m grpc_tools.protoc -I dat_imports/proto --python_out=dat_imports/proto dat_imports/proto/dat.proto
```

## Documentation Maintenance Policy

Keep documentation synchronized with behavioral, schema, API, or deployment changes:
- Update [REST API Reference](../reference/rest-api.md) when modifying serializers, filters, permissions, or endpoints.
- Update [Database Models](../architecture/database-models.md) alongside model migrations.
- Update [Configuration & Environment](../reference/configuration.md) when adding environment variables or Compose settings.
