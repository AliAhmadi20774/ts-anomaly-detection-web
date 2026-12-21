# Backend (Django REST API & Inference Engine)

Python 3.13 / Django 5.2 backend powered by Django REST Framework, PostgreSQL (`psycopg`), Uvicorn (ASGI), and PyTorch 2.15.0.

## App Layout

- `config/` — Django settings, root URL routing, and ASGI/WSGI entrypoints (which launch the `batch-coordinator` daemon thread).
- `accounts/` — Personnel-code `User` model, session/CSRF auth endpoints, and superuser account management.
- `devices/` — Device/test/signal catalog and imported measurement batches, runs, and traces.
- `dat_imports/` — Gzip-compressed Protocol Buffers (`dat.proto`) parser, preview, and transactional import.
- `algorithms/` — Model registry, Schema 1 preprocessing, `lstm_ae` runtime, section configs, durable batch queue, and reporting ([algorithms/README.md](algorithms/README.md)).
- `health/` — Unauthenticated `GET /health` liveness endpoint.
- `sample_data/` — Synthetic `.dat` generators for preview/import testing ([sample_data/README.md](sample_data/README.md)).
- `models/` — Private local `MEDIA_ROOT` for checkpoints and `analysis-images/` ([models/README.md](models/README.md)).

## Quick Commands

Install CPU dependencies in a local virtual environment (from `backend/`):
```powershell
python -m pip install -r requirements-dev.txt --extra-index-url https://download.pytorch.org/whl/cpu
```

Run standalone preprocessing & PyTorch runtime tests (no PostgreSQL required):
```powershell
python -m unittest algorithms.tests.test_normalization algorithms.tests.test_windowing algorithms.tests.test_preprocessing algorithms.tests.test_resampling -v
python -m unittest algorithms.tests.test_torch_device algorithms.tests.test_lstm_loading algorithms.tests.test_lstm_inputs algorithms.tests.test_lstm_inference -v
```

Run the full Django suite against a disposable PostgreSQL test database:
```powershell
python manage.py check
python manage.py test --noinput
```

## Documentation

- [Getting Started & Local Development](../docs/development/getting-started.md)
- [REST API Reference](../docs/reference/rest-api.md)
- [Database Models & Schema](../docs/architecture/database-models.md)
- [Testing & Verification Matrix](../docs/development/testing.md)
- [CPU & GPU Deployment](../docs/operations/deployment-gpu.md)
