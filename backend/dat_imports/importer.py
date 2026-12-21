"""Import validated current-format DAT measurements into test runs."""

import logging
from functools import cached_property

from django.db import DataError, IntegrityError, connection, transaction

from dat_imports.preview import DatPreviewService
from dat_imports.reader import DatReadError
from dat_imports.validation import validate_contents
from devices.models import DeviceRun, MeasurementBatch, SignalTrace, TestRun


logger = logging.getLogger(__name__)


class DatImportService:
    def __init__(self) -> None:
        self.preview_service = DatPreviewService()

    @cached_property
    def _deferred_file_foreign_keys(self) -> str:
        tables = [model._meta.db_table for model in (MeasurementBatch, DeviceRun, TestRun, SignalTrace)]
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT pg_catalog.quote_ident(n.nspname) || '.' || pg_catalog.quote_ident(c.conname)
                FROM pg_catalog.pg_constraint AS c
                JOIN pg_catalog.pg_namespace AS n ON n.oid = c.connamespace
                WHERE c.contype = 'f' AND c.condeferred AND c.conrelid = ANY(%s::regclass[])
            """, [tables])
            return ", ".join(name for (name,) in cursor.fetchall())

    @transaction.atomic
    def import_files(self, files: list, user, selected_device_type) -> dict:
        # File savepoints allow recoverable errors; a request-level failure rolls back the batch.
        results = []
        batch = None
        for index, uploaded_file in enumerate(files, start=1):
            result = {"name": uploaded_file.name}
            try:
                _, data = self.preview_service.reader.read(
                    uploaded_file, include_full_table=True, include_samples=True,
                )
                mismatch = self.preview_service.device_type_error(data, selected_device_type)
                if mismatch:
                    raise DatReadError(mismatch)
                validated_tests = validate_contents(data)
                warnings = self.preview_service.check_definitions(data, selected_device_type)
                if warnings:
                    result.update(status="skipped", test_runs=0, errors=warnings)
                else:
                    try:
                        batch, run_ids = self._save_file(validated_tests, user, batch, selected_device_type)
                    except (DataError, IntegrityError) as error:
                        logger.warning("Database rejected DAT file %d (%s).", index, type(error).__name__)
                        result.update(status="error", test_runs=0, errors=[
                            "Could not save this file because its data violates a database constraint.",
                        ])
                    else:
                        result.update(status="imported", test_runs=len(run_ids), run_ids=run_ids)
            except DatReadError as error:
                result.update(status="error", test_runs=0, errors=[str(error)])
            results.append(result)

        batch_data = None
        if batch is not None:
            batch_data = {
                "id": str(batch.pk),
                "created_at": batch.created_at.isoformat(),
                "devices": [
                    {
                        "id": str(device.pk),
                        "device_type": device.device_type.name,
                        "serial_number": device.serial_number,
                        "tests": [
                            {"id": str(run.pk), "name": run.test.name, "executed_at": run.executed_at.isoformat()}
                            for run in device.test_runs.all()
                        ],
                    }
                    for device in batch.devices.select_related("device_type").prefetch_related("test_runs__test")
                ],
            }
        return {
            "batch": batch_data,
            "summary": {
                "files": len(results),
                "imported": sum(item["status"] == "imported" for item in results),
                "skipped": sum(item["status"] == "skipped" for item in results),
                "errors": sum(item["status"] == "error" for item in results),
                "test_runs": sum(item["test_runs"] for item in results),
            },
            "files": results,
        }

    @transaction.atomic
    def _save_file(self, validated_tests, user, batch: MeasurementBatch | None, selected_device_type) -> tuple[MeasurementBatch, list[str]]:
        if batch is None:
            batch = MeasurementBatch.objects.create(recorded_by=user)

        run_ids = []
        devices = {}
        for device, test, executed_at in validated_tests:
            definitions = self.preview_service.definitions[(device["device_series"], test["name"])]
            definition = next(item for item in definitions if item.device_type_id == selected_device_type.pk)
            signal_definitions = {signal.name: signal for signal in definition.signals.all()}
            device_key = (definition.device_type_id, device["serial_number"])
            if device_key not in devices:
                devices[device_key], _ = DeviceRun.objects.get_or_create(
                    batch=batch,
                    device_type_id=definition.device_type_id,
                    serial_number=device["serial_number"],
                )
            run = TestRun.objects.create(
                test=definition,
                device_run=devices[device_key],
                executed_at=executed_at,
                flat_result_data=test.get("flat_result_data"),
                source_operator_name=test["operator_name"] or "",
            )
            SignalTrace.objects.bulk_create([
                SignalTrace(
                    test_run=run,
                    signal_definition=signal_definitions[signal["name"]],
                    samples=signal["samples"],
                )
                for signal in test["signals"]
            ])
            run_ids.append(str(run.pk))

        # A stale cached definition must fail in this savepoint, not at the batch commit.
        # PostgreSQL only needs to validate the deferred foreign keys on tables written here.
        if constraints := self._deferred_file_foreign_keys:
            with connection.cursor() as cursor:
                cursor.execute(f"SET CONSTRAINTS {constraints} IMMEDIATE")
                cursor.execute(f"SET CONSTRAINTS {constraints} DEFERRED")
        return batch, run_ids
