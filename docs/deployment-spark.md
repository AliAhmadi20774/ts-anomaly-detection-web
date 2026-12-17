# Deploy on an offline NVIDIA DGX Spark

This runbook uses [the offline Compose file](../compose.offline.yaml) and prebuilt ARM64 images for PostgreSQL, Django, and the frontend. Compose starts the images from local storage; it does not build or pull on Spark. The Compose configuration has been validated locally. The image build and deployment still need to be verified on the target Spark.

## Keep releases and data separate

| Goes to Spark with each release | Stays on Spark |
| --- | --- |
| The backend and frontend images, the matching `compose.offline.yaml`, and the PostgreSQL image if required. | The private environment file, raw DATs, model weights, report images, PostgreSQL volume, and backups. |

Develop on the connected machine and send reviewed releases to Spark. Build from a clean checkout of the release revision. This repository's history contains previously tracked DAT files and a checkpoint. `.gitignore` does not remove files from history. Before publishing or syncing the repository online, check what the destination will receive; use a reviewed source snapshot if the history has not been cleared for release. Preserve the existing model file paths inside the storage directory so database references still resolve.

## Build on a connected machine

Use a connected Linux ARM64 builder if possible. The backend Dockerfile uses Python 3.13 and defaults to a CPU wheel source. Confirm the pinned PyTorch version in [requirements.txt](../backend/requirements.txt) has a CUDA build for Python 3.13 and Linux ARM64 that works with Spark's driver. Use its wheel index. If the pinned version has no compatible wheel, resolve the backend image build and test it before preparing a release. Building an ARM64 image alone does not establish CUDA compatibility.

Spark needs Docker Engine, the Compose plugin, and a working NVIDIA container runtime. Verify that the backend image can run a CUDA operation on a compatible machine; repeat the check on Spark.

From the project root on the connected builder, run the following with Bash. Set `release_tag` to a unique release identifier and replace the CUDA index placeholder. The PostgreSQL tag must match `POSTGRES_IMAGE` in the server environment.

```bash
release_tag=2026-12-17-r1
postgres_image=postgres:17.11
torch_index_url='<verified ARM64 CUDA wheel index>'
docker buildx build --platform linux/arm64 --load \
  --build-arg "TORCH_INDEX_URL=$torch_index_url" \
  -t "ts-anomaly-backend:$release_tag" backend
docker buildx build --platform linux/arm64 --load \
  -f frontend/Dockerfile.release -t "ts-anomaly-frontend:$release_tag" frontend
docker pull --platform linux/arm64 "$postgres_image"
docker image inspect --format '{{.Os}}/{{.Architecture}} {{join .RepoTags ", "}}' \
  "ts-anomaly-backend:$release_tag" "ts-anomaly-frontend:$release_tag" "$postgres_image"
docker save -o "ts-anomaly-$release_tag.tar" \
  "ts-anomaly-backend:$release_tag" "ts-anomaly-frontend:$release_tag" "$postgres_image"
sha256sum "ts-anomaly-$release_tag.tar" > "ts-anomaly-$release_tag.tar.sha256"
```

Check that every image reports `linux/arm64`. Transfer the archive, checksum, and matching Compose file through the approved offline transfer process. Use [.env.offline.example](../.env.offline.example) as a reference for first-time setup.

## Start and verify on Spark

1. On Spark, create a server-only environment file such as `/srv/ts-anomaly/private/.env` with mode `0600`. Set the exact image tags, a unique `PGPASSWORD`, a random `DJANGO_SECRET_KEY`, and an absolute `MODELS_DIR`. Precreate that directory and give the backend container user (UID 10001) access to read weights and write uploaded artifacts and report images. PostgreSQL uses `PGPASSWORD` to initialize a fresh volume; changing it in the file later does not rotate an existing database password.
2. From the directory containing the copied Compose file, run:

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

3. Verify the proxy and GPU. The app is bound to Spark's loopback address. Open `http://127.0.0.1:3000` on Spark or use an approved SSH tunnel from your workstation. On a new database, create the first administrator with `spark exec backend python manage.py createsuperuser`.

   ```bash
   curl -fsS http://127.0.0.1:3000/backend/health
   spark exec -T backend python -c 'import torch; assert torch.cuda.is_available(), "CUDA is unavailable"; print(torch.cuda.get_device_name(0)); print(torch.ones(1, device="cuda").item())'
   ```

   Health checks do not verify model storage or inference. Log in, import a test DAT, and run analysis with a validated model. Check for saved window results and open the serial report.

## Update and roll back

- Before upgrading, wait for running jobs to finish, stop the frontend and backend to pause writes, and back up the database and private files together. Store the backup on protected storage, outside the source checkout. For the database, run `umask 077` and use:

  ```bash
  spark exec -T postgres sh -c 'exec pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > /path/to/private-backups/anomaly-before-release.dump
  ```

  Keep a copy of `MODELS_DIR` (including weights and report images), raw DATs stored elsewhere, and the protected server configuration. Verify that the dump can be restored to a separate test database.

- Load the new images and use the matching Compose file and release tag. Keep the Compose project name and PostgreSQL volume unchanged. Repeat the migration and validation steps. Treat a PostgreSQL major upgrade as a separate operation.
- Keep the previous images and matching Compose configuration. If the database schema is compatible, stop writers and start the old release with its tag. If it is incompatible, restore the matching database dump and private files into separate recovery storage, verify the recovered deployment, then switch over. Avoid `docker compose down -v` during an update or rollback: it deletes the project's database volume.

See [Database models](database-models.md) for what is stored in PostgreSQL and [the user guide](user-guide.md) for the end-to-end smoke test.
