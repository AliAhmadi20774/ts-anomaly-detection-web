# Algorithms app

## Code layout

```text
algorithms/
  api/             HTTP views, serializers, permissions and pagination
  services/        Model loading, weights, cache, signal data and inference
  batch/           Execution plan, parallel execution, job queue and reports
  preprocessing/   Pipeline, normalization, resampling and windowing
  runtimes/        Algorithm implementations and shared runtime contracts
  models.py        Database models
  specifications.py  Framework-independent metadata validation
  validators.py    Django validators referenced by migrations
  management/      Management commands
  migrations/      Database history
  tests/           Tests grouped by subject
```

The API calls batch/services code; runtimes implement model-specific behavior.
Package initializers stay empty. Database models and migration validator paths
remain stable; this organization does not change API URLs or stored records.

## Model weights

`ModelArtifact` stores a private file reference and its size in bytes, without a
content hash. `ModelVersion.weights` references that artifact. Versions without
weights remain valid metadata records. The Models page validates the checkpoint
on CPU using the declared architecture and input count before attaching it. A
successful check records `weights_validated_at` and makes the version selectable
in Sections. The checkpoint cannot identify the training feature names or their
order; enter those and the preprocessing recipe from the training configuration.

Files previously registered by the storage-only command show **Needs validation**.
Managers can validate the stored checkpoint of a complete legacy version in place
in Models. Existing Section bindings and saved reports remain usable. New
bindings require a validated version. The panel does not edit version metadata
or replace attached weights; create a new version to change either.

Device names organize folders only; there is no device relationship or extra
device field on model versions. Version numbers remain unique per algorithm.

## Loading registered model weights

The loading path has three parts:

```text
services/loading.py              Read the version and its weights from storage
  -> runtimes/registry.py        Choose the loading function by algorithm key
  -> runtimes/lstm_ae.py         Build LSTM-AE and load its trained weights
```

`contracts.py` describes the shared interface; it does not run any loading code.

`algorithms.services.loading.load_model_version(model_version_id)` reads the registered
version, validates its metadata and opens its file through Django storage. It
copies the stream into a seekable temporary snapshot and checks the registered
byte count before loading. This supports configured storage streams without
requiring a local `file.path`. The check never changes model records or files.

The public return type is `ModelRuntime`, defined in
`algorithms.runtimes.contracts`, rather than an algorithm-specific model class.
This framework-independent loading contract exposes `algorithm_key` and the
ordered `features` tuple. It does not yet define inference operations.
`ModelLoader` describes the common weights-stream and metadata call signature.

`algorithms.runtimes.registry.get_model_loader(algorithm_key)` is the single
place that selects a loading function. Its explicit `match` returns
`load_lstm_ae` for `lstm_ae` and rejects unsupported keys. The function is returned,
not called: `services/loading.py` calls it after reading and checking the weights file.
Imports stay inside each case, so unused frameworks are not loaded. There is no
mutable registration state, wrapper loader or plugin discovery.

To implement another algorithm:

1. Add its model and loading function in its own `runtimes/` module.
2. Use the `ModelLoader` signature and return a model exposing `algorithm_key`
   and ordered `features`. Validate architecture and weights in that loader.
3. Add a case in `get_model_loader` that imports and returns that function.
4. Test the loader's weights and metadata, including incompatible checkpoints.

The database/storage service stays the same for every algorithm. Code paths are
chosen explicitly in Python, never imported from database module paths.

After dispatch, the service verifies that the runtime satisfies the common
contract and that its algorithm key and feature order match the stored version.
Each algorithm's loader remains responsible for its architecture, weights
format, evaluation configuration and framework-specific details. Tests substitute
a framework-independent example loading function at the selection boundary to
exercise the same database/storage path. This example is not a production
detection algorithm.

The algorithm-specific LSTM loader is
`algorithms.runtimes.lstm_ae.load_lstm_ae(source, architecture_params=..., input_spec=...)`.
It uses the pinned PyTorch runtime. It accepts a tensor `state_dict` or
a training checkpoint containing `model_state_dict`; optimizer state, epoch and
loss are not applied. Loading explicitly uses `map_location="cpu"` and
`weights_only=True`, with no unrestricted-pickle fallback. See the official
[PyTorch serialization documentation](https://docs.pytorch.org/docs/2.15/notes/serialization.html).

The supported parameter topology has an encoder LSTM, decoder LSTM and decoder
linear output layer, with checkpoint names `encoder.lstm.*`, `decoder.lstm.*`
and `decoder.linear.*`. Both LSTMs are unidirectional, batch-first and use biases.
`architecture_params` must contain exactly `hidden_size`, `num_layers` and
`dropout`. Hidden size and layer count are positive integers; dropout is in
`[0, 1]`. Input/output feature count comes from `input_spec.features`, preserving
its order. There is no second feature-count field to keep synchronized.

Before constructing the network, the loader checks exact parameter names,
shapes, dense float32 tensor types and finite values. Mismatched hidden sizes,
layer counts or feature counts are rejected rather than partially loaded or
silently cast. Checkpoint validation and initial construction use CPU/float32,
preserving the caller's CPU random state. The loader then transfers the complete
model to the device chosen by `runtimes/torch_device.py`: the first visible CUDA
GPU when `torch.cuda.is_available()` is true, otherwise CPU. Training-only state
is not transferred to GPU. The returned model is in evaluation mode with all
parameter gradients disabled. A transfer error, including GPU memory exhaustion,
is reported rather than silently retrying on CPU.

`model.device` reports the actual parameter device. `model.prepare_inputs(data)`
accepts one preprocessed `[batch, sample, feature]` batch and returns its tensor
on that same device with the same dtype as the model. It validates non-empty
dimensions, feature count and finite values after dtype conversion. Lists,
NumPy arrays and existing tensors are supported, without modifying inputs or
retaining training graphs. Input transfer errors are reported without a device
fallback. This prepares data only; reconstruction and scoring remain separate.

```python
from itertools import islice

# windows comes from iter_preprocessed_windows(...), in model.features order.
window_batch = list(islice(windows, 64))
if window_batch:
    inputs = model.prepare_inputs([window.values for window in window_batch])
    assert inputs.device == model.device
```

Prepare and consume one batch at a time rather than retaining the entire dataset
on GPU. The existing list-based preprocessing remains on CPU; its resulting
model inputs are transferred to GPU before model computation. Reuse
`get_torch_device()` for model loading and `as_numeric_tensor(data)` to read
inputs in future PyTorch algorithms. Validate the algorithm's input shape before
calling `to_model_tensor(inputs, model=...)` to transfer the batch. This rejects
invalid shapes before allocating GPU input memory. Input transfer follows the actual
model parameters instead of independently choosing a device a second time. No
hardware choice is saved in model metadata, and the same weights file can be
used on CPU development machines and CUDA servers.

See [the deployment instructions](../README.md#cpu-and-gpu-deployment) for the
CUDA build and Docker device access. The selection follows the official
[PyTorch device-agnostic example](https://docs.pytorch.org/docs/2.15/notes/cuda.html#device-agnostic-code).

The declared dropout setting is retained in `model.architecture`. Effective
dropout is zero for one layer because LSTM dropout applies between stacked
layers; see [PyTorch LSTM](https://docs.pytorch.org/docs/2.15/generated/torch.nn.LSTM.html).
Tensor dimensions cannot prove the training dropout or preprocessing recipe.
Those declarations still need to match external training.

## LSTM-AE reconstruction and scoring

`model.predict(data, reconstruction_repeats=10)` executes one preprocessed input
batch. The argument is a positive integer (booleans are rejected). Set it to 1
for one reconstruction, or another count for averaging. It is an execution
option in code, not a database field or architecture parameter. The returned
`ReconstructionResult` records the count actually used, together with:

- `reconstruction`: the averaged `[batch, sample, feature]` tensor.
- `scores`: one MSE value per window, shape `[batch]`.

```python
result = model.predict(window_values, reconstruction_repeats=5)
print(result.reconstruction.shape, result.scores.shape)
print(result.reconstruction_repeats)  # 5
```

`forward(inputs)` performs one reconstruction using prepared tensors. Encoder
hidden and cell states are sampled from a standard normal distribution on the
input device and dtype for each call. Its final states initialize the decoder.
Starting with the last observed sample, the decoder feeds its own predictions
back and writes reconstructed samples from end to beginning. States stay local
to the call and do not persist across independent batches. This reproduces the
previous runtime's decoding policy without importing legacy project code.
The original training loop is not present in this repository; this compatibility
is verified against the earlier inference implementation, not a training recipe.

`predict` prepares input on the model device and calls the shared
`torch_inference.reconstruct_batch` runner. The runner puts the model in evaluation
mode and leaves it there. Both input preparation and execution run under
[PyTorch inference mode](https://docs.pytorch.org/docs/2.15/generated/torch.autograd.grad_mode.inference_mode.html).
Dropout is disabled, but explicit random initial states remain random. Callers
control seeds outside the runtime; changing batch layout or CPU/CUDA backend can
change sampled states and floating-point results.

Outputs are accumulated one at a time, with memory independent of the repeat
count. The mean is computed before scoring:
`scores = ((inputs - reconstruction) ** 2).mean(dim=(1, 2))`.
This is MSE of the mean reconstruction, not the mean of separate MSE scores.
Incremental accumulation can differ slightly from stacked averaging due to
floating-point rounding. Unexpected output shapes/devices/dtypes, non-finite
reconstructions and MSE overflow are rejected. Inputs, weights, reconstruction
and scores stay on the same device; no per-step CPU copies are made.

Prepare and consume batches one at a time. This batch-level runtime does not
read raw signal files, choose preprocessing, apply thresholds, classify windows
or save analysis records. Model loading still does not execute predictions.
An unconfigured preprocessing profile remains unchanged: weight loading and a
supplied preprocessed batch do not establish the correct raw-data training recipe.

The shared loading service reports missing versions, unavailable files, byte-count
mismatches and incompatible checkpoints during analysis. Only `lstm_ae` currently has a production
loader; other algorithms fail explicitly until their loaders are registered.

## Section analysis configuration

Analysis settings belong to a test definition, independently of its recorded
serials. The device is inherited from `TestDefinition.device_type`.

| Model | Purpose |
| --- | --- |
| `TestSection` | Named, ordered interval `[start_sample, end_sample)` in original samples. |
| `SectionModelConfig` | Named selection of a model version, two thresholds, stride, batch size and algorithm-specific inference settings for that section. |
| `SectionModelInput` | Explicit mapping from a model feature to a `SignalDefinition` belonging to the same test. |

Sections may overlap or leave gaps. A section may have several configurations,
including different signal selections using the same model. Configuration names
are unique within their section. Model architecture, trained window size and
fitted normalization remain on `ModelVersion`; they are not duplicated here.

Threshold, stride, batch size and `inference_params` are required and have no
defaults. For LSTM-AE, the execution settings are an explicit JSON object such
as `{"reconstruction_repeats": 10}`. Unknown keys, missing settings and invalid
repeat counts are rejected. New algorithms add their own validator in
`runtimes.registry.validate_inference_params` alongside their loader.

Each feature in `ModelVersion.input_spec.features` needs exactly one input
binding. Signals are identified by foreign key, so renaming a physical signal
does not break its mapping. Feature order always follows the model specification,
independently of database ordering. For a multivariate model, the bound signals
produce one joint MSE per window. Per-signal scores are not implemented yet.

Use `full_clean()` before saving configuration objects. SQL constraints enforce
local invariants such as valid bounds, unique names/features and finite,
non-negative thresholds. Cross-table rules and complete input coverage are
also validated by the analysis service before loading weights.

## Dual thresholds

Each `SectionModelConfig` requires explicit finite, non-negative `threshold`
(lower) and `critical_threshold` (upper), with upper >= lower. Neither has a
hard-coded default. For each window:

- score <= lower: normal;
- lower < score <= upper: warning (yellow);
- score > upper: critical (red).

Warning and critical both retain the binary `anomaly` decision, matching legacy's
lower-threshold decision rule. Each `AnalysisRun` saves both thresholds. Window
API results expose `severity`; reports return warning/critical ranges separately.
Critical regions take precedence where warning regions overlap them.

Migration 0013 sets existing configurations' upper threshold equal to their lower
threshold, preserving their decisions until a different upper value is configured.
Old analyses retain a NULL upper threshold and their original anomaly decision;
reports do not infer historical severity from today's configuration.

## Analyzing a stored test

```python
from algorithms.services.inference import analyze_test

result = analyze_test(test_run_id, config_id)
for window in result.windows:
    print(window.start_time_s, window.end_time_s, window.score, window.status)
```

The configuration selects the model, signals, section and execution settings.
There are no per-call overrides or fallback thresholds. The run must belong to
the section's test definition. Missing, empty, unequal-length or non-finite
selected signals, incomplete bindings, out-of-range sections and sections
without a complete model window are rejected.

Call this service outside caller-owned transactions. It reads configuration
metadata in a short transaction, releasing locks before preprocessing or
inference. It uses the same model metadata
snapshot for preprocessing and weight loading. Sampling rate comes from the
recorded `TestRun`, so later edits to its definition do not change timing.
Stride counts processed samples; returned bounds and times use the original
sample domain. Windows never cross section boundaries.

A joint score strictly greater than the configured threshold is `"anomaly"`;
equality or a smaller score is `"normal"`. Zero is a valid threshold. The result
records configuration, section, model and signal IDs, feature order, source rate,
execution settings, applied threshold and scored windows.

Currently LSTM-AE implements `ReconstructionRuntime.predict`. The model loads
once; each batch follows its device and dtype. Only scalar scores are copied
back to CPU. Source arrays and returned scores still occupy CPU memory;
batching bounds inference tensor memory. The service neither changes source
data nor persists results. Use `run_analysis` below for stored history.

## Saving analysis history

`run_analysis` is the internal operation used by batch workers to save each
configured section's results:

```python
from algorithms.services.inference import run_analysis

analysis = run_analysis(test_run_id, config_id)
for window in analysis.windows.all():
    print(window.start_time_s, window.end_time_s, window.score, window.status)
```

`AnalysisRun` identifies the test run, configuration and model version, with
`running`, `succeeded` or `failed` status and execution timestamps. It stores the
applied thresholds independently of live settings.
Its versioned `settings_snapshot` copies section bounds, model architecture/input
specification/preprocessing, weights reference, ordered signal bindings, stride,
batch size, algorithm-specific inference settings and scoring rule.

`WindowResult` stores original sample bounds, the joint score and decision for
each window. Times are derived from the sampling rate preserved on the recorded
`TestRun`, so changing a test definition's rate does not affect earlier reports.
Read historical settings from the saved fields/snapshot, rather
than following mutable configuration or model metadata. Neither source arrays
nor weights bytes are copied into the database.

Call under autocommit, outside any caller-owned transaction. Configuration is
read once and shared by the saved snapshot and execution. The running record
commits before preprocessing/model loading; inference holds no transaction.
Successful windows and the final status are committed atomically. Inference or
storage errors roll back all windows and record a failed attempt. They raise
`AnalysisExecutionError`, whose `analysis_run_id` identifies the attempt and
whose `__cause__` preserves the original exception. Invalid IDs or configuration
fail before creating an attempt and keep their ordinary validation errors.

Every invocation creates independent history, including repeated analysis of
the same test/configuration. Referenced tests, configurations and model versions
are protected from deletion; explicitly deleting an analysis removes its windows.
Database constraints reject invalid bounds, non-finite scores/rates/thresholds,
duplicate windows and inconsistent status/timestamp combinations.

This internal operation is synchronous. Batch execution below provides the durable
queue and interruption recovery around it; no standalone execution API is exposed.
Metadata snapshots preserve interpretation of existing results, without
promising identical stochastic reconstructions on a later run.

## Parallel batch execution

```python
from algorithms.batch.execution import run_batch_analysis

# Every test, serial and named section configuration in an imported batch.
result = run_batch_analysis(batch_id, max_workers=4)

# One test definition across all matching serials in that batch.
result = run_batch_analysis(batch_id, test_id=test_definition_id, max_workers=8)
```

`max_workers` limits how many section configuration groups run concurrently.
Before processing sections, `services/signal_data.py` loads the union of required
test/signal pairs in one database query. Every section/model shares those
immutable raw samples. Unselected
tests/signals are not loaded, and a later batch execution reads fresh measurements.
The snapshot is released when execution ends; it is not a process-global cache.
Loading also refreshes the job heartbeat. Missing or invalid samples fail the
affected analyses without being padded or substituted.

Each group prepares windows separately for each test run, then fills model calls
with windows from multiple serials up to the configuration's `batch_size`.
A final partial group is scored too. Each score and optional reconstruction is
routed back to its own analysis before applying that analysis's thresholds.
In-flight windows share the model revision, inference parameters and input
shape. A failed mixed call is retried by its contributing analysis so one
failure can be isolated. The same path runs on CPU and CUDA.

Models are loaded once per metadata revision into a process-local cache and reused
across serials, sections and repeated batches. First loads are synchronized.
Calls to the same model are protected by a per-model lock, including score transfer
back to CPU, so runtimes with mutable inference state remain safe. That lock does
not cover data preparation or database writes. Different loaded models have separate
locks. A worker can fill cross-serial model calls even when it is the only
worker. With multiple workers, preprocessing and result writes can overlap
across configuration groups. Python-only preprocessing remains subject to the GIL.

`run_analysis` uses this cache too; `analyze_test` and weight checks remain uncached.
Architecture, input specification or weights-reference changes select a new cache
entry. Store replacement weights as a new artifact/version. In-place changes to
the same file are not detected. To release retained references or explicitly reload:

```python
from algorithms.services.model_cache import ModelCache, model_cache

model_cache.clear()
# Alternatively, give a caller explicit ownership of its model cache.
cache = ModelCache()
result = run_batch_analysis(batch_id, model_cache=cache)
```

Each Python process owns its own models; the cache does not share GPU allocations
between processes. Cached entries remain resident until cleared or the process
exits. Clearing does not interrupt analyses already holding a model reference.

Each executed configuration keeps its own `AnalysisRun`, settings snapshot and
atomic window results. Missing expected tests and tests without configurations
appear as `missing_test` and `unconfigured` items, never normal decisions. An
individual failure does not stop the other jobs. `result.items` has stable serial,
test, execution and section order, with saved analysis IDs where available;
`succeeded`, `failed` and `skipped` count items, not serials.

An optional `on_progress(completed, total)` callback runs on the calling thread.
Counts include skipped items; callback errors are logged without stopping work.
Call outside database transactions. This is a blocking backend service over data
already imported into the database. The batch UI uses the durable queue below;
the service does not read a local DAT folder directly.

## Batch queue and interface

The **Anomaly detection** action opens `/serial-batches/{batchId}/analysis`, a
full-page workspace for one, several or all tests. Each job saves the chosen tests
and their names as they were when queued. The dashboard follows legacy's
serial status, coverage, per-test highlights, search and severity sorting. A
separate serial-report route displays test tabs and the original signal with
section names, boundaries and anomaly intervals. Serial summaries
cover the complete job, independently of pagination.
Anomalies take precedence; a serial is normal only when every task has scored
windows. Otherwise its decision remains undecided. The Report tab opens with
all serials in one table, ordered by their saved serial number. Users can filter by status
or sort by the number of distinct anomalous sections or tests. The Sections tab shows
paginated anomalies and unassessed sections with their window details.
Leaving the page does not cancel execution.

| Endpoint | Purpose |
| --- | --- |
| `POST /api/batch-analysis-runs/` | Queue `{ "batch": "<uuid>", "tests": null }` for all tests, or send a nonempty list of test-definition UUIDs; returns `202` and `Location`. |
| `GET /api/batch-analysis-runs/?batch=<uuid>` | Paginated history for an explicit batch. |
| `GET /api/batch-analysis-runs/options/?batch=<uuid>` | Test choices belonging to the batch's device types, including missing expected tests. |
| `GET /api/batch-analysis-runs/{id}/` | State and completed/failed/skipped item counts. |
| `GET /api/batch-analysis-runs/{id}/items/` | Paginated rows; optional serial `search` and `decision=anomaly`, `normal`, `unassessed` or `needs_review`. |
| `GET /api/batch-analysis-runs/{id}/serials/` | Serial decisions and whole-job summary. Use `all_rows=true` to return all matching serials in one response. |
| `GET /api/batch-analysis-runs/{id}/report/?device_run=<uuid>` | One serial's tests, signal plots and saved section scores; the serial must belong to this job. |
| `GET /api/batch-analysis-runs/{id}/pdf/?device_run=<uuid>` | Download one serial's PDF on demand. Requires report permissions; returns a private, non-cacheable attachment generated entirely in memory. |

Reports read stored results without loading weights or running inference. Signal
names/bindings, section bounds, sample rates and thresholds use saved settings;
raw samples come from the current stored measurements. All windows contribute to
counts and merged anomaly ranges. Exact window rows remain paginated in Sections.
Reports retain the legacy coverage/highlights and decision logic within the current
application UI. The report uses the same signal chart as serial details, with full
samples cached per test and saved section/anomaly overlays. Zoom, pan, signal toggles,
measurements, drawing and screenshots share that chart's implementation. There is
no separate legacy chart or standalone HTML. Test switching uses the same compact
menu at the left of the chart in serial details and anomaly reports.

`BatchAnalysisRun` records scope, requesting user, timestamps and lease.
`BatchAnalysisTask` saves the ordered plan. Reports read the current device
serial, the selected test name and the section and configuration names saved
when the analysis ran. Tasks without an analysis use the current configuration.
An optional one-to-one link from `AnalysisRun.batch_task` correlates a committed
analysis even if its coordinator stops before updating the task. Existing single
analysis history remains unchanged. Counts describe section/configuration tasks,
not serials. `completed` means processing finished; skipped/failed rows are never
classified normal. No editable model settings or private file paths are exposed.

One embedded coordinator starts with each ASGI/WSGI application process. It claims
queued requests using PostgreSQL row locks with `skip_locked`, then uses the shared
parallel executor/model cache. No external broker is required. Set the application
setting/environment variable `ANALYSIS_BATCH_WORKERS` to control the number of
concurrent configuration groups per batch (default 1). The worker reads it when
it starts a queued job. Multiple web processes
each have a coordinator and model cache; they
can run different batches concurrently. The cache is not shared across processes.

The full plan commits before execution. A partial unique constraint and a batch
row lock permit only one queued/running request per batch; another POST returns
`409` with its `job_id`. Polling/refreshing never creates requests or retries
inference. History is read-only. Queue entries survive application restarts.

The coordinator refreshes its lease during long analyses, at least every five
seconds while waiting. After 120 seconds without a heartbeat (configurable through
`ANALYSIS_BATCH_LEASE_SECONDS` in Django settings), an abandoned request becomes
`interrupted`. Committed analyses reconcile their task status; unfinished work is
marked interrupted and is not automatically replayed. A user can review saved
results and explicitly start another request. A fatal coordinator error marks the
request failed and preserves completed work. This is not an automatic retry system.

Reads require `algorithms.view_batchanalysisrun` and
`devices.view_measurementbatch`; item reads also require
`algorithms.view_batchanalysistask`. Creation additionally requires
`algorithms.add_batchanalysisrun`, `algorithms.add_analysisrun`,
`algorithms.view_analysisrun`, `algorithms.view_sectionmodelconfig` and
`devices.view_testrun`, plus item-read permission. Sessions and CSRF follow the
existing API. Run migrations before starting the updated backend.
Report reads additionally require `algorithms.view_analysisrun`,
`algorithms.view_windowresult`, `devices.view_testrun` and `devices.view_signaltrace`.

## Saved section results API

Analysis starts through the batch API only. There is no standalone test/serial
execution endpoint or serial-details analysis drawer.

| Method and path | Purpose |
| --- | --- |
| `GET /api/analysis-runs/{id}/` | Read saved section counts and historical settings. |
| `GET /api/analysis-runs/{id}/windows/` | Read ordered windows; optional `status=normal` or `status=anomaly`. |

Batch section rows use these read-only endpoints. Reads never run inference.
Windows use `count`, `next`, `previous` and `results`; default page size is 50,
and `page_size` is capped at 100. Times, names and thresholds use the saved
snapshot. Public settings omit weights metadata and private error diagnostics.

Session authentication and `algorithms.view_analysisrun` are required; window
reads also require `algorithms.view_windowresult`. Existing application-wide
model permissions apply. Saved results cannot be edited/deleted through the API.

The inference service and its tests are permanent application code.
`register_model_weights` remains a weight-registration tool. The two
`sample_data.generate_sample_*` modules generate test fixtures and are not part
of production inference. No automatic legacy transfer scripts are required.

## Preprocessing metadata

`ModelVersion.preprocessing` is an optional, validated JSON declaration. SQL
`NULL` means **not configured**, independently of an explicit normalization
method of `none`. Existing versions remain unconfigured after migration 0009;
no training settings are inferred from the legacy inference code.

Example declaration (illustrative, not an installed legacy training recipe):

```json
{
  "schema_version": 1,
  "steps": [
    {"type": "resample", "method": "mean"},
    {"type": "normalize", "method": "none"},
    {"type": "window", "size": 50, "tail": "drop"}
  ]
}
```

Schema 1 accepts these explicit step declarations:

- `resample`: `method` is `mean`, `min` or `max`. The target sampling rate comes
  from `input_spec.sample_rate_hz`; do not duplicate it in the step. Resampling
  must precede windowing.
- `normalize`: `method` is `none`, `standardize` or `minmax`. `none` has no fitted
  parameters. `standardize` requires fitted `mean` and strictly positive `scale`
  vectors, defining `(x - mean) / scale`. `minmax` requires fitted non-negative
  `scale` and finite `offset` vectors, defining `x * scale + offset`, plus an
  increasing two-number target `range` and explicit boolean `clip`. If clipping
  is enabled, clip the transformed values to that range. These parameters come
  from external training; this step never fits a scaler on new measurements.
- `window`: a positive integer `size` and explicit `tail` policy, `drop` or
  `reject`. `drop` excludes incomplete windows; `reject` declares that incomplete
  windows must produce an error. There can be at most one windowing step.

The ordered `steps` list preserves operation order, including normalization
before or after windowing. Fitted vectors must contain one value per feature in
`input_spec.features` order. Unknown keys, unknown versions/steps, non-finite
numbers and invalid parameters are rejected. Call `full_clean()` before saving
metadata (the weight-registration service already does this). The database also
rejects non-object JSON values; it allows SQL `NULL` for unconfigured versions.

The metadata validator only checks declarations. The executor below supports
resampling, normalization and windowing; there is no inference endpoint or
training operation yet. A declaration is not proof that the weights match it.
Schema 1 does not express legacy section
selection, zero-padding, imputation or custom feature extraction; these need
explicit step definitions before a complete recipe using them can be registered.
Stride and batch size belong to future analysis-run settings, not this field.

## Normalization primitive

`algorithms.preprocessing.normalization.normalize_samples` executes one stored `normalize`
step on `[sample, feature]` rows. It is independent of Django, legacy code and
model frameworks. Parameters must come from external training, in the same
column order as `input_spec.features`; the function never fits a scaler.

```python
from algorithms.preprocessing.normalization import normalize_samples

step = {
    "type": "normalize", "method": "standardize",
    "mean": [10, 100], "scale": [2, 20],
}
normalized = normalize_samples([[8, 60], [14, 120]], step=step)
# ((-1.0, -2.0), (2.0, 1.0))
```

`none` preserves values. `standardize` uses `(x - mean) / scale`; `minmax` uses
`x * scale + offset` with optional clipping to the stored range. Without
clipping, values outside the training range remain outside the target range.
The result contains immutable float rows; inputs and parameters are unchanged.
Invalid samples, feature-count mismatches and arithmetic overflow are rejected.
Overflow is checked before clipping so clipping cannot hide invalid arithmetic.
Empty input returns an empty tuple after validating the normalization step.

Metadata validation and execution share `validate_normalization`, ensuring that
both accept the same fitted parameter format. Sample validation is shared with
windowing in the private `preprocessing/_samples.py` module. Normalization can be called before
windowing or on each window's values; it does not change sample bounds.

## Preprocessing executor

`algorithms.preprocessing.pipeline.iter_preprocessed_windows` executes the stored steps
in order. It requires exactly one `window` step and supports any declared
`normalize` steps before or after it. `resample` steps execute before windowing,
in their declared order relative to normalization. Valid metadata without a window can still
be saved, but this window-producing executor rejects it. An unconfigured `None`
profile also fails explicitly. Resampling requires the actual input rate in
`source_sample_rate_hz`; its target comes from `input_spec.sample_rate_hz`.
An invalid or unsupported rate fails before measurements are consumed.

```python
from algorithms.preprocessing.pipeline import iter_preprocessed_windows

profile = {
    "schema_version": 1,
    "steps": [
        {"type": "normalize", "method": "standardize", "mean": [10], "scale": [2]},
        {"type": "window", "size": 2, "tail": "reject"},
    ],
}
windows = list(iter_preprocessed_windows(
    [[10], [14], [18]], preprocessing=profile,
    input_spec={"features": ["current_a"]}, stride=1, offset=100,
))
# [100, 102): ((0.0,), (2.0,))
# [101, 103): ((2.0,), (4.0,))
```

For a stored version, pass `preprocessing=model_version.preprocessing` and
`input_spec=model_version.input_spec`. Stride remains a runtime analysis setting.
No weights are loaded and no database query is made by this function.

The executor validates the entire declaration, input specification and fitted
vector lengths using the same rules as the Django metadata validators. These
rules live in the framework-independent `specifications.py` module; the Django classes keep
their existing migration-compatible paths and report Django `ValidationError`.
The executor itself uses `ValueError` for invalid input.

Samples are validated and copied before returning an iterator; all measurements
must be finite, including any dropped tail. Actual column counts must match
`input_spec.features`, but callers supply the correct feature order and actual
sampling rate because numeric rows alone cannot identify them. Without a
resampling step, a supplied source rate must match the declared model rate.
Pass each serial or section separately. Window size and stride count processed
samples; returned bounds and offsets always use the ORIGINAL input sample domain.
Divide bounds by the source rate to locate the contributing data in seconds.
After resampling, `window.end - window.start` may differ from the number of rows
in `window.values`.

Settings are also copied so later caller changes cannot affect execution.
Pre-window normalization is eager. Windows and post-window normalization are
lazy, avoiding a complete materialized array of overlapping windows. Arithmetic
errors after windowing surface during iteration and include the affected window
bounds; callers must consume the iterator to complete preprocessing. Empty input
returns no windows after configuration validation. Outputs remain immutable
`SampleWindow` objects; model-specific batching and tensor conversion are not
part of this step.

## Resampling primitive

`algorithms.preprocessing.resampling.resample_samples` aggregates `[sample, feature]` rows
using `mean`, `min` or `max`, independently for each feature. It supports equal
rates and downsampling, including fractional ratios. Upsampling is rejected
because these aggregation methods do not define an interpolation policy.

```python
from algorithms.preprocessing.resampling import resample_samples

series = resample_samples(
    [[2], [4], [10], [14], [20]], source_sample_rate_hz=1000,
    target_sample_rate_hz=500, method="mean",
)
# series.values:        ((3.0,), (12.0,), (20.0,))
# series.source_bounds: ((0, 2), (2, 4), (4, 5))
```

Sample i has time `i / source_rate`; bin k is left-closed and right-open,
`[k / target_rate, (k + 1) / target_rate)`, anchored at the supplied series start.
Decimal rates use exact rational boundaries to avoid accumulated rounding drift.
Only bins through the last sample's timestamp are produced. A final partial bin
uses its available measurements, with no padding. Window tail policy is applied
later to the resulting rows and is independent of this partial-bin behavior.
No additional filtering is applied; use the aggregation method and rates that
match the model's external training recipe.

The immutable `ResampledSeries` contains values, contributing `source_bounds`,
the original `source_sample_rate_hz` and output `sample_rate_hz`. Bounds partition
the supplied input without gaps or duplication. For fractional ratios, these
bounds describe the actual contributing samples rather than the nominal bin
edges. Normalization never changes this mapping. The executor also composes
mappings for repeated resampling steps and preserves bounds through lazy
post-window normalization.

Example execution of a stored recipe:

```python
profile = {
    "schema_version": 1,
    "steps": [
        {"type": "resample", "method": "mean"},
        {"type": "window", "size": 2, "tail": "reject"},
    ],
}
windows = list(iter_preprocessed_windows(
    [[2], [4], [10], [14]], preprocessing=profile,
    input_spec={"features": ["current_a"], "sample_rate_hz": 500},
    source_sample_rate_hz=1000, stride=1, offset=100,
))
# One window: values ((3.0,), (12.0,)), original bounds [100, 104).
# Its contributing source interval is [0.100, 0.104) seconds.
```

## Windowing primitive

`algorithms.preprocessing.windowing.iter_windows` is a standalone, standard-library-only
function. It has no Django, legacy-code, NumPy or model-framework dependency.
Pass one time series as rows in `[sample, feature]` order; the caller is
responsible for feature selection and order. For a scalar signal, wrap each value
in a one-element row. Different serials or sections require separate calls.

```python
from algorithms.preprocessing.windowing import iter_windows

windows = list(iter_windows(
    [[value] for value in range(1000)],
    window_size=50, stride=25, tail="drop", offset=0,
))
# 39 windows: [0, 50), [25, 75), ..., [950, 1000)
# windows[0].values contains 50 rows, each with one feature.
```

Each immutable `SampleWindow` has `start`, exclusive `end` and `values`.
Bounds refer to the supplied sample index domain plus `offset`; the function
does not map resampled indices back to raw timestamps. Pass a section's sample
offset when its indices should be absolute within the same sample domain.

Input is validated and snapshotted once before the iterator is returned.
Overlapping windows reuse immutable feature rows without altering source data.
The window iterator avoids materializing all windows at once. Values are finite
Python floats; empty/ragged feature rows, nonnumeric values and non-finite
numbers are rejected. Window size and stride must be positive integers.

With `drop`, incomplete end data is excluded without padding. With `reject`,
non-empty input must have at least one full window and its last complete window
must reach the end; stride gaps between windows remain intentional. Empty input
yields no windows for either policy. No section boundaries, sampling frequency,
normalization or architecture assumptions are embedded in this function.

Register a file for an existing model version:

```powershell
New-Item -ItemType Directory -Force ./backend/models/device1/lstm_ae/v1
if (Test-Path ./backend/models/device1/lstm_ae/v1/weights.bin) { throw "File already exists; choose a new version." }
Copy-Item -LiteralPath ./checkpoint -Destination ./backend/models/device1/lstm_ae/v1/weights.bin
docker compose up -d backend
docker compose exec -T backend python manage.py register_model_weights <model-version-uuid> /app/models/device1/lstm_ae/v1/weights.bin --device-folder device1
```

The command copies bytes into private storage without deserializing checkpoints.
Each version gets its own file under
`<device-folder>/<algorithm-key>/v<version>/weights.bin` relative to the models root.
For example, `device1/lstm_ae/v1/weights.bin`. Choose a distinct
folder for each device; the folder does not need to exist in the device table.
Folder names accept 1-64 letters, digits, underscores or hyphens, without path
separators. `--device-folder` is required for new files; it can be omitted when
checking an existing registration. Supplying another location does not move or
replace an existing registered file.
Repeating registration compares the stored bytes directly to the supplied file;
different weights require a new model version. Files are not deduplicated across
versions. There is no stored checksum or background integrity verification.
Existing file paths are preserved when migrating away from hashes.

Migration 0007 removes the device relationship introduced by 0005/0006 and
restores uniqueness per algorithm. It preserves model metadata and file records;
conflicting version numbers must be resolved before applying it. Database
migrations do not move stored files; an existing file path can be changed after
copying and verifying its bytes in the new directory.

Docker Compose bind-mounts the project's `./backend/models` directory at `/app/models`.
`MEDIA_ROOT` points to `/app/models`, so database paths such as
`device1/lstm_ae/v1/weights.bin` match the layout within the local models folder.
The host file is `backend/models/device1/lstm_ae/v1/weights.bin` and the container file is
`/app/models/device1/lstm_ae/v1/weights.bin`. See [the storage walkthrough](../models/README.md).
Local execution without Docker also uses the backend's `models` directory by
default; override `DJANGO_MEDIA_ROOT` to choose its storage root. The model
management API keeps file paths private. Back up the database and model folder together.
Migration 0008 updates old `model_weights/` references to this root without
moving files or adding database relationships.

## Optional analysis images

**Generate anomaly images** is enabled by default. **Generate normal images** is
an independent option and is off by default. The API accepts `generate_images`
and `generate_normal_images` on `POST /api/batch-analysis-runs/`. Only selected
successful sections get a PNG. Input and mean reconstruction share one plot, with
window boundaries, score labels and yellow/red bands from the two thresholds.
Only bound model-input signals are plotted; there is no separate MSE panel.
The dashboard includes healthy serials. The Sections table shows anomalous and unassessed rows.

### On-demand serial PDF

Use **PDF** beside a serial in the batch report or in its chart page. The download
contains all tests in the selected analysis for that serial, saved section scores,
thresholds and anomaly intervals. Available saved PNGs for anomalous sections are
included. Missing or unrequested images do not block the numerical report.

PDFs are built in memory for each request. No PDF file, database record, background
export or server cache is created. Export never reloads weights, reads raw signal
samples or runs inference. Historical decisions use the execution snapshots;
unfinished analyses are explicitly marked as partial.

Images reuse predictions from the original inference; neither data nor models
are loaded again. Overlapping reconstruction windows keep the first stride of
each window and the complete final tail. Plot values stay in preprocessing/model
space, including any normalization; they are not presented as physical units.
Time is in seconds at the processed sample rate, anchored to the section start.
Display sampling keeps first/last/min/max per bucket to retain peaks with bounded
plot memory. Scoring always uses every complete window, independently of plotting.

The **Images** column links only sections with saved anomalous windows.
Optional normal-section PNG files are stored without adding them to the table.
Image links open the original PNG in a new tab. Unopened links are red; opened
links are gray with a checkmark. Opening history is kept in browser storage per
user and analysis job, survives reloads, and is not a shared review/audit record.
Primary clicks, keyboard activation and middle clicks mark a link as opened.
Links show the test and section; the configuration appears on hover or when needed
to distinguish multiple models in the same section. Three links are initially
visible. A compact additional-count toggle reveals the rest in a scrollable list;
PNG files are fetched only when opened. Window counts do not multiply images:
each successful section/model analysis has at most one saved PNG.

Files live under
`MEDIA_ROOT/analysis-images/`, separate from device weight directories, and survive
container replacement through the existing private-storage mount. Back up this
folder with the database. The authenticated, job-scoped `/image/?analysis=<uuid>`
endpoint requires report permissions; storage paths are never returned to clients.
Add `download=1` to download rather than display an image.

An image-rendering/storage failure sets `AnalysisRun.image_error` and is shown in
the dashboard; scored results remain successful. Image generation must finish
before the task completes. Old runs remain readable without images and are never
rerun automatically. Filesystem writes and database commits are not atomic;
ordinary commit failures remove the new file, but a killed process can leave an
unreferenced image requiring later cleanup.

## Files on other disks or network shares

The source path must be readable by the backend process. In Docker, a host path
or network share must first be mounted into the Linux container; a Windows drive
letter or UNC path alone is not accessible inside it. Registering a mounted
source still copies the file into the configured private storage.

The destination can also be a mounted network filesystem: mount it at
`/app/models` instead of the project's `./backend/models` folder (or configure
`DJANGO_MEDIA_ROOT` to its container root). The backend needs read/write permissions. Database file
references stay relative to that storage root. Object storage or direct HTTP
links require a separate Django storage backend; they are not configured here.

If a registered file is unavailable, registration fails with a storage error
instead of silently replacing it. Reconnect its storage or restore its backup.
Database transactions cannot roll back filesystem writes. If a database commit
fails after a file is saved, registration compares and reuses that version's
orphaned file on retry; a different file is rejected.
