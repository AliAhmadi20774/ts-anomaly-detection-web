# Local model files and Docker

The project's `backend/models` directory stores its trained model files. Docker Compose
mounts it into the backend container at `/app/models`.

```text
backend/models/
  lstm_ae/
    v1/
      weights.bin
```

New uploads use the algorithm key and version number to determine their path.
Existing models with a folder prefix keep their stored paths. Choose a new
version number when registering another set of weights for the same algorithm.

## The mapping

| Location | Example |
| --- | --- |
| Project file | `backend/models/lstm_ae/v1/weights.bin` |
| File inside Docker | `/app/models/lstm_ae/v1/weights.bin` |
| Database `ModelArtifact.file` | `lstm_ae/v1/weights.bin` |

Compose uses a **bind mount**: the container sees this host directory directly.
The mapping is configured in `compose.yaml`. The Dockerfile builds the program;
model weights stay outside the image. Restarting or rebuilding the container
preserves these files on the host. To move the application to another computer,
copy this directory's weights and restore the database together.

## Register a model, step by step

Training takes place outside the application. In **Models**, create a new
version with its architecture, ordered inputs, input rate and preprocessing.
Choose **Upload weights**, select the checkpoint and click **Validate weights**.
The app stores the file automatically. Once the status is **Ready**, select the
version in a section configuration.

For a version that already exists, you can also use the registration command.
Put the source checkpoint in the mounted folder so Docker can read it:

```powershell
Copy-Item -LiteralPath ./trained-model.pt -Destination ./backend/models/trained-model.pt
docker compose exec backend python manage.py register_model_weights "MODEL_VERSION_ID" /app/models/trained-model.pt
```

The command copies the checkpoint into its final path without loading the model.
Run **Validate weights** in the Models page before using that version in a
section. Repeating the command with the same weights checks the existing file.
The CLI accepts an optional `--device-folder` prefix for legacy imports.

Each version's weights should stay fixed. For new weights, create a new version
and directory. Keep a backup before replacing files manually: changes in this
directory are immediately visible inside the container.

Model binaries are ignored by Git; this README, `.gitignore` and the Compose
mapping are versioned. A fresh clone needs its trained weights copied here
before model files can be used. The pump demo setup registers its checkpoints
under `pump-factory-lot/lstm_ae/v<version>/weights.bin`. Legacy source checkpoints
remain in the separate `legacy/` directory.

The previous Docker named volume `ts-anomaly-detection-web_model_artifacts` is
retained as a backup from before this mapping; the backend now uses this folder.

`/app/models` mirrors the project's `backend/models` folder. Django's internal setting
`MEDIA_ROOT` points to that directory; the folder does not have to be named
`media`. Without Docker, the default storage root is also the project's `backend/models`
directory. Migration 0008 removes the old `model_weights/` prefix from database
file references; it does not move or change the local weights.
