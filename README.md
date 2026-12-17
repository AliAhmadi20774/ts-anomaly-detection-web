# Time-Series Anomaly Detection

A web application for importing device test recordings from DAT files, exploring signals, and running anomaly detection on selected sections of a test. The React interface uses a Django REST API backed by PostgreSQL. The application runs inference with registered LSTM autoencoder checkpoints; model training happens outside the application.

## Run locally

You need Docker with Compose and a PostgreSQL service reachable from Docker. The base Compose file starts the backend and frontend and connects them to an existing database network.

1. Copy [`.env.example`](.env.example) to `.env` if you don't already have one. Set `POSTGRES_NETWORK`, `PGHOST`, `PGDATABASE`, `PGUSER`, and `PGPASSWORD` for your database. The database and login role must already exist; use a development database for this setup.
2. From the repository root, run:

   ```sh
   docker compose up -d --build backend
   docker compose exec backend python manage.py migrate
   docker compose up -d --build frontend
   docker compose ps
   ```

3. Open <http://localhost:3000> when both services are healthy. Sign in with a configured account. For a new local database, create the initial administrator with `docker compose exec backend python manage.py createsuperuser`.

The default build uses CPU PyTorch. Follow the Spark deployment guide for the offline GPU server.

## Documentation

| Guide | Use it to |
| --- | --- |
| [User guide](docs/user-guide.md) | Set up device tests, import DAT files, configure models and sections, and inspect results. |
| [Database models](docs/database-models.md) | Find where definitions, measurements, jobs, and anomaly scores are stored. |
| [Development and API](docs/development.md) | Navigate the frontend and backend, find API routes, and run checks. |
| [Offline deployment on DGX Spark](docs/deployment-spark.md) | Prepare and transfer images, deploy offline, and update the app without moving private data back. |

For implementation details, see the [algorithm and runtime reference](backend/algorithms/README.md) and the [model storage reference](backend/models/README.md). Keep documentation changes with the code or workflow changes they describe.

## Data and model files

Keep real DAT files, database dumps, model weights, generated report images, and secrets outside Git. For local execution, Compose mounts `backend/models/` at `/app/models`; uploaded model weights and diagnostic images live there, while imported samples and saved analysis scores live in PostgreSQL. Back up the database and its referenced files together. On Spark, use the separate private storage described in the deployment guide.
