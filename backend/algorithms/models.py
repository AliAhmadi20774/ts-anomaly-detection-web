from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models.lookups import Exact
from django.utils import timezone

from algorithms.runtimes.registry import validate_inference_params
from algorithms.validators import (
    InputSpecValidator, JsonObjectValidator, NonNegativeFiniteValidator, PositiveFiniteValidator,
    PreprocessingValidator,
)


class Algorithm(models.Model):
    """Identify an algorithm family independently of its trained model versions."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    key = models.CharField(
        max_length=64,
        unique=True,
        validators=[RegexValidator(
            r"\A[a-z][a-z0-9_]*\Z",
            "Use lowercase letters, digits and underscores, starting with a letter.",
        )],
    )
    name = models.CharField(
        max_length=160,
        validators=[RegexValidator(r"\S", "Name must contain a non-whitespace character.")],
    )

    class Meta:
        db_table = "algorithms"
        ordering = ["name", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(key__regex=r"\A[a-z][a-z0-9_]*\Z"),
                name="algorithms_key_format",
            ),
            models.CheckConstraint(
                condition=models.Q(name__regex=r"\S"),
                name="algorithms_name_not_blank",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class ModelArtifact(models.Model):
    """Track a private stored weights file independently of model metadata."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    file = models.FileField(max_length=255, unique=True)
    size_bytes = models.PositiveBigIntegerField(validators=[MinValueValidator(1)])

    class Meta:
        db_table = "model_artifacts"
        constraints = [
            models.CheckConstraint(condition=models.Q(size_bytes__gt=0), name="model_artifacts_size_positive"),
            models.CheckConstraint(condition=models.Q(file__regex=r"\S"), name="model_artifacts_file_not_blank"),
        ]

    def __str__(self) -> str:
        return self.file.name


class ModelVersion(models.Model):
    """Describe one trained model version without coupling columns to its architecture."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    algorithm = models.ForeignKey(Algorithm, on_delete=models.PROTECT, related_name="model_versions")
    version = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    architecture_params = models.JSONField(default=dict, blank=True, validators=[JsonObjectValidator()])
    input_spec = models.JSONField(validators=[InputSpecValidator()])
    preprocessing = models.JSONField(default=None, null=True, blank=True, validators=[PreprocessingValidator()])
    weights = models.ForeignKey(
        ModelArtifact, on_delete=models.PROTECT, null=True, blank=True, related_name="model_versions",
    )
    weights_validated_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        db_table = "model_versions"
        ordering = ["algorithm", "version"]
        permissions = [("manage_models", "Can register model versions and weights")]
        constraints = [
            models.UniqueConstraint(fields=["algorithm", "version"], name="model_versions_algorithm_version_unique"),
            models.CheckConstraint(condition=models.Q(version__gt=0), name="model_versions_version_positive"),
            models.CheckConstraint(
                condition=models.Q(weights_validated_at__isnull=True) | models.Q(weights__isnull=False),
                name="model_versions_validation_has_weights",
            ),
            models.CheckConstraint(
                condition=Exact(
                    models.Func("architecture_params", function="jsonb_typeof", output_field=models.CharField()),
                    models.Value("object"),
                ),
                name="model_versions_architecture_object",
            ),
            models.CheckConstraint(
                condition=Exact(
                    models.Func("input_spec", function="jsonb_typeof", output_field=models.CharField()),
                    models.Value("object"),
                ),
                name="model_versions_input_object",
            ),
            models.CheckConstraint(
                condition=models.Q(preprocessing__isnull=True) | Exact(
                    models.Func("preprocessing", function="jsonb_typeof", output_field=models.CharField()),
                    models.Value("object"),
                ),
                name="model_versions_preprocessing_object",
            ),
        ]

    def clean(self):
        super().clean()
        # Allow an empty object, while rejecting empty non-object values that
        # Django skips during field validation when blank=True.
        try:
            JsonObjectValidator()(self.architecture_params)
        except ValidationError as error:
            raise ValidationError({"architecture_params": error.messages}) from error
        try:
            validator = PreprocessingValidator()
            # Validate empty non-None values too: blank=True skips field validation.
            validator(self.preprocessing)
            validator.validate_input(self.preprocessing, self.input_spec)
        except ValidationError as error:
            raise ValidationError({"preprocessing": error.messages}) from error

    def __str__(self) -> str:
        return f"{self.algorithm.key} v{self.version}"


class TestSection(models.Model):
    """A reusable half-open interval in a test definition's original samples."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    test = models.ForeignKey("devices.TestDefinition", on_delete=models.PROTECT, related_name="analysis_sections")
    name = models.CharField(max_length=160, validators=[RegexValidator(r"\S", "Name must not be blank.")])
    position = models.PositiveIntegerField()
    start_sample = models.PositiveBigIntegerField()
    end_sample = models.PositiveBigIntegerField()

    class Meta:
        db_table = "test_sections"
        ordering = ["test_id", "position", "id"]
        constraints = [
            models.UniqueConstraint(fields=["test", "name"], name="test_sections_name_unique"),
            models.UniqueConstraint(fields=["test", "position"], name="test_sections_position_unique"),
            models.CheckConstraint(condition=models.Q(name__regex=r"\S"), name="test_sections_name_not_blank"),
            models.CheckConstraint(condition=models.Q(end_sample__gt=models.F("start_sample")), name="test_sections_bounds"),
        ]

    def __str__(self) -> str:
        return self.name


class SectionModelConfig(models.Model):
    """Select a model and explicit decision/execution settings for one section.

    Separate named configurations can reuse a model on different input signals
    in the same section. Trained preprocessing remains on ModelVersion.
    """

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    section = models.ForeignKey(TestSection, on_delete=models.PROTECT, related_name="model_configs")
    name = models.CharField(max_length=160, validators=[RegexValidator(r"\S", "Name must not be blank.")])
    model_version = models.ForeignKey(ModelVersion, on_delete=models.PROTECT, related_name="section_configs")
    threshold = models.FloatField(validators=[NonNegativeFiniteValidator()])
    critical_threshold = models.FloatField(validators=[NonNegativeFiniteValidator()])
    stride = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    batch_size = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    inference_params = models.JSONField(validators=[JsonObjectValidator()])

    class Meta:
        db_table = "section_model_configs"
        ordering = ["section_id", "name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["section", "name"], name="section_configs_name_unique"),
            models.CheckConstraint(condition=models.Q(name__regex=r"\S"), name="section_configs_name_not_blank"),
            models.CheckConstraint(condition=models.Q(threshold__gte=0, threshold__lt=float("inf")), name="section_configs_threshold_finite"),
            models.CheckConstraint(
                condition=models.Q(critical_threshold__gte=models.F("threshold"), critical_threshold__lt=float("inf")),
                name="section_configs_critical_order",
            ),
            models.CheckConstraint(condition=models.Q(stride__gt=0), name="section_configs_stride_positive"),
            models.CheckConstraint(condition=models.Q(batch_size__gt=0), name="section_configs_batch_positive"),
            models.CheckConstraint(
                condition=Exact(
                    models.Func("inference_params", function="jsonb_typeof", output_field=models.CharField()),
                    models.Value("object"),
                ),
                name="section_configs_params_object",
            ),
        ]

    def clean(self):
        super().clean()
        if (type(self.critical_threshold) in (int, float) and type(self.threshold) in (int, float)
                and self.critical_threshold < self.threshold):
            raise ValidationError({"critical_threshold": "Critical threshold must be at least the anomaly threshold."})
        if self.model_version_id:
            try:
                algorithm_key = self.model_version.algorithm.key
            except ObjectDoesNotExist:
                return  # Field validation reports missing foreign keys.
            try:
                validate_inference_params(algorithm_key, self.inference_params)
            except ValueError as error:
                raise ValidationError({"inference_params": str(error)}) from error

    def __str__(self) -> str:
        return self.name


class SectionModelInput(models.Model):
    """Bind one trained input feature to an explicit physical signal definition."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    config = models.ForeignKey(SectionModelConfig, on_delete=models.CASCADE, related_name="inputs")
    feature_name = models.CharField(max_length=160)
    signal = models.ForeignKey("devices.SignalDefinition", on_delete=models.PROTECT, related_name="model_inputs")

    class Meta:
        db_table = "section_model_inputs"
        ordering = ["feature_name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["config", "feature_name"], name="section_inputs_feature_unique"),
            models.CheckConstraint(condition=models.Q(feature_name__regex=r"\A\S(?:.*\S)?\Z"), name="section_inputs_feature_trimmed"),
        ]

    def clean(self):
        super().clean()
        if self.config_id:
            try:
                config = self.config
                signal = self.signal if self.signal_id else None
            except ObjectDoesNotExist:
                return  # Field validation reports missing foreign keys.
            InputSpecValidator()(config.model_version.input_spec)
            if self.feature_name not in config.model_version.input_spec["features"]:
                raise ValidationError({"feature_name": "Feature must appear in the model's input_spec.features."})
            if signal is not None and signal.test_id != config.section.test_id:
                raise ValidationError({"signal": "Signal must belong to the section's test definition."})

    def __str__(self) -> str:
        return self.feature_name


class BatchAnalysisRun(models.Model):
    """A durable request to analyze an imported batch, independently of HTTP."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        INTERRUPTED = "interrupted", "Interrupted"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    batch = models.ForeignKey("devices.MeasurementBatch", on_delete=models.PROTECT, related_name="analysis_jobs")
    tests = models.ManyToManyField("devices.TestDefinition", through="BatchAnalysisTestSelection", related_name="analysis_jobs")
    all_tests = models.BooleanField(default=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    max_workers = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    generate_images = models.BooleanField(default=False)
    generate_normal_images = models.BooleanField(default=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    run_token = models.UUIDField(null=True, blank=True, editable=False)

    class Meta:
        db_table = "batch_analysis_runs"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["batch", "-created_at"], name="batch_analysis_created_idx"),
            models.Index(fields=["status", "created_at"], name="batch_analysis_queue_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["batch"], condition=models.Q(status__in=["queued", "running"]), name="batch_analysis_one_active",
            ),
            models.CheckConstraint(condition=models.Q(max_workers__gt=0), name="batch_analysis_workers_positive"),
            models.CheckConstraint(condition=models.Q(status__in=["queued", "running", "completed", "failed", "interrupted"]), name="batch_analysis_status_valid"),
        ]


class BatchAnalysisTestSelection(models.Model):
    job = models.ForeignKey(BatchAnalysisRun, on_delete=models.CASCADE, related_name="test_selections")
    test = models.ForeignKey("devices.TestDefinition", on_delete=models.PROTECT)
    test_name = models.TextField()

    class Meta:
        db_table = "batch_analysis_test_selections"
        ordering = ["test_name", "test_id"]
        constraints = [models.UniqueConstraint(fields=["job", "test"], name="batch_analysis_test_unique")]


class BatchAnalysisTask(models.Model):
    """One planned section, or a missing/unconfigured test, with saved labels."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        MISSING_TEST = "missing_test", "Missing test"
        UNCONFIGURED = "unconfigured", "Unconfigured"
        INTERRUPTED = "interrupted", "Interrupted"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    job = models.ForeignKey(BatchAnalysisRun, on_delete=models.CASCADE, related_name="items")
    position = models.PositiveIntegerField()
    device_run = models.ForeignKey("devices.DeviceRun", on_delete=models.PROTECT)
    serial_number = models.CharField(max_length=128)
    test = models.ForeignKey("devices.TestDefinition", on_delete=models.PROTECT)
    test_name = models.TextField()
    test_run = models.ForeignKey("devices.TestRun", on_delete=models.PROTECT, null=True, blank=True)
    config = models.ForeignKey(SectionModelConfig, on_delete=models.PROTECT, null=True, blank=True)
    section_name = models.CharField(max_length=160, blank=True)
    config_name = models.CharField(max_length=160, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices)
    error_message = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "batch_analysis_tasks"
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["job", "position"], name="batch_analysis_task_position"),
            models.CheckConstraint(condition=models.Q(status__in=["pending", "running", "succeeded", "failed", "missing_test", "unconfigured", "interrupted"]), name="batch_analysis_task_status"),
        ]


class AnalysisRun(models.Model):
    """One analysis attempt, preserving the settings actually used at execution.

    Foreign keys identify the original records. Historical interpretation uses
    threshold, source_sample_rate_hz and settings_snapshot, never live settings.
    Create and finish runs through services.inference.run_analysis.
    """

    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    batch_task = models.OneToOneField(
        BatchAnalysisTask, on_delete=models.PROTECT, related_name="analysis", null=True, blank=True,
    )
    test_run = models.ForeignKey("devices.TestRun", on_delete=models.PROTECT, related_name="analysis_runs")
    config = models.ForeignKey(SectionModelConfig, on_delete=models.PROTECT, related_name="analysis_runs")
    model_version = models.ForeignKey(ModelVersion, on_delete=models.PROTECT, related_name="analysis_runs")
    threshold = models.FloatField(validators=[NonNegativeFiniteValidator()])
    critical_threshold = models.FloatField(null=True, blank=True, validators=[NonNegativeFiniteValidator()])
    source_sample_rate_hz = models.FloatField(validators=[PositiveFiniteValidator()])
    settings_snapshot = models.JSONField(validators=[JsonObjectValidator()])
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.RUNNING)
    started_at = models.DateTimeField(default=timezone.now, editable=False)
    finished_at = models.DateTimeField(null=True, blank=True, editable=False)
    error_message = models.TextField(blank=True)

    # Private report output, separate from device model weight directories.
    image = models.FileField(upload_to="analysis-images/%Y/%m/", max_length=255, blank=True)
    image_error = models.BooleanField(default=False)

    class Meta:
        db_table = "analysis_runs"
        ordering = ["-started_at", "-id"]
        indexes = [models.Index(fields=["test_run", "-started_at"], name="analysis_runs_test_started_idx")]
        constraints = [
            models.CheckConstraint(condition=models.Q(threshold__gte=0, threshold__lt=float("inf")), name="analysis_runs_threshold_finite"),
            models.CheckConstraint(
                condition=models.Q(critical_threshold__isnull=True) | models.Q(
                    critical_threshold__gte=models.F("threshold"), critical_threshold__lt=float("inf"),
                ),
                name="analysis_runs_critical_order",
            ),
            models.CheckConstraint(condition=models.Q(source_sample_rate_hz__gt=0, source_sample_rate_hz__lt=float("inf")), name="analysis_runs_rate_positive"),
            models.CheckConstraint(
                condition=Exact(
                    models.Func("settings_snapshot", function="jsonb_typeof", output_field=models.CharField()),
                    models.Value("object"),
                ),
                name="analysis_runs_snapshot_object",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(status="running", finished_at__isnull=True, error_message="")
                    | models.Q(status="succeeded", finished_at__isnull=False, error_message="")
                    | (models.Q(status="failed", finished_at__isnull=False) & ~models.Q(error_message=""))
                ),
                name="analysis_runs_status_consistent",
            ),
            models.CheckConstraint(
                condition=models.Q(finished_at__isnull=True) | models.Q(finished_at__gte=models.F("started_at")),
                name="analysis_runs_time_order",
            ),
        ]


class WindowResult(models.Model):
    """One joint score over a half-open interval of original signal samples."""

    class Status(models.TextChoices):
        NORMAL = "normal", "Normal"
        ANOMALY = "anomaly", "Anomaly"

    analysis_run = models.ForeignKey(AnalysisRun, on_delete=models.CASCADE, related_name="windows")
    start_sample = models.PositiveBigIntegerField()
    end_sample = models.PositiveBigIntegerField()
    score = models.FloatField(validators=[NonNegativeFiniteValidator()])
    status = models.CharField(max_length=16, choices=Status.choices)

    class Meta:
        db_table = "window_results"
        ordering = ["start_sample", "end_sample"]
        constraints = [
            models.UniqueConstraint(fields=["analysis_run", "start_sample", "end_sample"], name="window_results_bounds_unique"),
            models.CheckConstraint(condition=models.Q(end_sample__gt=models.F("start_sample")), name="window_results_bounds_valid"),
            models.CheckConstraint(condition=models.Q(score__gte=0, score__lt=float("inf")), name="window_results_score_finite"),
            models.CheckConstraint(condition=models.Q(status__in=["normal", "anomaly"]), name="window_results_status_valid"),
        ]

    @property
    def severity(self) -> str:
        if self.status == self.Status.NORMAL:
            return "normal"
        upper = self.analysis_run.critical_threshold
        if upper is None:
            return "anomaly"
        return "critical" if self.score > upper else "warning"

    @property
    def start_time_s(self) -> float:
        return self.start_sample / self.analysis_run.source_sample_rate_hz

    @property
    def end_time_s(self) -> float:
        return self.end_sample / self.analysis_run.source_sample_rate_hz
