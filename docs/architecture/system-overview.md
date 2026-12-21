# System Overview

Time-Series Anomaly Detection is composed of a **React / TypeScript SPA** (`frontend/`), a **Django REST Framework ASGI backend** (`backend/`) with an embedded batch analysis worker, a **PostgreSQL** database, and a **private filesystem store** (`MEDIA_ROOT`) for model checkpoints and diagnostic plot images.

## Container & Request Topology

```mermaid
flowchart LR
    Browser["Browser Client"]

    subgraph Edge["Frontend Container (port 3000 -> 8000)"]
        UI["React 19 + Umi Max 4 + Ant Design 6 + ECharts 6"]
        Proxy["Umi Dev Proxy / Nginx Reverse Proxy"]
    end

    subgraph Backend["Backend Container (port 8000)"]
        ASGI["Uvicorn + Django ASGI/WSGI"]
        API["DRF REST API (/api/*, /health)"]
        Worker["Embedded Daemon Thread (batch-coordinator)"]
        PyTorch["PyTorch Runtime (CPU or CUDA GPU)"]
    end

    subgraph Storage["Persistence Layer"]
        PG[("PostgreSQL (Definitions, Traces, Jobs, Results)")]
        FS[("Private Storage (/app/models -> backend/models)")]
    end

    Browser -->|"HTTP :3000 (/ and /backend/*)"| Edge
    UI -->|"/backend/api/* (same-origin cookies)"| Proxy
    Proxy -->|"Strips /backend prefix (Host preserved)"| ASGI
    ASGI --> API
    ASGI -->|"Starts on boot"| Worker
    API -->|"ORM / Row Locks"| PG
    API -->|"Read PNG / Write Weights"| FS
    Worker -->|"SKIP LOCKED Claim & Heartbeat"| PG
    Worker -->|"Load Checkpoints & Save PNGs"| FS
    Worker --> PyTorch
```

### Why `/backend` Uses a Same-Origin Reverse Proxy

The browser always talks to the frontend origin (`http://localhost:3000` locally or `http://127.0.0.1:3000` on Spark). API requests go to `/backend/api/...`:

- **In development:** [frontend/config/proxy.ts](../../frontend/config/proxy.ts) strips `/backend` and forwards to `BACKEND_URL` (`http://127.0.0.1:8000` or `http://backend:8000` in Compose) with `changeOrigin: false` so Django sees the browser's `Host` header.
- **In production/offline release:** [frontend/nginx.release.conf](../../frontend/nginx.release.conf) serves the built bundle from `/usr/share/nginx/html` and proxies `/backend/` to `http://backend:8000/` with `proxy_set_header Host $http_host`, `client_max_body_size 1g`, and `proxy_read_timeout 120s`.

This design avoids Cross-Origin Resource Sharing (CORS) complexity and allows Django's `SessionAuthentication` (`sessionid`) and CSRF protection (`csrftoken` cookie + `X-CSRFToken` header) to operate strictly on same-origin requests.

## Backend Modular Architecture

The Django project in [backend/config/](../../backend/config/settings.py) organizes functionality into five applications and one sample data generator package:

```mermaid
flowchart TD
    Config["config (settings, urls, asgi, wsgi)"]
    Accounts["accounts (Custom User by personnel code, Auth & User APIs)"]
    Devices["devices (Catalog definitions, Batches, DeviceRun, TestRun, SignalTrace)"]
    DatImports["dat_imports (Gzip + Protobuf parser, Preview & Import APIs)"]
    Algorithms["algorithms (Models, Preprocessing, Runtimes, Sections, Batch Jobs, Reports)"]
    Health["health (GET /health liveness probe)"]
    SampleData["sample_data (Synthetic DAT CLI generators)"]

    Config --> Accounts
    Config --> Devices
    Config --> DatImports
    Config --> Algorithms
    Config --> Health

    DatImports -->|"Creates batches, runs, traces"| Devices
    Algorithms -->|"References TestDefinition & SignalDefinition"| Devices
    Algorithms -->|"Loads traces for inference & reports"| Devices
    SampleData -->|"Uses dat_pb2 schema"| DatImports
```

### Internal Structure of `algorithms`

Because `algorithms` covers model lifecycle, signal mathematics, inference, queuing, and reporting, it separates responsibilities into focused packages:

| Package / Module | Responsibility |
| --- | --- |
| `algorithms/api/` | DRF ViewSets, serializers, query validation, pagination, and permission classes. |
| `algorithms/services/` | Model loading (`loading.py`), artifact registration (`artifacts.py`), version readiness (`model_versions.py`), process-local `ModelCache` (`model_cache.py`), immutable `SignalData` loader (`signal_data.py`), and single-section inference (`inference.py`). |
| `algorithms/preprocessing/` | Framework-independent normalization (`normalization.py`), rational resampling (`resampling.py`), lazy windowing (`windowing.py`), and ordered recipe executor (`pipeline.py`). |
| `algorithms/runtimes/` | `ModelRuntime` / `ReconstructionRuntime` contracts (`contracts.py`), explicit algorithm dispatch (`registry.py`), CUDA/CPU selection (`torch_device.py`), batch inference runner (`torch_inference.py`), and LSTM-AE implementation (`lstm_ae.py`). |
| `algorithms/analysis_jobs/` | Execution planner & cross-serial batcher (`execution.py`), DB-backed worker loop (`jobs.py`), snapshot label annotations (`labels.py`), saved report builders (`reports.py`), Matplotlib plot renderer (`images.py`), and ReportLab PDF builder (`pdf.py`). |
| `algorithms/specifications.py` | Framework-independent JSON schema validators shared by Django models and preprocessing execution. |
| `algorithms/validators.py` | `@deconstructible` Django field validators kept stable for database migrations. |

## Core Architectural Principles

1. **External Training, Internal Inference:** Models are trained externally and registered with explicit architecture parameters, ordered feature names, expected sample rate, and preprocessing steps. The application validates checkpoint structure on CPU using `torch.load(..., map_location="cpu", weights_only=True)` before allowing section assignment.
2. **Original Samples vs. Processed Samples:**
   - `TestSection` bounds (`[start_sample, end_sample)`), `WindowResult` bounds, and report time axes always use the **original recording's sample domain** and the `sample_rate_hz` snapshotted onto `TestRun` at import time.
   - `window.size` and `SectionModelConfig.stride` operate in **processed samples** (after any resampling declared in `ModelVersion.preprocessing`).
3. **Immutable Execution Snapshots:**
   - `TestRun.sample_rate_hz` copies `TestDefinition.sample_rate_hz` at import time so editing a definition never alters past test timing.
   - `AnalysisJobTestSelection.test_name` captures selected test names when a job is queued.
   - `AnalysisRun.settings_snapshot` freezes section bounds, model metadata, ordered signal bindings, thresholds, stride, batch size, inference parameters, and scoring rules at execution time. Reports and PDFs read these snapshots rather than mutable live settings.
4. **Private File Storage:** `ModelArtifact` checkpoints (`<algorithm_key>/v<version>/weights.bin`) and optional diagnostic PNGs (`analysis-images/%Y/%m/<analysis_id>.png`) reside in `DJANGO_MEDIA_ROOT` (`/app/models` in Docker) and are never exposed via public static media URLs. Image downloads are authenticated and scoped to a specific `AnalysisJob`.
5. **Authentication & Authorization Model:**
   - Users authenticate by **personnel code** (`accounts.User.username`; email is removed) via session cookies and CSRF tokens.
   - Backend ViewSets enforce granular Django model/custom permissions (`devices.view_*`, `algorithms.manage_models`, `algorithms.add_analysisjob`, etc.).
   - Note that the built-in `/api/users/` management endpoint (`UserViewSet`, restricted to `SuperuserOnly`) creates and updates accounts with `is_staff=True` and `is_superuser=True`. Fine-grained permission sets can still be assigned via Django Admin (`/admin/`) if non-superuser roles are configured later.
