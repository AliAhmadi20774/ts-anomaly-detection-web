# Model Storage & Registration

Trained model checkpoints and optional diagnostic plot images are stored in Django's private `MEDIA_ROOT` directory (`backend/models/` locally, `/app/models` inside Docker containers). These files are **never served publicly** as static media and are ignored by Git.

## Storage Layout & Container Mapping

```text
backend/models/                    # Host directory (mounted to /app/models in Compose)
├── README.md                      # Tracked pointer file (.gitignore excludes binaries)
├── lstm_ae/
│   └── v1/
│       └── weights.bin            # Uploaded or CLI-registered checkpoint
├── <device_folder>/               # Optional prefix preserved for legacy CLI imports
│   └── lstm_ae/v2/weights.bin
└── analysis-images/
    └── YYYY/MM/
        └── <analysis_run_id>.png  # Diagnostic PNGs from batch jobs
```

| Context | Example Path |
| --- | --- |
| Host filesystem (local Compose) | `backend/models/lstm_ae/v1/weights.bin` |
| Inside backend Docker container | `/app/models/lstm_ae/v1/weights.bin` |
| PostgreSQL `ModelArtifact.file` | `lstm_ae/v1/weights.bin` |

Docker Compose uses a **bind mount** (`create_host_path: false`), keeping binary weights outside the container image so image rebuilds and restarts preserve stored artifacts. On offline DGX Spark servers, `MODELS_DIR` (e.g. `/srv/ts-anomaly/private/models`) binds to `/app/models`.

> [!IMPORTANT]
> **Back up PostgreSQL and `MEDIA_ROOT` together.** `ModelArtifact` stores relative paths and byte sizes (`size_bytes`) without a content hash, and `AnalysisRun.image` stores relative image paths. Restoring one without the other breaks file resolution.

## Version States & Immutability

Every `ModelVersion` reports one of four states in **Models**:
- **`awaiting_weights`**: Metadata registered, no `ModelArtifact` attached yet.
- **`needs_validation`**: Weights attached (e.g., via CLI without validation or legacy registration), `weights_validated_at` is `NULL`. Cannot be assigned to new sections until validated.
- **`ready`**: Supported algorithm (`lstm_ae`), weights attached, and `weights_validated_at` recorded. Selectable in **Test definitions -> Sections**.
- **`unsupported`**: Algorithm key is not in `CONFIGURABLE_ALGORITHMS`.

Once validated, a version's architecture, preprocessing, and checkpoint bytes should remain immutable. Changing weights or preprocessing requires creating a new `ModelVersion` (`version` is unique per `Algorithm`).

## Registration Methods

### Option A: Web UI Upload & Validation (Recommended)
1. In **Models**, create a new version with its architecture, ordered `input_spec.features`, `sample_rate_hz`, and preprocessing recipe.
2. Select **Upload weights** (`<= 100 MiB`). The backend (`POST /api/managed-models/{id}/weights/`) copies the upload, validates tensor keys/shapes/dtypes on CPU (`torch.load(..., weights_only=True)`), writes `<algorithm_key>/v<version>/weights.bin`, and sets `weights_validated_at`.

### Option B: CLI Registration (`register_model_weights`)
Useful for pre-staging large checkpoints or legacy imports on an existing `ModelVersion`:

1. Copy the checkpoint into the mounted models folder so the container can read it:
   ```powershell
   Copy-Item -LiteralPath ./trained-model.pt -Destination ./backend/models/trained-model.pt
   docker compose up -d backend
   docker compose exec -T backend python manage.py register_model_weights <model-version-uuid> /app/models/trained-model.pt
   ```
   Optional `--device-folder <slug>` adds a `1-64` character `[A-Za-z0-9_-]` prefix (`<device_folder>/lstm_ae/v<version>/weights.bin`) for legacy imports.
2. **Validate in the UI:** Open **Models** and click **Validate weights** (`POST /api/managed-models/{id}/validate-weights/`) before assigning the version to any section.

CLI behavior notes:
- `register_model_weights` copies bytes without deserializing PyTorch tensors.
- Re-running the command against the same version verifies byte-for-byte equality with the stored file; different bytes or a different `--device-folder` are rejected (`ValidationError` / `CommandError`).
- Versions are not deduplicated on disk across different `ModelVersion` records.

## Network Shares & Failure Handling

- **Reading source files from other disks/shares:** In Docker, host drives or UNC network shares must be mounted into the Linux container first; Windows drive letters alone are unreachable inside the container. Registration always copies bytes into `DJANGO_MEDIA_ROOT`.
- **Storing `DJANGO_MEDIA_ROOT` on a network share:** Mount the share at `/app/models` (or set `DJANGO_MEDIA_ROOT`) with read/write permissions for the backend container user (`UID 10001`).
- **Unavailable files & orphan recovery:** A missing registered file fails explicitly rather than being silently recreated. A registered artifact rejects replacement with different bytes. For a version with no registered artifact, registration can reuse an identical unreferenced file at the expected path or replace one containing different bytes. The service attempts to clean up newly written bytes if its own outermost transaction fails. See [registration service](../../backend/algorithms/services/artifacts.py) and [orphan recovery tests](../../backend/algorithms/tests/test_artifacts.py).
