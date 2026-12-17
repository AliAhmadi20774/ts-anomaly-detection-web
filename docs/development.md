# Development Guide

Use this guide to find where a change belongs and decide how to verify it. See the [project README](../README.md) for local setup, the [user guide](user-guide.md) for the application workflow, and the [Spark deployment guide](deployment-spark.md) for the offline target.

## How the application runs

The React/TypeScript frontend uses Umi Max and Ant Design for the application and ECharts for signal plots. The browser calls `/backend/api/…`. The frontend proxy strips `/backend` and forwards the request to the Django REST Framework API on the same browser origin. This lets the browser use Django's session and CSRF cookies.

Django owns validation, permissions, storage, and analysis. PostgreSQL stores definitions, imported samples, job state, and analysis results. Model weights and optional diagnostic PNGs live in Django's configured file storage, with references in the database. See the [database guide](database-models.md) for the data model.

The backend [ASGI entry point](../backend/config/asgi.py) starts the [analysis worker](../backend/algorithms/analysis_jobs/jobs.py) in the backend process. It claims queued jobs from PostgreSQL and records progress and results there. A browser can leave the page during execution; reopening a report reads the saved results.

## Where to change things

| Area | Start here |
| --- | --- |
| UI navigation and permissions | [Route definitions](../frontend/config/routes.ts) and [access rules](../frontend/src/access.ts). |
| API calls and measurement loading | [Frontend services](../frontend/src/services/) and [shared test data hook](../frontend/src/hooks/useTestData.ts). |
| Charts, measurements, and reports | [Shared signal chart](../frontend/src/components/SignalChart/), [serial details](../frontend/src/pages/SerialDetail/), and [batch analysis](../frontend/src/pages/BatchAnalysis/). |
| Accounts, test definitions, and recordings | [Account views](../backend/accounts/views.py) and [device views](../backend/devices/views.py). |
| DAT parsing and import | [DAT reader](../backend/dat_imports/reader.py) and [importer](../backend/dat_imports/importer.py). |
| Models, sections, and saved results | [Algorithms API](../backend/algorithms/api/), [model and inference services](../backend/algorithms/services/), and [job execution and reports](../backend/algorithms/analysis_jobs/). |
| Signal preparation and model execution | [Preprocessing pipeline](../backend/algorithms/preprocessing/pipeline.py) and [model runtimes](../backend/algorithms/runtimes/). |

## API and authentication

The routes below are relative to Django. From the frontend, use the existing [API client](../frontend/src/services/client.ts), which applies the browser-side prefix, sends same-origin cookies, and adds `X-CSRFToken` to writes. The [sign-in flow](../frontend/src/services/auth.ts) fetches `GET /api/auth/csrf/` before posting credentials. The backend enforces permissions; route guards and hidden buttons keep the UI aligned with those permissions.

| Feature | Django routes |
| --- | --- |
| Sessions and users | `/api/auth/` actions for CSRF, login, current user, logout, and password change; `/api/users/` for administration. |
| Test catalog and recordings | `/api/device-types/`, `/api/test-definitions/`, `/api/signal-definitions/`, `/api/measurement-batches/`, and `/api/test-runs/`. |
| DAT files | `POST /api/dat/preview/` and `POST /api/dat/import/`. |
| Model registry and sections | `/api/managed-models/` for model management, `/api/model-versions/` for selection, `/api/test-sections/`, and `/api/section-configurations/`. |
| Analysis and reports | `/api/analysis-jobs/` for queueing, progress, and reports; `/api/analysis-runs/` for individual results, including scored windows. |

See the [Django URL configuration](../backend/config/urls.py) and its app routers for exact actions and methods. `GET /health` checks that the backend responds; it does not check PostgreSQL or run inference.

## Verify a change

| Changed area | Checks |
| --- | --- |
| Frontend logic or components | From `frontend/`, run `npm run tsc` and `npm test`. Use `npm run lint` for lint and type checks, and `npm run build` to verify the bundle. |
| Navigation or UI workflow | Run `npm run e2e` from `frontend/` against a running app. `E2E_BASE_URL` overrides the target in the [Playwright config](../frontend/playwright.config.ts). Several scenarios stub API responses; use an isolated test instance for scenarios that write to the real API. |
| Django code or persistence | From `backend/`, run `python manage.py check` and the relevant Django test label, such as `python manage.py test devices.tests --noinput`. Follow the [backend test setup](../backend/README.md#tests) to use a disposable PostgreSQL database for tests that need one. |

Use the [frontend README](../frontend/README.md#checks) for browser test prerequisites. For changes to import, model input, or analysis, also follow the [Demo Pump Station workflow](user-guide.md) against a test instance to exercise the real API and saved reports.

## Extend an algorithm

The UI currently configures LSTM autoencoders. For another model version of the same architecture family, register its settings and weights through the app. For a new algorithm family:

1. Implement its loader in [runtimes](../backend/algorithms/runtimes/) and add explicit loader, architecture, checkpoint, and inference settings validation in the [runtime registry](../backend/algorithms/runtimes/registry.py).
2. Fit the model to the [inference contracts](../backend/algorithms/runtimes/contracts.py). The current [analysis service](../backend/algorithms/services/inference.py) needs one finite score per window and supports saving reconstructions. A different scoring contract requires changes to that service and the report path.
3. Add registry and inference tests. Update the model and section forms and make the algorithm selectable only after checkpoint validation and an end-to-end analysis work.

See the [algorithms README](../backend/algorithms/README.md) for checkpoint, preprocessing, and scoring details.
