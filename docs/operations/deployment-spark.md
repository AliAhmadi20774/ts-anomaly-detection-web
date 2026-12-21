# Offline Deployment on NVIDIA DGX Spark

This runbook deploys the application onto an air-gapped **ARM64 NVIDIA DGX Spark** host using [compose.offline.yaml](../../compose.offline.yaml) and prebuilt `linux/arm64` Docker images for PostgreSQL, the Django backend, and the Nginx frontend. Compose starts the loaded images locally (`pull_policy: never`) without building or pulling on Spark.

## Releases vs. Server-Resident Data

| Moves to Spark per Release | Stays Permanently on Spark |
| --- | --- |
| Backend image, frontend image, matching `compose.offline.yaml` (and PostgreSQL image if upgraded). | Server-only `.env` (`/srv/ts-anomaly/private/.env`), PostgreSQL volume (`postgres-data`), `MODELS_DIR` weights & `analysis-images/`, raw `.dat` archives, and backups. |

> [!CAUTION]
> Always build release images from a **clean checkout** of the reviewed release commit. Historical commits in this repository previously contained tracked DAT files and a checkpoint (`.gitignore` does not purge Git history). Verify source contents before syncing or exporting the repository externally. Preserve existing relative file paths under `MODELS_DIR` so database `ModelArtifact` and `AnalysisRun.image` references resolve cleanly.

---

## 1. Build & Package Images on a Connected Machine

Use a connected **Linux ARM64** builder if possible (`backend/Dockerfile` uses Python `3.13-slim`). Before building, verify that `torch==2.15.0` (pinned in [backend/requirements.txt](../../backend/requirements.txt)) has an official Python 3.13 + `linux/arm64` CUDA wheel compatible with the Spark host's NVIDIA driver, and pass its URL via `TORCH_INDEX_URL`. Building an `arm64` image alone does not guarantee CUDA compatibility—verify a CUDA tensor check on a compatible GPU host before transferring.

From the repository root on the connected builder (Bash):

```bash
release_tag=2026-12-17-r1
postgres_image=postgres:17.11
torch_index_url='<verified ARM64 CUDA wheel index>'

docker buildx build --platform linux/arm64 --load \
  --build-arg "TORCH_INDEX_URL=$torch_index_url" \
  -t "ts-anomaly-backend:$release_tag" backend

docker buildx build --platform linux/arm64 --load \
  -f frontend/Dockerfile.release \
  -t "ts-anomaly-frontend:$release_tag" frontend

docker pull --platform linux/arm64 "$postgres_image"

docker image inspect --format '{{.Os}}/{{.Architecture}} {{join .RepoTags ", "}}' \
  "ts-anomaly-backend:$release_tag" "ts-anomaly-frontend:$release_tag" "$postgres_image"

docker save -o "ts-anomaly-$release_tag.tar" \
  "ts-anomaly-backend:$release_tag" "ts-anomaly-frontend:$release_tag" "$postgres_image"

sha256sum "ts-anomaly-$release_tag.tar" > "ts-anomaly-$release_tag.tar.sha256"
```

Confirm every image reports `linux/arm64`. Transfer `ts-anomaly-<release_tag>.tar`, its `.sha256` file, `compose.offline.yaml`, and [.env.offline.example](../../.env.offline.example) (for initial setup) via the approved offline transfer workflow.

---

## 2. Initial Setup & Startup on Spark

Spark requires Docker Engine, the Docker Compose plugin, and a working NVIDIA container runtime.

1. Create a server-only environment file outside the deployment directory (for example `/srv/ts-anomaly/private/.env`) with mode `0600` using [`.env.offline.example`](../../.env.offline.example):
   - Set exact `RELEASE_TAG` and `POSTGRES_IMAGE`.
   - Set a unique `PGPASSWORD` and a strong random `DJANGO_SECRET_KEY`.
   - Set an absolute `MODELS_DIR` (default `/srv/ts-anomaly/private/models`), pre-create the directory, and grant the backend container user (`UID 10001`) read/write permissions so it can read checkpoints and write uploaded weights and `analysis-images/`.
   - Note: PostgreSQL applies `PGPASSWORD` only when initializing an empty `postgres-data` volume; changing it in `.env` later does not rotate an existing DB password.

2. Verify the transfer archive, load images, apply migrations, and start the stack:
   ```bash
   sha256sum -c ts-anomaly-2026-12-17-r1.tar.sha256
   docker load -i ts-anomaly-2026-12-17-r1.tar

   env_file=/srv/ts-anomaly/private/.env
   spark() { docker compose --env-file "$env_file" -f compose.offline.yaml "$@"; }

   spark config --quiet
   spark config --images
   spark up -d --wait --pull never postgres
   spark run --rm --no-deps backend python manage.py migrate
   spark up -d --wait --pull never
   spark ps
   ```

3. On a new database, create the first superuser:
   ```bash
   spark exec backend python manage.py createsuperuser
   ```

---

## 3. Live Verification on Spark

The frontend binds strictly to `127.0.0.1:3000`. Access it locally on Spark or over an approved SSH tunnel.

```bash
curl -fsS http://127.0.0.1:3000/backend/health
spark exec -T backend python -c 'import torch; assert torch.cuda.is_available(), "CUDA is unavailable"; print(torch.cuda.get_device_name(0)); print(torch.ones(1, device="cuda").item())'
```

Because `/health` does not test database writes, model storage, or inference, complete a functional smoke test after every deployment:
1. Sign in to the UI.
2. Import a sample `.dat` batch.
3. Run an analysis job with a validated **Ready** model version.
4. Confirm saved `WindowResult` rows appear in **Sections**, review **Report**, and export a serial **PDF**.

---

## 4. Upgrades, Backups & Rollback

### Pre-Upgrade Backup
1. Wait for any `queued` or `running` `AnalysisJob` to finish, then stop writers (`frontend` and `backend`) before taking a synchronized backup.
2. Create a custom-format PostgreSQL dump (`umask 077`) outside the project folder:
   ```bash
   umask 077
   spark exec -T postgres sh -c 'exec pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > /path/to/private-backups/anomaly-before-release.dump
   ```
3. Back up `MODELS_DIR` (checkpoints + `analysis-images/`), raw DAT archives, and `/srv/ts-anomaly/private/.env` together. Periodically verify dumps can be restored to a separate test database.

### Upgrading
Load the new image archive, update `RELEASE_TAG` in `/srv/ts-anomaly/private/.env` (keeping Compose project name `ts-anomaly-spark` and the `postgres-data` volume unchanged), run `migrate`, start services, and repeat Step 3 verification. Treat PostgreSQL major version upgrades as a separate maintenance operation.

### Rolling Back
- **Schema-compatible release:** Stop writers, restore the previous `RELEASE_TAG` and matching `compose.offline.yaml`, and start the prior images.
- **Schema-incompatible release:** Stop all services, restore the matching PostgreSQL `.dump` and `MODELS_DIR` backup into clean recovery storage, verify the recovered stack, and then switch over.

> [!CAUTION]
> Never run `docker compose down -v` during an update or rollback—the `-v` flag permanently deletes the `postgres-data` database volume.
