# Algorithms, Preprocessing & Inference

This document describes the model runtime contracts, the `lstm_ae` implementation, Schema 1 signal preprocessing, dual-threshold scoring, and how to extend the backend with a new algorithm family.

## Architecture & Loading Pipeline

Model loading separates persistence/storage from framework-specific model construction:

```mermaid
flowchart LR
    DB[("ModelVersion + ModelArtifact")] --> Loading["services/loading.py: load_model & checkpoint validation"]
    Loading -->|"Verify byte size via Storage API"| Snapshot["SpooledTemporaryFile: Seekable Stream"]
    Snapshot --> Registry["runtimes/registry.py: get_model_loader & validate_checkpoint"]
    Registry -->|"algorithm_key == 'lstm_ae'"| LSTM["runtimes/lstm_ae.py: load_lstm_ae & read_lstm_checkpoint"]
    LSTM -->|"torch.load(..., map_location='cpu', weights_only=True)"| Device["runtimes/torch_device.py: cuda:0 or cpu"]
    Device --> Runtime["LSTMAutoencoder: implements ReconstructionRuntime"]
```

### Runtime Contracts (`backend/algorithms/runtimes/contracts.py`)
- **`ModelRuntime`**: Framework-independent protocol requiring `algorithm_key: str` and `features: tuple[str, ...]` (ordered input signal names).
- **`ModelLoader`**: Callable signature `(source: BinaryIO, *, architecture_params: dict, input_spec: dict) -> ModelRuntime`. Receives a seekable binary stream owned and closed by the caller.
- **`ReconstructionRuntime`**: Extends `ModelRuntime` with `predict(data, *, reconstruction_repeats: int = 10) -> ReconstructionResult`.

### Explicit Registry (`backend/algorithms/runtimes/registry.py`)
- `CONFIGURABLE_ALGORITHMS = ("lstm_ae",)` defines which algorithms can be registered and assigned in sections.
- `get_model_loader(algorithm_key)`, `validate_architecture(algorithm_key, params)`, `validate_checkpoint(algorithm_key, source, ...)`, and `validate_inference_params(algorithm_key, params)` use explicit Python `match` dispatch.
- Framework imports stay **inside** each `match` case so importing registry validators never loads PyTorch unnecessarily.

---

## LSTM Autoencoder (`lstm_ae`)

Implemented in [backend/algorithms/runtimes/lstm_ae.py](../../backend/algorithms/runtimes/lstm_ae.py) and [torch_inference.py](../../backend/algorithms/runtimes/torch_inference.py).

### Architecture & Checkpoint Topology
- **`architecture_params` schema:** Must contain exact keys:
  - `hidden_size`: positive integer (`>= 1`)
  - `num_layers`: positive integer (`>= 1`)
  - `dropout`: finite number in `[0, 1]` (stored in metadata; PyTorch applies LSTM dropout only when `num_layers > 1`, using `0.0` for single-layer models).
- **Network modules:** Unidirectional, batch-first, biased `encoder.lstm`, `decoder.lstm`, and `decoder.linear` (`hidden_size -> len(features)`).
- **Expected checkpoint keys:** Accepts either a raw `state_dict` or a training checkpoint dict containing `model_state_dict` (optimizer state, epoch, and loss are ignored). Expects `8 * num_layers + 2` dense CPU `float32` tensors with exact shapes and finite values:
  - `encoder.lstm.{weight_ih_l{i}, weight_hh_l{i}, bias_ih_l{i}, bias_hh_l{i}}`
  - `decoder.lstm.{weight_ih_l{i}, weight_hh_l{i}, bias_ih_l{i}, bias_hh_l{i}}`
  - `decoder.linear.weight` `[len(features), hidden_size]` and `decoder.linear.bias` `[len(features)]`
- **Safe deserialization:** Always uses `torch.load(source, map_location="cpu", weights_only=True)` with **no** unrestricted-pickle fallback. Checkpoints are validated on CPU first (preserving caller CPU RNG state), then moved to `get_torch_device()` (`cuda:0` if available, else `cpu`) in `eval()` mode with `requires_grad_(False)`. Transfer failures (including GPU OOM) fail explicitly without falling back to CPU.

### Reverse Autoregressive Decoding & Scoring
1. `model.prepare_inputs(data)` converts lists, NumPy arrays, or tensors (`[batch, sample, feature]`) via `as_numeric_tensor()` and transfers them with `to_model_tensor()` to `model.device` and `float32`, validating non-empty dimensions, feature count, and finite values.
2. `forward(inputs)` samples fresh standard-normal `(hidden, cell)` states on the input device/dtype for the encoder, feeds `inputs` through `encoder.lstm`, initializes `decoder_input = inputs[:, -1:, :]`, and iterates **backwards** from `inputs.shape[1] - 1` down to `0`, feeding each linear prediction back into `decoder.lstm` (no teacher forcing). States never persist across independent batches.
3. `predict(data, reconstruction_repeats=10)` runs `reconstruct_batch()` under `@torch.inference_mode()`:
   - `reconstruction_repeats` must be a positive integer (`inference_params = {"reconstruction_repeats": <int>}` on `SectionModelConfig`).
   - Accumulates `output` incrementally with `reconstruction.add_(output, alpha=1.0 / reconstruction_repeats)` so GPU memory is independent of repeat count.
   - Computes per-window MSE **of the mean reconstruction**:
     `scores = (inputs - reconstruction).square().mean(dim=(1, 2))`
   - For multivariate models, bound signals produce one **joint MSE** per window (per-signal breakdown scores are not implemented).

---

## Schema 1 Preprocessing Pipeline

Validated by [backend/algorithms/specifications.py](../../backend/algorithms/specifications.py) and executed by [backend/algorithms/preprocessing/pipeline.py](../../backend/algorithms/preprocessing/pipeline.py).

`ModelVersion.preprocessing` is a nullable JSON object (`NULL` means unconfigured; creating/validating a runnable model version via `validate_version_setup` requires a configured recipe containing a `window` step).

```json
{
  "schema_version": 1,
  "steps": [
    { "type": "resample", "method": "mean" },
    { "type": "normalize", "method": "standardize", "mean": [0.0], "scale": [1.0] },
    { "type": "window", "size": 24, "tail": "drop" }
  ]
}
```

### Supported Steps

| Step `type` | Required Fields | Semantics & Constraints |
| --- | --- | --- |
| `resample` | `method` (`"mean"`, `"min"`, or `"max"`) | Downsamples from `source_sample_rate_hz` (`TestRun.sample_rate_hz`) to `input_spec.sample_rate_hz` using exact `Fraction` bin edges `[k / target_rate, (k + 1) / target_rate)`. Supports fractional ratios; rejects upsampling (`target > source`). Final partial bin uses available samples without padding. Must precede `window`. |
| `normalize` | `method`: `"none"`, `"standardize"` (`mean`, `scale > 0`), or `"minmax"` (`scale >= 0`, `offset`, increasing `range: [lo, hi]`, `clip: bool`) | Vectors must match `input_spec.features` length and order. Standardization computes `(x - mean) / scale`; min-max computes `x * scale + offset` (checked for finiteness before optional range clipping). Parameters must come from external training; never fits on inference data. Can appear before or after `window` (and before or after `resample`). |
| `window` | `size` (int `>= 1`), `tail` (`"drop"` or `"reject"`) | At most one `window` step (required by `iter_preprocessed_windows` and `validate_version_setup`). Slices `[sample, feature]` rows using `SectionModelConfig.stride`. `"drop"` excludes incomplete trailing samples; `"reject"` fails unless the last complete window reaches the end of the non-empty section. |

### Sample Bounds & Timing Preservation
- All raw measurements in the section (`[start_sample, end_sample)`) must be finite, even samples dropped by `tail="drop"`.
- If no `resample` step is declared, `TestRun.sample_rate_hz` must equal `input_spec.sample_rate_hz`.
- Even when resampling reduces sample count, `iter_preprocessed_windows` composes `source_bounds` back to **original sample indices** (plus section `offset`). Consequently, `window.end - window.start` in `WindowResult` reflects original recording samples, while `window.values` contains `window.size` processed samples.

---

## Section Configuration & Dual Thresholds

- `TestSection`: Half-open interval `[start_sample, end_sample)` in original recording samples; sections on a test may overlap or leave gaps.
- `SectionModelConfig`: Assigns a **ready** `ModelVersion` to a section, binds every feature in `input_spec.features` to a `SignalDefinition` of the same test via `SectionModelInput`, and defines:
  - `threshold` (warning / lower threshold, finite `>= 0`)
  - `critical_threshold` (critical / upper threshold, finite `>= threshold`)
  - `stride` (processed samples between window starts, `>= 1`)
  - `batch_size` (windows per model forward batch, `>= 1`)
  - `inference_params` (e.g., `{"reconstruction_repeats": 10}`)

### Window Classification Rule

| Condition | Stored `WindowResult.status` | API `severity` | Report Overlay Color |
| --- | --- | --- | --- |
| `score <= threshold` | `normal` | `normal` | None |
| `threshold < score <= critical_threshold` | `anomaly` | `warning` | Yellow (`critical` takes precedence on overlap) |
| `score > critical_threshold` | `anomaly` | `critical` | Red |
| Historical run with `critical_threshold IS NULL` and `status == "anomaly"` | `anomaly` | `anomaly` | Red / Anomaly range |

---

## Internal Services vs. Production Batch Path

- `algorithms.services.inference.analyze_test(test_run_id, config_id)`: Synchronous, non-persistent inference helper returning `AnalysisResult` (`WindowScore` tuple). Used by unit/integration tests and internal callers; not exposed over HTTP.
- `algorithms.services.inference.run_analysis(...)`: Synchronous persistent execution creating one `AnalysisRun` (`settings_snapshot` + atomic `WindowResult` bulk insert). Raises `AnalysisExecutionError(analysis_run_id)` on execution failure.
- `algorithms.analysis_jobs.execution.run_batch_analysis(...)` & `jobs.py`: Parallel cross-serial batch execution wrapped in the durable PostgreSQL queue exposed via `/api/analysis-jobs/`.

---

## Extending with a New Algorithm Family

1. **Implement runtime & loader:** Create a module under `backend/algorithms/runtimes/` implementing `ModelLoader` and returning an object satisfying `ModelRuntime` (and `ReconstructionRuntime` if using reconstruction MSE scoring).
2. **Register validators & dispatch:** Add the algorithm key to `CONFIGURABLE_ALGORITHMS` and explicit `match` branches in `validate_architecture`, `validate_checkpoint`, `get_model_loader`, and `validate_inference_params` in [backend/algorithms/runtimes/registry.py](../../backend/algorithms/runtimes/registry.py). Keep framework imports inside each case.
3. **Seed `Algorithm` row:** Add a data migration inserting the new `Algorithm(key=..., name=...)` record.
4. **Update scoring & UI (if needed):** If the algorithm does not return per-window scalar MSE reconstructions via `ReconstructionRuntime.predict`, extend [services/inference.py](../../backend/algorithms/services/inference.py) and reporting views, and update model creation/section forms in [frontend/src/pages/ModelManagement/](../../frontend/src/pages/ModelManagement/index.tsx) and [frontend/src/pages/TestDefinitions/SectionForms.tsx](../../frontend/src/pages/TestDefinitions/SectionForms.tsx).
5. **Add tests:** Cover architecture validation, checkpoint validation (valid + incompatible payloads), registry lazy imports, preprocessing/device transfer, and end-to-end batch inference.
