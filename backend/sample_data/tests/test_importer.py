import gzip
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import OperationalError, connection
from django.urls import reverse
from rest_framework.test import APITestCase, APITransactionTestCase

from dat_imports.preview import DatPreviewService
from dat_imports.proto import dat_pb2
from devices.models import DeviceRun, DeviceType, MeasurementBatch, SignalDefinition, SignalTrace, TestDefinition, TestRun


class DatImportFixtures:
    @classmethod
    def create_fixtures(cls) -> None:
        cls.user = get_user_model().objects.create_superuser(username="import-admin", password="import-test-password")
        device = cls.device = DeviceType.objects.create(name="Motor")
        for name in ("test1", "test2"):
            definition = TestDefinition.objects.create(name=name, device_type=device, sample_rate_hz=1000)
            for signal_name in ("temperature_c", "voltage_v"):
                SignalDefinition.objects.create(name=signal_name, test=definition)

    def setUp(self) -> None:
        self.client.force_authenticate(self.user)
        self.url = reverse("dat-import")

    def post_import(self, data, **kwargs):
        return self.client.post(self.url, {"device_type": str(self.device.pk), **data}, **kwargs)

    def make_upload(self, *, second_test="test2", second_date="2026-11-20T10:30:00+03:30", serial="SN-001", extra_serial=None, extra_device_series="Motor"):
        root = dat_pb2.Array_ProtoDevice()
        device = root.items.add(deviceSeries="Motor", serialNumber=serial)
        for name, date in (("test1", "2026-11-20T10:30:00+03:30"), (second_test, second_date)):
            test = device.testResult.add(testName=name, operatorName="operator-1", date=date)
            test.signals.add(name="temperature_c").data.extend([20.0, 21.0, 22.0])
            test.signals.add(name="voltage_v").data.extend([11.0, 12.0, 13.0])
            table = test.flatResultDataTable
            table.ColumnNames.extend(["Signal", "RMS"])
            table.ColumnCount = 2
            table.FlattendRows.extend(["temperature_c", "21", "voltage_v", "12"])
        if extra_serial:
            extra = root.items.add(deviceSeries=extra_device_series, serialNumber=extra_serial)
            extra.testResult.extend(device.testResult)
        return SimpleUploadedFile("sample.dat", gzip.compress(root.SerializeToString()), content_type="application/octet-stream")


class DatImportApiTests(DatImportFixtures, APITestCase):
    @classmethod
    def setUpTestData(cls) -> None:
        cls.create_fixtures()

    def test_import_stores_all_samples(self) -> None:
        response = self.post_import({"files": [self.make_upload()]}, format="multipart")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["summary"]["test_runs"], 2)
        self.assertEqual(response.data["files"][0]["status"], "imported")
        self.assertEqual(TestRun.objects.count(), 2)
        self.assertEqual(MeasurementBatch.objects.count(), 1)
        self.assertEqual(DeviceRun.objects.count(), 1)
        self.assertEqual(SignalTrace.objects.count(), 4)
        run = TestRun.objects.get(test__name="test1")
        self.assertEqual(run.device_run.test_runs.count(), 2)
        self.assertEqual(run.created_at, run.device_run.batch.created_at)
        self.assertEqual(response.data["batch"]["devices"][0]["serial_number"], "SN-001")
        self.assertEqual(len(response.data["batch"]["devices"][0]["tests"]), 2)
        batch_detail = self.client.get(reverse("measurement-batch-detail", args=[run.device_run.batch_id]))
        self.assertEqual(batch_detail.status_code, 200)
        self.assertEqual(batch_detail.data["devices"][0]["serial_number"], "SN-001")
        self.assertEqual(len(batch_detail.data["devices"][0]["tests"]), 2)
        self.assertEqual(run.source_operator_name, "operator-1")
        self.assertEqual(run.flat_result_data["flattened_rows"], ["temperature_c", "21", "voltage_v", "12"])
        signal = run.signal_traces.get(signal_definition__name="temperature_c")
        self.assertEqual(signal.samples, [20.0, 21.0, 22.0])
        signal_list = self.client.get(reverse("test-run-signals", args=[run.pk]))
        self.assertEqual(signal_list.status_code, 200)
        self.assertEqual(len(signal_list.data), 2)
        detail = self.client.get(reverse("test-run-signal-samples", args=[run.pk, signal.pk]))
        self.assertEqual(detail.data["samples"], signal.samples)

    def test_imported_serial_can_change_only_when_one_test_run_remains(self) -> None:
        response = self.post_import({"files": [self.make_upload()]}, format="multipart")
        self.assertEqual(response.status_code, 200, response.data)
        run = TestRun.objects.get(test__name="test1")
        detail = reverse("test-run-detail", args=[run.pk])
        payload = {"device_serial_number": "SN-002"}

        response = self.client.patch(detail, payload, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("device_serial_number", response.data)
        self.assertEqual(DeviceRun.objects.get().serial_number, "SN-001")

        TestRun.objects.get(test__name="test2").delete()
        response = self.client.patch(detail, payload, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["device_serial_number"], "SN-002")
        self.assertEqual(DeviceRun.objects.get().serial_number, "SN-002")

    def test_selected_device_type_is_required_and_mismatched_files_are_rejected(self) -> None:
        missing = self.client.post(self.url, {"files": [self.make_upload()]}, format="multipart")
        self.assertEqual(missing.status_code, 400)
        self.assertIn("device_type", missing.data)
        response = self.post_import({"files": [
            self.make_upload(extra_serial="SN-002", extra_device_series="Pump"), self.make_upload(),
        ]}, format="multipart")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([item["status"] for item in response.data["files"]], ["error", "imported"])
        self.assertIn("does not match", response.data["files"][0]["errors"][0])
        self.assertEqual(TestRun.objects.count(), 2)
        self.assertEqual(DeviceRun.objects.count(), 1)
        self.assertEqual(MeasurementBatch.objects.count(), 1)

    def test_same_named_device_type_cannot_import_using_other_definition(self) -> None:
        duplicate = DeviceType.objects.create(name="Motor")
        response = self.client.post(self.url, {"device_type": str(duplicate.pk), "files": [self.make_upload()]}, format="multipart")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["files"][0]["status"], "error")
        self.assertIn("registered more than once", response.data["files"][0]["errors"][0])
        self.assertFalse(TestRun.objects.exists())


    def test_same_dat_can_be_imported_in_two_separate_batches(self) -> None:
        first = self.post_import({"files": [self.make_upload()]}, format="multipart")
        second = self.post_import({"files": [self.make_upload()]}, format="multipart")
        self.assertEqual(first.data["files"][0]["status"], "imported")
        self.assertEqual(second.data["files"][0]["status"], "imported")
        self.assertNotEqual(first.data["batch"]["id"], second.data["batch"]["id"])
        self.assertEqual(MeasurementBatch.objects.count(), 2)
        self.assertEqual(DeviceRun.objects.count(), 2)
        self.assertEqual(TestRun.objects.count(), 4)
        self.assertEqual(SignalTrace.objects.count(), 8)

    def test_same_dat_can_appear_twice_in_one_batch(self) -> None:
        response = self.post_import({"files": [self.make_upload(), self.make_upload()]}, format="multipart")
        self.assertEqual([item["status"] for item in response.data["files"]], ["imported", "imported"])
        self.assertEqual(MeasurementBatch.objects.count(), 1)
        self.assertEqual(DeviceRun.objects.count(), 1)
        self.assertEqual(DeviceRun.objects.get().test_runs.count(), 4)

    def test_multiple_files_share_one_batch_timestamp(self) -> None:
        response = self.post_import({"files": [
            self.make_upload(serial="SN-001"), self.make_upload(serial="SN-002"),
        ]}, format="multipart")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["summary"]["test_runs"], 4)
        self.assertEqual(MeasurementBatch.objects.count(), 1)
        self.assertEqual(DeviceRun.objects.count(), 2)
        self.assertEqual({run.created_at for run in TestRun.objects.all()}, {MeasurementBatch.objects.get().created_at})
        self.assertEqual({device.test_runs.count() for device in DeviceRun.objects.all()}, {2})

    def test_same_serial_in_multiple_files_stays_under_one_device_run(self) -> None:
        response = self.post_import({"files": [
            self.make_upload(),
            self.make_upload(second_date="2026-11-21T10:30:00+03:30"),
        ]}, format="multipart")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["summary"]["test_runs"], 4)
        self.assertEqual(MeasurementBatch.objects.count(), 1)
        self.assertEqual(DeviceRun.objects.count(), 1)
        self.assertEqual(DeviceRun.objects.get().test_runs.count(), 4)

    def test_import_stores_all_devices_in_one_file(self) -> None:
        response = self.post_import({"files": [
            self.make_upload(extra_serial="SN-002"),
        ]}, format="multipart")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["summary"]["test_runs"], 4)
        self.assertEqual(MeasurementBatch.objects.count(), 1)
        self.assertEqual(list(DeviceRun.objects.values_list("serial_number", flat=True)), ["SN-001", "SN-002"])
        self.assertEqual(set(TestRun.objects.values_list("device_run__serial_number", "test__name")), {
            ("SN-001", "test1"), ("SN-001", "test2"),
            ("SN-002", "test1"), ("SN-002", "test2"),
        })
        self.assertEqual(SignalTrace.objects.count(), 8)

    def test_invalid_second_test_rolls_back_whole_file(self) -> None:
        response = self.post_import({"files": [self.make_upload(second_date="bad-date")]}, format="multipart")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["files"][0]["status"], "error")
        self.assertFalse(TestRun.objects.exists())
        self.assertFalse(MeasurementBatch.objects.exists())
        self.assertFalse(SignalTrace.objects.exists())

    def test_invalid_serial_has_a_file_error_and_does_not_stop_later_files(self) -> None:
        response = self.post_import({"files": [
            self.make_upload(serial="S" * 128),
            self.make_upload(serial="should-not-be-saved", extra_serial="S" * 129),
            self.make_upload(serial="SN-LAST"),
        ]}, format="multipart")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([item["status"] for item in response.data["files"]], ["imported", "error", "imported"])
        self.assertIn("128 characters", response.data["files"][1]["errors"][0])
        self.assertEqual(response.data["summary"], {"files": 3, "imported": 2, "skipped": 0, "errors": 1, "test_runs": 4})
        self.assertEqual(MeasurementBatch.objects.count(), 1)
        self.assertEqual(set(DeviceRun.objects.values_list("serial_number", flat=True)), {"S" * 128, "SN-LAST"})
        self.assertEqual(TestRun.objects.count(), 4)
        self.assertEqual(SignalTrace.objects.count(), 8)

    def test_database_constraint_failure_rolls_back_only_the_affected_file(self) -> None:
        bulk_create = SignalTrace.objects.bulk_create
        calls = 0

        def duplicate_trace_for_second_file(traces):
            nonlocal calls
            calls += 1
            if calls == 4:
                trace = traces[0]
                traces.append(SignalTrace(test_run=trace.test_run, signal_definition=trace.signal_definition, samples=[1]))
            return bulk_create(traces)

        with patch.object(SignalTrace.objects, "bulk_create", side_effect=duplicate_trace_for_second_file):
            response = self.post_import({"files": [
                self.make_upload(serial="SN-FIRST"), self.make_upload(serial="SN-REJECTED"), self.make_upload(serial="SN-LAST"),
            ]}, format="multipart")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([item["status"] for item in response.data["files"]], ["imported", "error", "imported"])
        self.assertEqual(response.data["files"][1]["errors"], ["Could not save this file because its data violates a database constraint."])
        self.assertEqual(set(DeviceRun.objects.values_list("serial_number", flat=True)), {"SN-FIRST", "SN-LAST"})
        self.assertEqual(SignalTrace.objects.count(), 8)

    def test_database_outage_returns_unavailable_without_committing_the_batch(self) -> None:
        bulk_create = SignalTrace.objects.bulk_create
        calls = 0

        def lose_connection_after_first_file(traces):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OperationalError("Simulated database connection loss")
            return bulk_create(traces)

        self.client.raise_request_exception = False
        with patch.object(SignalTrace.objects, "bulk_create", side_effect=lose_connection_after_first_file):
            response = self.post_import({"files": [
                self.make_upload(serial="SN-FIRST"), self.make_upload(serial="SN-NEXT"),
            ]}, format="multipart")
        self.assertFalse(MeasurementBatch.objects.exists())
        self.assertFalse(TestRun.objects.exists())
        self.assertEqual(response.status_code, 503)

    def test_missing_definition_is_skipped_and_anonymous_is_forbidden(self) -> None:
        SignalDefinition.objects.filter(test__name="test2", name="voltage_v").delete()
        response = self.post_import({"files": [self.make_upload()]}, format="multipart")
        self.assertEqual(response.data["files"][0]["status"], "skipped")
        self.assertFalse(TestRun.objects.exists())
        self.client.force_authenticate(None)
        self.assertEqual(self.post_import({"files": [self.make_upload()]}, format="multipart").status_code, 403)

    def test_import_requires_write_permissions_beyond_preview_access(self) -> None:
        operator = get_user_model().objects.create_user(username="dat-preview-only")
        preview_codes = ("add_testrun", "view_devicetype", "view_testdefinition", "view_signaldefinition")
        operator.user_permissions.add(
            *Permission.objects.filter(content_type__app_label="devices", codename__in=preview_codes)
        )
        self.client.force_authenticate(get_user_model().objects.get(pk=operator.pk))
        self.assertEqual(
            self.client.post(reverse("dat-preview"), {"device_type": str(self.device.pk), "files": [self.make_upload()]}, format="multipart").status_code,
            200,
        )
        self.assertEqual(self.post_import({"files": [self.make_upload()]}, format="multipart").status_code, 403)
        self.assertFalse(TestRun.objects.exists())

        for code in ("add_measurementbatch", "add_devicerun"):
            operator.user_permissions.add(Permission.objects.get(content_type__app_label="devices", codename=code))
            self.client.force_authenticate(get_user_model().objects.get(pk=operator.pk))
            self.assertEqual(self.post_import({"files": [self.make_upload()]}, format="multipart").status_code, 403)

        operator.user_permissions.add(Permission.objects.get(content_type__app_label="devices", codename="add_signaltrace"))
        self.client.force_authenticate(get_user_model().objects.get(pk=operator.pk))
        allowed = self.post_import({"files": [self.make_upload()]}, format="multipart")
        self.assertEqual(allowed.status_code, 200, allowed.data)
        self.assertEqual(allowed.data["summary"]["imported"], 1)


class DatImportDeferredConstraintTests(DatImportFixtures, APITransactionTestCase):
    def setUp(self) -> None:
        self.create_fixtures()
        super().setUp()

    def test_stale_signal_definition_rolls_back_only_the_affected_file(self) -> None:
        definition = TestDefinition.objects.create(name="test3", device_type=self.device, sample_rate_hz=1000)
        SignalDefinition.objects.create(name="temperature_c", test=definition)
        removed_signal = SignalDefinition.objects.create(name="voltage_v", test=definition)
        check_definitions = DatPreviewService.check_definitions

        def delete_signal_after_validation(service, data, selected_device_type):
            warnings = check_definitions(service, data, selected_device_type)
            if data["devices"][0]["serial_number"] == "SN-REJECTED":
                self.assertEqual(warnings, [])
                # Commit a deletion on a separate connection after the cached definition passes validation.
                concurrent = connection.copy()
                try:
                    with concurrent.cursor() as cursor:
                        cursor.execute("DELETE FROM signal_definitions WHERE id = %s", [removed_signal.pk])
                        self.assertEqual(cursor.rowcount, 1)
                finally:
                    concurrent.close()
            return warnings

        self.client.raise_request_exception = False
        with patch.object(DatPreviewService, "check_definitions", new=delete_signal_after_validation):
            response = self.post_import({"files": [
                self.make_upload(serial="SN-FIRST"),
                self.make_upload(serial="SN-REJECTED", second_test="test3"),
                self.make_upload(serial="SN-LAST"),
            ]}, format="multipart")

        self.assertEqual(response.status_code, 200, response.exc_info)
        self.assertEqual([item["status"] for item in response.data["files"]], ["imported", "error", "imported"])
        self.assertEqual(response.data["files"][1]["errors"], ["Could not save this file because its data violates a database constraint."])
        self.assertEqual(response.data["summary"], {"files": 3, "imported": 2, "skipped": 0, "errors": 1, "test_runs": 4})
        batch = MeasurementBatch.objects.get()
        self.assertEqual(response.data["batch"]["id"], str(batch.pk))
        self.assertEqual(set(batch.devices.values_list("serial_number", flat=True)), {"SN-FIRST", "SN-LAST"})
        self.assertEqual(set(TestRun.objects.values_list("device_run__serial_number", "test__name")), {
            ("SN-FIRST", "test1"), ("SN-FIRST", "test2"), ("SN-LAST", "test1"), ("SN-LAST", "test2"),
        })
        self.assertEqual(SignalTrace.objects.count(), 8)
