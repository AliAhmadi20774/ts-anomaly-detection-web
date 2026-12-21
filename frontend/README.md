# Anomaly Detection UI

React 19 and TypeScript application built with Umi Max 4, Ant Design 6 / ProComponents, ECharts 6, and ExcelJS. Communicates with Django via same-origin `/backend/api/` using session cookies and CSRF headers.

## Quick Start

- **With Docker Compose (recommended):** run `docker compose up -d` from the repository root and open <http://localhost:3000>.
- **Standalone Node dev server (Node.js >= 22):**
  ```sh
  npm ci
  npm start
  ```
  Override API proxy destination via `BACKEND_URL` in [`config/proxy.ts`](config/proxy.ts).

## Checks

```sh
npm run lint    # Biome lint + TypeScript type check
npm run tsc     # TypeScript check only
npm test        # Vitest browser unit tests
npm run e2e     # Playwright end-to-end suite
npm run doctor  # react-doctor static checks
npm run build   # Production bundle
```

## Documentation

- **[Frontend Architecture](../docs/development/frontend.md)** — Directory layout, routes, permission guards, `SignalChart` interactions, Excel/PDF exports, and timestamp formatting.
- **[Testing & Verification](../docs/development/testing.md)** — Vitest & Playwright prerequisites (`E2E_BASE_URL`, `E2E_BROWSER_CHANNEL`).
- **[Configuration & Environment](../docs/reference/configuration.md)** — Proxy timeouts, Nginx release configuration, and environment variables.

The application originated from Ant Design Pro; upstream MIT license and attribution are retained in [`LICENSE`](LICENSE).
