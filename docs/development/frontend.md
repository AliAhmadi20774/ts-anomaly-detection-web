# Frontend Architecture

The web client is a single-page application in `frontend/` built with **React 19**, **TypeScript 7**, **Umi Max 4**, **Ant Design 6 / ProComponents**, **ECharts 6**, and **ExcelJS**.

## Directory Structure

```text
frontend/
├── config/
│   ├── config.ts           # Umi Max configuration (hash routing assets, proxy, locale, AntD theme)
│   ├── defaultSettings.ts  # ProLayout appearance (mix layout, light theme, #1677ff primary)
│   ├── proxy.ts            # /backend -> BACKEND_URL rewrite rules
│   └── routes.ts           # Route table & access guard keys
├── src/
│   ├── app.tsx             # Runtime layout, sidebar grouping, auth redirect, OfflineBanner, ErrorBoundary
│   ├── access.ts           # Permission helpers & role-based default landing path
│   ├── services/           # Typed API clients built on fetch (/backend/api/*)
│   ├── hooks/              # useTestData (in-memory trace/detail cache) & useOpenedImages (localStorage)
│   ├── components/
│   │   ├── SignalChart/    # High-density ECharts waveform viewer, measurement, drawing, timeline, PNG export
│   │   ├── ListFilters.tsx # Standardized table search/filter controls & pagination presets
│   │   ├── OfflineBanner/  # Backend health check indicator
│   │   └── RightContent/   # User avatar menu, password change modal, logout
│   ├── pages/              # Route views (login, catalog, DAT preview, batches, serials, analysis, users)
│   ├── locales/en-US/      # UI & menu strings
│   └── utils/              # formatTehranDateTime, resultExcel, testPdf, testReport
└── e2e/                    # Playwright end-to-end specs
```

## Routing, Access Guards & Session Client

### Routes & Sidebar Grouping (`config/routes.ts` & `src/app.tsx`)
Routes are grouped in the sidebar into **Workflow**, **Configuration**, and **Administration**:

| Route | Component | Access Guard | Sidebar Group |
| --- | --- | --- | --- |
| `/dat-preview` | `DatPreview` | `canPreviewDat` | Workflow |
| `/serial-batches` | `SerialBatches` | `canViewSerialBatches` | Workflow |
| `/serial-batches/:batchId` | `SerialBatchDetail` | `canViewSerialBatches` | Hidden detail |
| `/serial-batches/:batchId/serials/:deviceId` | `SerialDetail` | `canViewSerialBatches` | Hidden detail |
| `/serial-batches/:batchId/analysis` | `BatchAnalysis` | `canViewAnalysisJobs` | Hidden (full-page, `layout: false`) |
| `/serial-batches/:batchId/analysis/:jobId/serials/:deviceId` | `BatchAnalysis/reports/SerialReport` | `canViewAnalysisJobs` | Hidden (full-page, `layout: false`) |
| `/device-types` | `DeviceTypes` | `canViewDeviceTypes` | Configuration |
| `/test-definitions` | `TestDefinitions` | `canViewTestDefinitions` | Configuration |
| `/signal-definitions` | `SignalDefinitions` | `canViewSignalDefinitions` | Configuration |
| `/models` | `ModelManagement` | `canViewModels` | Configuration |
| `/users` | `Users` | `canViewUsers` (`is_superuser`) | Administration |
| `/` | `Start` | Authenticated | Redirects via `getLandingPath()` |
| `/user/login` | `user/login` | Public | `layout: false` |

On login or visiting `/`, `getLandingPath()` in [src/access.ts](../../frontend/src/access.ts) routes the user to the first permitted page in priority order (`/serial-batches`, `/dat-preview`, `/device-types`, `/test-definitions`, `/signal-definitions`, `/models`, `/users`), or shows a `403` screen if none are permitted.

### API Client & CSRF (`src/services/client.ts`)
- Prepends `/backend/api` to every request path, sends `credentials: 'same-origin'`, `cache: 'no-store'`, and extracts the `csrftoken` cookie into `X-CSRFToken` on non-`GET` requests.
- Redirects to `/user/login?redirect=...` when a protected endpoint responds with `403` `"Authentication credentials were not provided."`.
- Normalizes DRF validation objects into readable `ApiError` messages.

## Interactive Signal Chart (`src/components/SignalChart/`)

`SignalChart` uses **ECharts (`CanvasRenderer`)** with bucket extrema downsampling ([sampling.ts](../../frontend/src/components/SignalChart/sampling.ts)) to render large waveforms smoothly while preserving narrow single-sample peaks.

| Interaction | Behavior |
| --- | --- |
| **Mouse wheel** | Zoom centered on cursor (or time/value window) |
| **Left-click drag** | Rectangular zoom selection (`>= 5px` threshold) |
| **Right-click drag** | 2D pan across time and amplitude axes |
| **Middle-click** | Toggle horizontal pan anchor mode |
| **Double-click** | Reset zoom to full signal (`[0%, 100%]`) when in pointer mode |
| **`Shift + Left-click`** | Place measurement markers **A** and **B** snapped to the nearest visible trace; drag markers or press `ArrowLeft`/`ArrowRight` (`+ Shift` for 10-sample step) to adjust and inspect `Δt`, `Δy`, and average slope |
| **Drawing tools** | `Pointer`, `Pen`, `Line`, `Eraser` vector SVG annotation overlay + **Screenshot** PNG export (`screenshot.ts`) including section timeline |
| **Section Timeline & Fullscreen** | Synchronized `SectionTimeline` strip (`showSectionTimeline`) and browser Fullscreen API toggle (`allowFullscreen`) |

## Client-Side Exports & Timestamp Formatting

- **Raw Measurements Excel (`src/utils/resultExcel.ts`):** Uses `exceljs` to build an `.xlsx` workbook containing a `Summary` sheet, `Results` parameter sheet(s) from `flat_result_data`, and `Raw Signals` sheets containing **every raw sample** (splitting automatically across 1,048,575-row Excel worksheet limits without chart downsampling).
- **Raw Measurements Print PDF (`src/utils/testPdf.ts`):** Opens an HTML print-preview tab with `testMetadata` and paginated `flat_result_data` tables styled for landscape A4 `@media print` (`Save as PDF`). (For anomaly detection PDF reports with saved model charts, use the server-generated `/api/analysis-jobs/{id}/pdf/?device_run=<uuid>` endpoint in **Batch analysis**.)
- **Timestamps (`src/utils/dateTime.ts`):** `formatTehranDateTime()` formats all UI timestamps (batch receipt times, test execution times, user login/join timestamps, and print exports) in the **Persian (Solar Hijri) calendar** using the `Asia/Tehran` time zone (`YYYY/MM/DD HH:mm:ss` with Latin digits).
- **Opened Image Tracking (`src/hooks/useOpenedImages.ts`):** Stores per-user, per-analysis-job opened PNG state in browser `localStorage` (visual indicator only, not a shared server audit log).
