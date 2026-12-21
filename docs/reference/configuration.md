# Configuration & Environment Reference

This reference documents all environment variables, Docker Compose files, proxy timeouts, and storage/upload limits across the repository.

## Environment Files

- [`.env.example`](../../.env.example) — Template for local development (`compose.yaml`, `compose.gpu.yaml`). Copy to `.env` (ignored by Git).
- [`.env.offline.example`](../../.env.offline.example) — Template for offline ARM64 DGX Spark deployments (`compose.offline.yaml`). Keep the live server `.env` outside the repository checkout with `0600` permissions.

## Environment Variables

### Django & Batch Worker (`backend/config/settings.py`)

| Variable | Default | Required in Prod | Description |
| --- | --- | --- | --- |
| `DJANGO_DEBUG` | `"true"` | Set `"false"` | Enables debug mode and dev fallback `SECRET_KEY`. |
| `DJANGO_SECRET_KEY` | `""` (dev fallback if `DEBUG=true`) | Yes | Raises `ImproperlyConfigured` if empty when `DJANGO_DEBUG=false`. |
| `DJANGO_ALLOWED_HOSTS` | `"localhost,127.0.0.1,backend"` | Recommended | Comma-separated allowed `Host` headers. |
| `DJANGO_MEDIA_ROOT` | `<repo>/backend/models` (`/app/models` in Docker) | Recommended | Filesystem root for uploaded weights and `analysis-images/`. |
| `ANALYSIS_BATCH_WORKERS` | `"1"` | Optional | Positive integer bounding concurrent section configuration groups per backend process. Read when a queued job starts. |

> [!NOTE]
> `ANALYSIS_BATCH_LEASE_SECONDS` defaults to `120` via `getattr(settings, "ANALYSIS_BATCH_LEASE_SECONDS", 120)` in `backend/algorithms/analysis_jobs/jobs.py` (it is a Django setting constant, not read from `os.environ` by default).

### PostgreSQL & Docker Compose

| Variable | Default | Description |
| --- | --- | --- |
| `PGHOST` | `"shared-postgres"` (`"postgres"` in offline Compose) | PostgreSQL host name. |
| `PGPORT` | `"5432"` | PostgreSQL TCP port. |
| `PGDATABASE` | `"anomaly_detection"` | Database name. |
| `PGUSER` | `"anomaly_app"` | Database role. |
| `PGPASSWORD` | *Required in Compose* | Role password (`pg_isready`/auth in Compose). |
| `PGSSLMODE` | `"prefer"` | `psycopg` SSL connection mode (`settings.py`). |
| `POSTGRES_NETWORK` | `"shared-postgres-network"` | External Docker network used by `compose.yaml`. |
| `POSTGRES_IMAGE` | `"postgres:17.11"` | PostgreSQL image tag in `compose.offline.yaml`. |
| `RELEASE_TAG` | *Required in offline Compose* | Image tag for `ts-anomaly-backend` and `ts-anomaly-frontend`. |
| `MODELS_DIR` | `"/srv/ts-anomaly/private/models"` | Host bind-mount path for `/app/models` in `compose.offline.yaml`. |
| `TORCH_INDEX_URL` | CPU wheel index (`compose.gpu.yaml`: `https://download.pytorch.org/whl/cu132`) | Docker build argument passed to `pip install` in `backend/Dockerfile`. |

### Frontend & Testing

| Variable | Default | Description |
| --- | --- | --- |
| `BACKEND_URL` | `"http://127.0.0.1:8000"` (`http://backend:8000` in Compose) | Target URL for Umi dev proxy (`frontend/config/proxy.ts`). |
| `UMI_ENV` | `"dev"` | Selects proxy config (`dev`, `test`, `pre`) in `frontend/config/config.ts`. |
| `E2E_BASE_URL` | `"http://127.0.0.1:3000"` | Target application URL for Playwright E2E (`frontend/playwright.config.ts`). |
| `E2E_BROWSER_CHANNEL` | `undefined` | Set to `chrome` to run Playwright against an existing Chrome installation. |

## Compose Files Overview

| File | Purpose | Exposed Ports / Network |
| --- | --- | --- |
| [compose.yaml](../../compose.yaml) | Local development stack (CPU PyTorch backend + Umi dev frontend). Connects to external `POSTGRES_NETWORK`. Mounts `./backend/models` -> `/app/models` and `./frontend/src`, `./frontend/config` for hot reload. | Backend `127.0.0.1:8000:8000`; Frontend `127.0.0.1:3000:8000` |
| [compose.gpu.yaml](../../compose.gpu.yaml) | Overlay for NVIDIA CUDA hosts (`-f compose.yaml -f compose.gpu.yaml`). Builds `:cuda` image with `TORCH_INDEX_URL` and reserves 1 NVIDIA GPU. | Inherits `compose.yaml` |
| [compose.offline.yaml](../../compose.offline.yaml) | Air-gapped ARM64 DGX Spark stack (`pull_policy: never`). Runs private `postgres` container + production Nginx frontend + CUDA GPU backend bound to host `MODELS_DIR`. | Frontend `127.0.0.1:3000:8000`; Postgres & Backend internal only |

## Proxy Timeouts & Upload Limits

| Component | Path / Setting | Limit |
| --- | --- | --- |
| [Umi dev proxy](../../frontend/config/proxy.ts) | All `/backend/` routes (`timeout` and `proxyTimeout`) | `120,000 ms` (120s) |
| Nginx release (`frontend/nginx.release.conf`) | `client_max_body_size` / `proxy_read_timeout` | `1g` / `120s` |
| DAT preview/import API | Batch / single `.dat` / decoded payload | `128 MiB` batch / `32 MiB` file / `64 MiB` decoded / max 100 files |
| Model weights upload API | `WeightsUploadSerializer` | `100 MiB` max file size |
| Django / API pagination | `StandardPagination`, `AnalysisPagination` | Default `50` items/page, max `100` |
