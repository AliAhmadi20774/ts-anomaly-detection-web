# Repository Guide for Coding Agents

Start with the [Agent Walkthrough and Source Map](docs/development/agent-guide.md). It traces the workflow from DAT import through model validation, section configuration, batch inference, and reports, and links each part to its implementation and tests. The [documentation index](docs/README.md) is the entry point for the detailed references and operational runbooks.

- Before changing behavior, trace the relevant UI/client, API permissions and validation, service, and persistence or output. Treat the current source, migrations, tests, and deployment configuration as authoritative when documentation disagrees.
- Preserve the [workflow invariants](docs/development/agent-guide.md#invariants-to-preserve), especially original versus processed sample units, model readiness, transaction boundaries, and historical analysis snapshots. Frontend guards do not replace backend authorization.
- Use [Testing & Verification](docs/development/testing.md) to select focused checks. For an end-to-end backend check, run the [isolated login-to-PDF smoke test](docs/development/smoke-test.md). Never run write-capable tests against the live database or real model storage. Do not commit credentials, real DAT files, checkpoints, or database dumps.
- Distinguish backend/API, browser, and deployment verification. A successful local CPU run does not verify CUDA or [offline DGX Spark deployment](docs/operations/deployment-spark.md).
- Respect the requested scope and existing worktree changes. Keep documentation in sync with any API, schema, behavior, or deployment change; do not stage or revert unrelated work.
