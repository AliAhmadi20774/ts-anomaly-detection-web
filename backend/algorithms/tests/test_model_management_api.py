from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import torch
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APITransactionTestCase

from algorithms.analysis_jobs.jobs import process_next_job
from algorithms.models import Algorithm, AnalysisRun, ModelArtifact, ModelVersion, SectionModelConfig
from algorithms.runtimes.lstm_ae import LSTMArchitecture, LSTMAutoencoder
from algorithms.services.artifacts import register_weights
from algorithms.services.model_cache import model_cache
from devices.models import DeviceRun, DeviceType, MeasurementBatch, SignalDefinition, SignalTrace, TestDefinition, TestRun


@override_settings(ANALYSIS_BATCH_WORKERS=1)
class ModelManagementApiTests(APITransactionTestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.media_root = Path(directory.name)
        media = override_settings(MEDIA_ROOT=directory.name)
        media.enable()
        self.addCleanup(media.disable)
        self.addCleanup(model_cache.clear)
        Algorithm.objects.get_or_create(key="lstm_ae", defaults={"name": "LSTM Autoencoder"})
        self.admin = get_user_model().objects.create_superuser(username="model-admin")
        self.client.force_authenticate(self.admin)
        self.url = reverse("managed-model-list")
        self.options_url = reverse("model-version-list")

    def create(self, **overrides):
        return self.client.post(self.url, {
            "version": 1,
            "architecture_params": {"hidden_size": 2, "num_layers": 1, "dropout": 0},
            "input_spec": {"features": ["current", "pressure"], "sample_rate_hz": 100},
            "preprocessing": {"schema_version": 1, "steps": [{"type": "window", "size": 2, "tail": "drop"}]},
            **overrides,
        }, format="json")

    def weights(self, *, hidden_size=2, features=("current", "pressure")):
        checkpoint = BytesIO()
        torch.save(LSTMAutoencoder(LSTMArchitecture(hidden_size, 1, 0), features).state_dict(), checkpoint)
        return SimpleUploadedFile("checkpoint.pt", checkpoint.getvalue())

    def upload(self, version, checkpoint):
        return self.client.post(
            reverse("managed-model-weights", args=[version]), {"file": checkpoint}, format="multipart",
        )

    def test_upload_uses_algorithm_and_version_to_store_weights(self):
        version = self.create(version=12).data["id"]
        checkpoint = self.weights()
        contents = checkpoint.read()
        checkpoint.seek(0)

        response = self.upload(version, checkpoint)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["status"], "ready")
        artifact = ModelVersion.objects.get(pk=version).weights
        self.assertEqual(artifact.file.name, "lstm_ae/v12/weights.bin")
        self.assertEqual((self.media_root / artifact.file.name).read_bytes(), contents)

    def test_create_upload_assign_analyze_and_keep_original_report(self):
        created = self.create()
        self.assertEqual(created.status_code, 201, created.data)
        version = created.data["id"]
        self.assertEqual(created.data["status"], "awaiting_weights")
        self.assertEqual(self.client.get(self.options_url).data["results"], [])

        device = DeviceType.objects.create(name="Bench")
        test = TestDefinition.objects.create(device_type=device, name="Hold", sample_rate_hz=100)
        current = SignalDefinition.objects.create(test=test, name="Amps")
        pressure = SignalDefinition.objects.create(test=test, name="Pressure")
        batch = MeasurementBatch.objects.create(recorded_by=self.admin)
        serial = DeviceRun.objects.create(batch=batch, device_type=device, serial_number="CHECKLIST")
        run = TestRun.objects.create(test=test, device_run=serial)
        SignalTrace.objects.create(test_run=run, signal_definition=current, samples=[1, 2, 3, 4])
        SignalTrace.objects.create(test_run=run, signal_definition=pressure, samples=[4, 3, 2, 1])
        section = self.client.post(reverse("test-section-list"), {
            "test": str(test.pk), "name": "Hold", "start_sample": 0, "end_sample": 4,
        }, format="json")
        self.assertEqual(section.status_code, 201, section.data)
        config_data = {
            "section": section.data["id"], "name": "Main", "model_version": version, "threshold": 1,
            "critical_threshold": 9, "stride": 2, "batch_size": 2,
            "inference_params": {"reconstruction_repeats": 1},
            "inputs": [{"feature_name": "pressure", "signal": str(pressure.pk)},
                       {"feature_name": "current", "signal": str(current.pk)}],
        }
        config_url = reverse("section-configuration-list")
        self.assertEqual(self.client.post(config_url, config_data, format="json").status_code, 400)

        uploaded = self.upload(version, self.weights())
        self.assertEqual(uploaded.status_code, 200, uploaded.data)
        self.assertEqual(uploaded.data["status"], "ready")
        options = self.client.get(self.options_url).data["results"]
        self.assertEqual([(row["id"], row["features"]) for row in options], [(version, ["current", "pressure"])])
        config = self.client.post(config_url, config_data, format="json")
        self.assertEqual(config.status_code, 201, config.data)
        job = self.client.post(reverse("analysis-job-list"), {
            "batch": str(batch.pk), "tests": [str(test.pk)], "generate_images": False,
        }, format="json")
        self.assertEqual(job.status_code, 202, job.data)
        self.assertTrue(process_next_job())
        analysis = AnalysisRun.objects.get(job_task__job_id=job.data["id"])
        self.assertEqual(analysis.status, "succeeded", analysis.error_message)
        self.assertEqual(list(analysis.windows.values_list("start_sample", "end_sample")), [(0, 2), (2, 4)])

        changed = self.upload(version, self.weights())
        self.assertEqual(changed.status_code, 400, changed.data)
        self.assertEqual(self.client.patch(reverse("managed-model-detail", args=[version]), {"version": 2}).status_code, 405)
        next_version = self.create(version=2).data["id"]
        self.assertEqual(self.upload(next_version, self.weights()).status_code, 200)
        updated = self.client.patch(reverse("section-configuration-detail", args=[config.data["id"]]), {
            "model_version": next_version, "inputs": config_data["inputs"],
        }, format="json")
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(str(SectionModelConfig.objects.get(pk=config.data["id"]).model_version_id), next_version)
        analysis.refresh_from_db()
        self.assertEqual(str(analysis.model_version_id), version)
        self.assertEqual(analysis.windows.count(), 2)

    def test_invalid_setup_duplicate_and_incompatible_weights_are_rejected(self):
        self.assertIn("architecture_params", self.create(architecture_params={"hidden_size": 2}).data)
        self.assertIn("input_spec", self.create(input_spec={"features": ["current"]}).data)
        self.assertIn("preprocessing", self.create(preprocessing={"schema_version": 1, "steps": [
            {"type": "normalize", "method": "none"},
        ]}).data)
        version = self.create().data["id"]
        duplicate = self.create()
        self.assertEqual(duplicate.status_code, 400)
        self.assertIn("version", duplicate.data)
        for checkpoint in (self.weights(hidden_size=3), self.weights(features=("current",)),
                           SimpleUploadedFile("broken.pt", b"invalid weights")):
            response = self.upload(version, checkpoint)
            self.assertEqual(response.status_code, 400, response.data)
            self.assertIn("file", response.data)
        self.assertFalse(ModelArtifact.objects.exists())
        self.assertEqual(list(self.media_root.iterdir()), [])
        self.assertIsNone(ModelVersion.objects.get(pk=version).weights_id)

    def test_legacy_artifact_is_selectable_only_after_validating_its_original_bytes(self):
        version = self.create().data["id"]
        checkpoint = self.weights()
        artifact = register_weights(version, checkpoint, device_folder="legacy")
        stored_path = Path(artifact.file.path)
        contents = stored_path.read_bytes()
        self.assertEqual(self.client.get(reverse("managed-model-detail", args=[version])).data["status"], "needs_validation")
        self.assertEqual(self.client.get(self.options_url).data["results"], [])
        self.assertEqual(self.upload(version, self.weights()).status_code, 400)
        url = reverse("managed-model-validate-weights", args=[version])
        validated = self.client.post(url)
        self.assertEqual(validated.status_code, 200, validated.data)
        self.assertEqual(validated.data["status"], "ready")
        self.assertEqual(ModelVersion.objects.get(pk=version).weights_id, artifact.pk)
        self.assertEqual(stored_path.read_bytes(), contents)
        self.assertEqual(self.client.get(self.options_url).data["results"][0]["id"], version)

    def test_validate_stored_weights_rejects_incompatible_and_missing_files(self):
        version = self.create().data["id"]
        artifact = register_weights(version, self.weights(hidden_size=3), device_folder="legacy")
        url = reverse("managed-model-validate-weights", args=[version])
        response = self.client.post(url)
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("file", response.data)
        Path(artifact.file.path).unlink()
        response = self.client.post(url)
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIsNone(ModelVersion.objects.get(pk=version).weights_validated_at)
        self.assertEqual(self.client.get(self.options_url).data["results"], [])

    def test_model_view_permission_alone_cannot_create_or_upload(self):
        version = self.create().data["id"]
        reader = get_user_model().objects.create_user(username="model-reader")
        reader.user_permissions.add(Permission.objects.get(content_type__app_label="algorithms", codename="view_modelversion"))
        self.client.force_authenticate(reader)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.create(version=2).status_code, 403)
        self.assertEqual(self.upload(version, self.weights()).status_code, 403)
        self.assertEqual(self.client.post(reverse("managed-model-validate-weights", args=[version])).status_code, 403)

    def test_models_requires_authentication(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_failed_database_write_during_upload_leaves_no_orphan_and_allows_retry_with_new_weights(self):
        version = self.create(version=7).data["id"]
        with patch.object(ModelVersion, "save", side_effect=DatabaseError("db unavailable")):
            with self.assertRaises(DatabaseError):
                self.upload(version, self.weights())
        self.assertFalse(ModelArtifact.objects.exists())
        self.assertEqual(list(self.media_root.rglob("*.bin")), [])
        self.assertIsNone(ModelVersion.objects.get(pk=version).weights_id)

        retry = self.upload(version, self.weights())
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertEqual(retry.data["status"], "ready")
        self.assertEqual(ModelArtifact.objects.count(), 1)
