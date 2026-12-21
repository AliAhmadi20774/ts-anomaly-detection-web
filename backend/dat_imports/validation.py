"""Validate file contents identically for preview and persistence."""

from datetime import datetime

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from dat_imports.reader import DatReadError
from devices.models import DeviceRun, TestRun


def validate_contents(data: dict) -> list[tuple[dict, dict, datetime | None]]:
    serial_limit = DeviceRun._meta.get_field("serial_number").max_length
    operator_limit = TestRun._meta.get_field("source_operator_name").max_length
    prepared = []
    for device in data["devices"]:
        serial = device["serial_number"]
        if len(serial) > serial_limit:
            raise DatReadError(f"Device serial number must be at most {serial_limit} characters.")
        for test in device["tests"]:
            label = f"{serial} / {test['name']}"
            names = [signal["name"] for signal in test["signals"]]
            if len(names) != len(set(names)):
                raise DatReadError(f"{label}: duplicate signal names.")
            if len(test["operator_name"] or "") > operator_limit:
                raise DatReadError(f"{label}: operator name is too long (maximum {operator_limit} characters).")
            executed_at = None
            # Missing metadata is handled as a warning by check_definitions.
            if test["date_raw"]:
                try:
                    executed_at = parse_datetime(test["date_raw"])
                except ValueError:
                    pass
                if executed_at is None or not timezone.is_aware(executed_at):
                    raise DatReadError(f"{label}: use an ISO 8601 date with timezone.")
            prepared.append((device, test, executed_at))
    return prepared