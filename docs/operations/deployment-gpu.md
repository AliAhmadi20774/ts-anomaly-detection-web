# CPU & GPU Deployment

Model loaders automatically use the first visible NVIDIA CUDA GPU when available and fall back to CPU otherwise. No hardware flag is stored in `ModelVersion` metadata, so identical model definitions and checkpoints run on both CPU development hosts and CUDA production servers.

## Docker Builds (`compose.yaml` vs. `compose.gpu.yaml`)

### CPU Build (Default Development)
[backend/Dockerfile](../../backend/Dockerfile) uses `python:3.13-slim` and installs PyTorch `2.15.0` from the official CPU wheel index (`TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu`):

```powershell
docker compose up -d --build backend
```

### NVIDIA CUDA GPU Overlay
[compose.gpu.yaml](../../compose.gpu.yaml) stacks onto `compose.yaml` to:
- Tag the image separately as `ts-anomaly-detection-web-backend:cuda`.
- Build with `TORCH_INDEX_URL=https://download.pytorch.org/whl/cu132` (override `TORCH_INDEX_URL` if deploying another CUDA wheel variant compatible with PyTorch `2.15.0` and the host driver).
- Request 1 NVIDIA GPU via Docker Compose `deploy.resources.reservations.devices`.

```powershell
docker compose -f compose.yaml -f compose.gpu.yaml up -d --build backend
```

> [!IMPORTANT]
> The server host must have a compatible NVIDIA driver and Docker GPU container support configured ([Docker Compose GPU support](https://docs.docker.com/compose/how-tos/gpu-support/) or [Docker Desktop GPU](https://docs.docker.com/desktop/features/gpu/)). Changing `TORCH_INDEX_URL` requires rebuilding the backend image.

## Verifying PyTorch Device Placement

Verify the installed PyTorch version, CUDA build string, and active runtime device inside the running container:

```powershell
docker compose -f compose.yaml -f compose.gpu.yaml exec -T backend python -c "import torch; from algorithms.runtimes.torch_device import get_torch_device; print(torch.__version__, torch.version.cuda, get_torch_device())"
```

## Runtime Device & Memory Policy

Implemented in [backend/algorithms/runtimes/torch_device.py](../../backend/algorithms/runtimes/torch_device.py) and [lstm_ae.py](../../backend/algorithms/runtimes/lstm_ae.py):

1. **Checkpoint validation stays on CPU:** Uploading or validating weights in **Models** runs `read_lstm_checkpoint()` on CPU (`map_location="cpu"`, `weights_only=True`).
2. **Model placement:** During inference, `load_lstm_ae()` validates on CPU, constructs the network, loads state dict, switches to `.eval()`, disables parameter gradients, and moves only the model weights (never training-only optimizer state) to `get_torch_device()` (`cuda:0` if `torch.cuda.is_available()` else `cpu`). Restrict visible GPUs via `CUDA_VISIBLE_DEVICES`.
3. **Batch transfer without silent fallback:** Preprocessing (`resample`, `normalize`, `window`) executes on CPU. Each bounded `[batch, sample, feature]` window chunk (`SectionModelConfig.batch_size`) is validated for shape and transferred via `model.prepare_inputs()` to match `model.device` and `float32` dtype.
4. **Explicit GPU error reporting:** If transferring model weights or input batches fails (for example, CUDA OOM), the runtime raises an error and marks the affected analysis task `failed` rather than silently falling back to CPU mid-inference.
5. **Bounded GPU memory:** `reconstruct_batch()` accumulates repeated stochastic decodings one pass at a time under `@torch.inference_mode()`, keeping GPU memory independent of `reconstruction_repeats` and returning only scalar scores (plus reconstructions only when PNG plotting is enabled) to CPU.

## Hardware Verification on GPU Hosts

On a CUDA-enabled machine, run the standalone LSTM tests to verify real GPU weight loading, input transfer, and `predict()` execution (this integration test is skipped on CPU-only hosts):

```powershell
docker compose -f compose.yaml -f compose.gpu.yaml exec -T backend python -m unittest algorithms.tests.test_torch_device algorithms.tests.test_lstm_loading algorithms.tests.test_lstm_inputs algorithms.tests.test_lstm_inference -v
```
