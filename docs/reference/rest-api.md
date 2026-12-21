# REST API Reference

All application endpoints are served under `/api/` by Django REST Framework (plus `/health` and `/admin/`). When accessed through the frontend dev server or release Nginx proxy, prefix paths with `/backend` (for example, `/backend/api/auth/me/`).

## Conventions

### Authentication & CSRF
- **Mechanism:** Django `SessionAuthentication` (`sessionid` cookie).
- **Default permission:** `IsAuthenticated` (`UNAUTHENTICATED_USER = None`), meaning unauthenticated requests return `403 Forbidden` with `{"detail": "Authentication credentials were not provided."}` unless explicitly marked `AllowAny`.
- **CSRF protection:** Write requests (`POST`, `PATCH`, `PUT`, `DELETE`) require a valid `csrftoken` cookie and `X-CSRFToken` header. Call `GET /api/auth/csrf/` before `POST /api/auth/login/` on a fresh session.
- **Caching:** API views decorate responses with `never_cache`.

### Pagination & Filtering
Paginated list endpoints use `StandardPagination` / `AnalysisPagination`:
- Query parameters: `?page=<int>&page_size=<int>`
- Default `page_size`: `50` (maximum `100`).
- Response envelope:
  ```json
  {
    "count": 120,
    "next": "http://.../api/.../?page=2",
    "previous": null,
    "results": []
  }
  ```

### Standard Error Status Codes

| Status | Meaning |
| --- | --- |
| `400 Bad Request` | Field or cross-field validation error (`{"field": ["..."]}` or `{"detail": "..."}`). |
| `403 Forbidden` | Unauthenticated, invalid CSRF token, or missing Django model/action permission. |
| `404 Not Found` | Resource UUID not found or foreign to parent job/run scope. |
| `409 Conflict` | Protected foreign-key delete (`record_in_use` / `definition_in_use`), active analysis lock on configuration edit (`configuration_in_use`), or duplicate active analysis job (`job_id` included). |
| `503 Service Unavailable` | Weights storage I/O error, a database failure while queuing a job, or a request-level DAT import database failure. |

---

## Health & Authentication (`health`, `accounts`)

### Health
| Method & Path | Auth / Permission | Purpose |
| --- | --- | --- |
| `GET /health` | `AllowAny` | Returns `200 {"status": "ok"}`. Does not query PostgreSQL or load models. |

### Auth (`/api/auth/`)
| Method & Path | Auth / Permission | Request / Response |
| --- | --- | --- |
| `GET /api/auth/csrf/` | `AllowAny` | Returns `{"csrfToken": "..."}` and sets the `csrftoken` cookie. |
| `POST /api/auth/login/` | `AllowAny` + CSRF | Body: `{"username": "<personnel_code>", "password": "..."}`. Returns `CurrentUser` (`id`, `username`, `name`, `first_name`, `last_name`, `is_superuser`, `permissions`). |
| `GET /api/auth/me/` | `IsAuthenticated` | Refreshes CSRF cookie and returns `CurrentUser`. |
| `POST /api/auth/logout/` | `AllowAny` + CSRF | Clears session and returns `204 No Content`. |
| `POST /api/auth/password/` | `IsAuthenticated` + CSRF | Body: `{"current_password", "new_password"}`. Validates Django password validators, updates hash, keeps session active, returns `204`. |

### Users (`/api/users/`)
Requires `SuperuserOnly` (`is_authenticated && is_active && is_superuser`).

| Method & Path | Filters / Search | Notes |
| --- | --- | --- |
| `GET /api/users/` | `is_active` (`true`/`false`), `search` (`username`, `first_name`, `last_name`) | Paginated list ordered by `username`, `id`. |
| `POST /api/users/` | — | Requires `username` (personnel code) and `password`. Creates an active user with `is_staff=True, is_superuser=True`. |
| `GET /api/users/{id}/` | — | Retrieve user details. |
| `PATCH /api/users/{id}/` | — | Update profile fields, `is_active`, or `password`. Cannot deactivate your own account. |
| `DELETE /api/users/{id}/` | — | Cannot delete yourself (`400`). Returns `409` if the user owns `MeasurementBatch` records. |

---

## Device Catalog & Measurements (`devices`)

All `devices` ViewSets enforce `ModelPermissions` (`view_<model>`, `add_<model>`, `change_<model>`, `delete_<model>`). Deletions protected by referenced records return `409 Conflict`.

### Device Types (`/api/device-types/`)
- `GET`, `POST`, `GET /{id}/`, `PATCH /{id}/`, `PUT /{id}/`, `DELETE /{id}/`
- Fields: `id`, `name`.
- Search: `?search=<name>`.

### Test Definitions (`/api/test-definitions/`)
- `GET`, `POST`, `GET /{id}/`, `PATCH /{id}/`, `PUT /{id}/`, `DELETE /{id}/`
- Fields: `id`, `name`, `device_type` (UUID), `device_type_name` (read-only), `sample_rate_hz` (`> 0`, finite).
- Changing `sample_rate_hz` returns a `400` field error once the test has analysis sections; other edits remain allowed and existing runs retain their recorded rate.
- Filters & search: `?device_type=<uuid>&name=<icontains>&search=<term>` (`name`, `device_type__name`).

### Signal Definitions (`/api/signal-definitions/`)
- `GET`, `POST`, `GET /{id}/`, `PATCH /{id}/`, `PUT /{id}/`, `DELETE /{id}/`
- Fields: `id`, `name`, `test` (UUID), `test_name`, `device_type_name`.
- Filters & search: `?device_type=<uuid>&test=<uuid>&name=<icontains>&search=<term>`.

### Measurement Batches (`/api/measurement-batches/`)
Read-only (`GET /api/measurement-batches/`, `GET /api/measurement-batches/{id}/`).
- Filters & search: `?device_type=<uuid>&search=<serial_number>`.
- Returns nested `devices` (`DeviceRun`: `id`, `device_type`, `device_type_name`, `serial_number`) and each device's `tests` (`id`, `test`, `test_name`, `executed_at`, `sample_rate_hz`), plus `created_at` and `recorded_by_code`.

### Test Runs (`/api/test-runs/`)
- `GET /api/test-runs/` — Lists runs without `flat_result_data` (`TestRunListSerializer`). Filters: `?test=<uuid>&device_type=<uuid>&search=<term>`.
- `POST /api/test-runs/` — Creates a single `TestRun` along with a new `MeasurementBatch` and `DeviceRun`.
- `GET /{id}/`, `PATCH /{id}/`, `PUT /{id}/` — Includes `flat_result_data`. Changing `test` is rejected (`400`); changing `device_serial_number` is rejected if `DeviceRun` holds other test runs.
- `DELETE /{id}/` — Deletes the run and cleans up empty parent `DeviceRun`/`MeasurementBatch` in one transaction. Returns `409` without deleting the run if it is protected or if removing the last run would delete a device selected by an analysis job.
- `GET /api/test-runs/{id}/signals/` — Lists recorded traces: `[{"id", "name", "sample_count"}]`; only the sample count is returned by PostgreSQL, not the sample array.
- `GET /api/test-runs/{id}/signals/{signal_id}/` — Returns full trace array: `{"id", "name", "samples": [float, ...]}`. Returns `404` for malformed IDs or traces not found under this run.

---

## DAT Preview & Import (`dat_imports`)

**Preview** requires `devices.add_testrun`, `devices.view_devicetype`, `devices.view_testdefinition`, and `devices.view_signaldefinition`. **Import** requires all four plus `devices.add_measurementbatch`, `devices.add_devicerun`, and `devices.add_signaltrace`. The frontend route guard checks preview access; the backend independently authorizes import. See [permission classes](../../backend/dat_imports/permissions.py).

| Method & Path | Content-Type | Request Body | Behavior |
| --- | --- | --- | --- |
| `POST /api/dat/preview/` | `multipart/form-data` | `device_type` (UUID), `files` (one or more `.dat` files) | Stateless parse and catalog check. Returns `summary`, `previewed_by_code`, and per-file `status` (`ready`, `warning`, `error`), parsed device/test/signal summaries (first 5 samples + up to 5 flat table rows), `warnings`, or `error`. |
| `POST /api/dat/import/` | `multipart/form-data` | `device_type` (UUID), `files` (one or more `.dat` files) | Uses a savepoint per file and one outer transaction for the request. Warnings become `skipped`; invalid files or per-file database constraint failures become `error`. Successful files share one `MeasurementBatch`, or `batch` is `null` if none succeed. Returns `batch`, `summary`, and per-file `status`. A request-level database failure can return `503`; check recent batches before retrying because a new request is not idempotent. |

---

## Model Registry (`algorithms` — `/api/managed-models/` & `/api/model-versions/`)

### Managed Models (`/api/managed-models/`)
Requires `algorithms.view_modelversion` for reads and `algorithms.manage_models` for writes (`POST`, `PATCH`).

| Method & Path | Permissions / Notes | Behavior |
| --- | --- | --- |
| `GET /api/managed-models/` | Supports `?search=`, `?status=` (`ready`, `needs_validation`, `awaiting_weights`, `unsupported`), `?algorithm=`, `?sample_rate_hz=`, plus `?device_type=`, `?test=`, `?section=`, `?usage=` (`assigned`/`unassigned`) when user holds `USAGE_PERMISSIONS`. | Paginated catalog ordered by `algorithm__name`, `-version`, `id`. |
| `POST /api/managed-models/` | Body: `version`, `architecture_params`, `input_spec`, `preprocessing`, optional `display_name`, `trained_for_id`. | Registers a new `lstm_ae` version after validating architecture, ordered features, `sample_rate_hz`, and preprocessing window step. |
| `GET /api/managed-models/{id}/` | Adds `used_in` list of `TestSection` paths if user holds `USAGE_PERMISSIONS`. | Full version details. |
| `GET /api/managed-models/algorithms/` | No extra permissions beyond `view_modelversion`. | Returns distinct `{key, name}` algorithms present in `ModelVersion`. |
| `PATCH /api/managed-models/{id}/metadata/` | `trained_for_id` requires `SECTION_PATH_PERMISSIONS`. | Updates `display_name` and/or `trained_for_id` without altering architecture, preprocessing, or weights. |
| `POST /api/managed-models/{id}/weights/` | `multipart/form-data` (`file`, max 100 MiB). | Validates checkpoint on CPU (`weights_only=True`), saves to `MEDIA_ROOT`, sets `weights_validated_at`, returns updated version. Returns `503` on storage I/O errors. |
| `POST /api/managed-models/{id}/validate-weights/` | — | Validates an already-attached legacy artifact in place and marks it `ready`. |

### Selectable Model Versions (`/api/model-versions/`)
Read-only (`GET /api/model-versions/`, `GET /api/model-versions/{id}/`), guarded by `ModelPermissions` (`algorithms.view_modelversion`). Returns only **ready** versions (`algorithm__key in CONFIGURABLE_ALGORITHMS`, `weights` present, `weights_validated_at` set) with `id`, `algorithm_key`, `algorithm_name`, `version`, `display_name`, `features`.

---

## Sections & Model Configurations (`algorithms`)

### Test Sections (`/api/test-sections/`)
Requires `SectionPermissions` (`algorithms.*_testsection` + `devices.view_testdefinition`).
- `GET /api/test-sections/?test=<uuid>`
- `POST`, `PATCH`, `PUT`, `DELETE` — Locks parent `TestDefinition`; returns `409 configuration_in_use` if an `AnalysisJob` for that test is `queued` or `running`. Updating bounds re-validates all attached `SectionModelConfig` windows and strides.
- Fields: `id`, `test`, `name`, `position` (auto-incremented if omitted on create), `start_sample`, `end_sample`, `configuration_count`.
- `GET /api/test-sections/reorder/?test=<uuid>` returns the complete, unpaginated order for one test. It is the snapshot to use for a reorder, rather than a single page from the regular list.
- `PATCH /api/test-sections/reorder/` takes `{"test":"<uuid>","previous_order":["<section-a>","<section-b>"],"section_ids":["<section-b>","<section-a>"]}`. Both arrays must contain the same unique IDs. `previous_order` must exactly match the current order; a stale snapshot or active analysis results in `409`. On success, the operation returns the full reordered list with consecutive zero-based `position` values. Requires view and change permissions for sections plus `devices.view_testdefinition`. See [view actions](../../backend/algorithms/api/configuration_views.py).

### Section Model Configurations (`/api/section-configurations/`)
Requires `SectionConfigPermissions` (section permissions + `algorithms.view_sectionmodelinput`; create/update also require `algorithms.view_modelversion` and `devices.view_signaldefinition`).
- `GET /api/section-configurations/?section=<uuid>`
- `POST`, `PATCH`, `PUT`, `DELETE` — Locks parent `TestDefinition` (`409` if queued/running job exists). Validates `threshold <= critical_threshold`, positive `stride` & `batch_size`, `inference_params`, ready model version, window/stride compatibility, complete signal bindings within the same test, and checkpoint integrity on version change.
- Fields: `id`, `section`, `name`, `model_version`, `model_label` (read-only), `model_features` (read-only), `threshold`, `critical_threshold`, `stride`, `batch_size`, `inference_params` (e.g. `{"reconstruction_repeats": 10}`), `inputs` (`[{"feature_name", "signal", "signal_name"}]`).

---

## Analysis Jobs & Saved Results (`algorithms`)

### Batch Analysis Jobs (`/api/analysis-jobs/`)
Permission rules (`AnalysisJobPermissions`):
- Base: `algorithms.view_analysisjob` + `devices.view_measurementbatch`.
- `create`: additionally requires `algorithms.add_analysisjob`, `algorithms.view_analysisjobtask`, `algorithms.add_analysisrun`, `algorithms.view_analysisrun`, `algorithms.view_sectionmodelconfig`, `devices.view_testrun`.
- `items`, `serials`: additionally require `algorithms.view_analysisjobtask`.
- `report`, `image`, `pdf`: additionally require `algorithms.view_analysisjobtask`, `algorithms.view_analysisrun`, `algorithms.view_windowresult`, `devices.view_testrun`, `devices.view_signaltrace`.

| Method & Path | Query / Body | Response & Notes |
| --- | --- | --- |
| `GET /api/analysis-jobs/` | Required `?batch=<uuid>` | Paginated job history strictly scoped to `batch`, with `tests`, `status`, timestamps, and task counters (`total_count`, `completed_count`, `failed_count`, `skipped_count`). |
| `POST /api/analysis-jobs/` | Body: `{"batch": "<uuid>", "tests": ["<uuid>", ...], "generate_images": true, "generate_normal_images": false}`. Rejects unexpected fields. | Returns `202 Accepted` with `Location` header. Returns `409` with `job_id` if any target `DeviceRun` already has an active job; `503` on database failure. |
| `GET /api/analysis-jobs/options/` | Required `?batch=<uuid>` | Returns `{"tests": [{"id", "name"}, ...]}` for the batch's device types (including expected tests missing from recordings). |
| `GET /api/analysis-jobs/{id}/` | — | Job metadata, status, and task progress counters. |
| `GET /api/analysis-jobs/{id}/items/` | Optional `?search=<serial>&decision=anomaly\|normal\|unassessed\|needs_review` | Paginated `AnalysisJobTask` rows with saved labels, thresholds, `analysis_id`, `window_count`, `anomaly_count`, `decision`, and `error_message`. |
| `GET /api/analysis-jobs/{id}/serials/` | Optional `?sort=serial\|anomalous_sections\|severity&search=<term>&decision=anomaly\|normal\|unassessed\|needs_review&test=<uuid>&all_rows=true` | Serial-level decisions, per-test section highlights, anomalous image list, plus whole-job `summary` (`total`, `anomaly`, `normal`, `unassessed`) and `tests`. |
| `GET /api/analysis-jobs/{id}/report/` | Required `?device_run=<uuid>` | Read-only serial report: test groups, downsampled signal points (up to ~12,000 points/trace), and per-section scores, thresholds, and merged `anomaly_ranges`, `warning_ranges`, and `critical_ranges`. |
| `GET /api/analysis-jobs/{id}/pdf/` | Required `?device_run=<uuid>` | Streams an in-memory `application/pdf` attachment (`X-Content-Type-Options: nosniff`). |
| `GET /api/analysis-jobs/{id}/image/` | Required `?analysis=<uuid>`, optional `&download=1` | Streams the saved `image/png` belonging to a `succeeded` task of this job (`X-Content-Type-Options: nosniff`). |

For `items`, `unassessed` means the task did not succeed with scored windows. For `serials`, it is the aggregated serial decision. On both endpoints, `needs_review` selects everything other than `normal`, so it includes both `anomaly` and `unassessed`. `serials.summary` always describes the whole job, not just the filtered rows. See [job view filters](../../backend/algorithms/api/analysis_job_views.py).

### Saved Analysis Runs (`/api/analysis-runs/`)
Read-only (`GET /api/analysis-runs/{id}/` and `GET /api/analysis-runs/{id}/windows/`).
- Requires `algorithms.view_analysisrun`; `/windows/` also requires `algorithms.view_windowresult`.
- `GET /api/analysis-runs/{id}/` returns counts, thresholds, `source_sample_rate_hz`, generic `error_message` (`"Analysis execution failed."` without leaking host paths), and `settings_snapshot` (with `model.weights` stripped).
- `GET /api/analysis-runs/{id}/windows/?status=normal|anomaly` returns paginated windows (`start_sample`, `end_sample`, `start_time_s`, `end_time_s`, `score`, `status`, `severity`).
