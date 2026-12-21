# Testing & Verification

This guide lists every automated check available across the backend and frontend and explains what each suite requires (standard library only, PyTorch, PostgreSQL, or a browser).

## Verification Matrix

| Scope | Command (working directory) | External Dependencies | What It Verifies |
| --- | --- | --- | --- |
| **Preprocessing (no Django/DB)** | `python -m unittest ...` (`backend/`) | None (stdlib only) | Normalization, windowing, rational resampling, preprocessing pipeline |
| **PyTorch Runtime & Loader (no Django/DB)** | `python -m unittest ...` (`backend/`) | `torch`, `numpy` (optional CUDA GPU) | Device selection, checkpoint validation, `prepare_inputs`, reverse decoding & MSE scoring |
| **Full Backend Django Suite** | `python manage.py test --noinput` (`backend/`) | Disposable PostgreSQL instance | All app models, migrations, APIs, DAT import, model cache, batch worker, PDF/PNG rendering |
| **Django System Check** | `python manage.py check` (`backend/`) | Settings/installed packages | Django model/URL/configuration integrity |
| **Frontend Type Check & Lint** | `npm run lint` (`frontend/`) | Node.js >= 22 | Biome lint (`biome lint`) + TypeScript (`tsc --noEmit`) |
| **Frontend Health Audit** | `npm run doctor` (`frontend/`) | Node.js >= 22 | `react-doctor` static checks (`doctor.config.json`) |
| **Frontend Unit Tests** | `npm test` (`frontend/`) | Vitest + Playwright browser | Component/access/client/preprocessing unit specs |
| **Frontend Production Bundle** | `npm run build` (`frontend/`) | Node.js >= 22 | Full Umi Max production build (`dist/`) |
| **Frontend E2E Suite** | `npm run e2e` (`frontend/`) | Running stack + Playwright/Chrome | Full UI workflows (some specs stub APIs, others hit live API) |

---

## Backend Testing Details (`backend/`)

Each Django app stores tests in a `tests/` package named `test_<subject>.py`. Keep `tests/__init__.py` empty so importing a package never eagerly executes unrelated tests or requires Django initialization. Shared helpers belong inside the relevant `tests/` package, never in production modules or `__init__.py`.

### 1. Standalone Preprocessing Tests (No Django, No DB, No PyTorch)
From `backend/`:
```powershell
python -m unittest algorithms.tests.test_normalization algorithms.tests.test_windowing algorithms.tests.test_preprocessing algorithms.tests.test_resampling -v
```

### 2. Standalone PyTorch & Registry Tests (No Django, No DB)
From `backend/`:
```powershell
python -m unittest algorithms.tests.test_torch_device algorithms.tests.test_lstm_loading algorithms.tests.test_lstm_inputs algorithms.tests.test_lstm_inference algorithms.tests.test_runtime_registry -v
```
- `test_torch_device.py`: Verifies CUDA preference and CPU fallback without requiring GPU hardware.
- `test_lstm_loading.py`: Validates exact checkpoint tensor matching, device placement, and includes a CUDA integration test (automatically skipped on CPU-only hosts).
- `test_lstm_inputs.py` & `test_lstm_inference.py`: Cover input tensor preparation, shapes/dtypes, reverse autoregressive decoding, repeat averaging, and MSE calculation (including GPU verification when CUDA is present).
- `test_runtime_registry.py`: Tests explicit loader selection and lazy framework imports (the LSTM case requires PyTorch without Django/DB).

### 3. Complete Django & PostgreSQL Test Suite
Install `python -m pip install -r backend/requirements-dev.txt --extra-index-url https://download.pytorch.org/whl/cpu` from the repository root. The full suite needs the development-only `pypdf` package; the runtime image by itself is not a full test environment. Configure `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, and `PGPASSWORD` pointing to a **disposable PostgreSQL instance** whose role can create the temporary test database (`test_<PGDATABASE>`). Never grant `CREATEDB` to the production application role.

From `backend/`:
```powershell
python manage.py check
python manage.py test --noinput
```

Run a targeted app or test module:
```powershell
python manage.py test accounts.tests --noinput
python manage.py test devices.tests --noinput
python manage.py test dat_imports.tests --noinput
python manage.py test algorithms.tests.test_batch_api --noinput
```

What the Django tests cover:
- `algorithms/tests/`: Model catalog APIs, weights validation & `MEDIA_ROOT` storage, `ModelCache`, `SignalData`, section configuration locking (`409`), single-run `analyze_test` / `run_analysis`, parallel `run_batch_analysis`, durable `AnalysisJob` planning/leases/reports/PNG/PDF, and schema migration tests (`TransactionalTestCase` restoring latest schema on cleanup).
- `dat_imports/tests/`: Protobuf reader limits, preview warnings/errors, transactional import, and storage checks.
- `devices/tests/`: Catalog uniqueness/protection, `TestRun` rate snapshots, flat results validator, and cleanup on delete.
- `sample_data/tests/`: Synthetic DAT generators and end-to-end importer integration.
- `accounts/tests/` & `health/tests/`: Personnel-code auth, CSRF, `SuperuserOnly` user CRUD, and `/health`.

---

## Frontend Testing Details (`frontend/`)

From `frontend/`:

### Static Analysis & Build
```powershell
npm run tsc
npm run lint
npm run doctor
npm run build
```

### Vitest Browser Unit Tests
Unit tests use Vitest browser mode (`@vitest/browser-playwright` configured in `vitest.config.ts`):
```powershell
npm test
npm run test:coverage
```

### Playwright End-to-End Tests
Run `npx playwright install chromium` from `frontend/`, or target an installed Chrome browser via `E2E_BROWSER_CHANNEL=chrome`:
```powershell
npm run e2e
```
Override the target URL (defaults to `http://127.0.0.1:3000` in [playwright.config.ts](../../frontend/playwright.config.ts)):
```powershell
$env:E2E_BASE_URL = "http://127.0.0.1:3000"
npm run e2e
```
> [!WARNING]
> Always point `npm run e2e` at an isolated test instance and database. [DAT upload](../../frontend/e2e/dat-upload-flow.spec.ts) and [batch analysis UI](../../frontend/e2e/batch-analysis.spec.ts) stub API responses; passing them does not establish that the real backend imports or runs inference. [Login/catalog](../../frontend/e2e/login.spec.ts) and [serial batches](../../frontend/e2e/serial-batches.spec.ts) can write to the real backend.

For live browser cases, migrate the isolated database, create a disposable superuser, and supply its credentials as `E2E_PERSONNEL_CODE` and `E2E_PASSWORD` in the test shell (do not commit these values). [DAT preview](../../frontend/e2e/dat-preview.spec.ts) additionally needs `DAT_CURRENT_SAMPLE` (local DAT path) and `DAT_DEVICE_TYPE` (matching catalog display name), with matching test and signal definitions. These cases skip when required variables are missing.

## End-to-End Manual Smoke Verification

Use the [isolated login-to-PDF smoke test](smoke-test.md) for a real backend run with a generated DAT and compatible CPU checkpoint. It does not cover the browser or the Spark release. For browser-facing changes affecting these workflows, also execute a manual walkthrough against a test stack using either:
- The synthetic generator (`python -m sample_data.generate_sample_dat` -> `device1` / `test1` / `test2`), or
- Your Demo Pump Station dataset following the [User Guide](../guides/user-guide.md).
