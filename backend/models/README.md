# Private Model & Report Storage

This directory (`backend/models/`) is Django's default `MEDIA_ROOT` locally and is bind-mounted into the backend container at `/app/models`. Binary model checkpoints (`<algorithm_key>/v<version>/weights.bin`) and generated diagnostic images (`analysis-images/YYYY/MM/<analysis_id>.png`) live here and are ignored by Git.

See **[Model Storage & Registration](../../docs/operations/model-storage.md)** for:
- Host-to-container bind mount details and `ModelArtifact.file` path mapping
- Web UI upload vs. `manage.py register_model_weights` CLI registration
- Version immutability, validation states, backups, and network share mounting
