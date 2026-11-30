# Anomaly Detection UI

React and TypeScript application using Umi Max, Ant Design and ECharts.
The UI talks to Django through `/backend/api/`; authentication uses Django sessions.

## Development

From the project root, run `docker compose up -d` and open http://localhost:3000.
For local Node development, run `npm ci` and `npm start` in this directory.
Configure the API target in `config/proxy.ts`.

## Layout

- `config/routes.ts`: active pages and access controls.
- `src/pages/`: definitions, batches, serials, analysis, users and connection status.
- `src/components/SignalChart/`: shared chart, mouse controls, measurements, drawing and screenshots.
- `src/services/`: typed API clients; `client.ts` handles sessions, CSRF and errors.
- `src/hooks/useTestData.ts`: cached test and signal loading.
- `src/utils/`: dates and measurement report/Excel/PDF exports.
- `src/locales/`: UI translations.
- `e2e/`: browser checks for application workflows.

## Checks

```sh
npm run tsc
npm test
npm run e2e
npm run build
```

Browser tests require Playwright browsers or a Chrome installation selected with
`E2E_BROWSER_CHANNEL=chrome`. Unit tests also use a browser through Vitest.

The application started from Ant Design Pro. Unused example pages, mock APIs and
template tools have been removed. The upstream MIT license and attribution are
retained in `LICENSE`.
