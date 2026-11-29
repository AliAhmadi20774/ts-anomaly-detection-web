"""Read measured signals once and share an immutable, execution-local snapshot."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from uuid import UUID

from django.db.models import Q

from devices.models import SignalTrace


@dataclass(frozen=True, slots=True)
class SignalData:
    """Raw samples shared by sections and models, never retained between batches."""

    traces: Mapping[tuple[UUID, UUID], tuple[float, ...]]

    @classmethod
    def load(cls, requirements: Mapping[UUID, set[UUID]]) -> "SignalData":
        """Fetch only requested test/signal pairs in one query before inference.

        Group identical signal selections to keep the query small for large
        batches. Empty or missing measurements stay missing; each analysis
        records its own failure instead of receiving fabricated samples.
        """
        grouped = defaultdict(list)
        for test_run_id, signal_ids in requirements.items():
            if signal_ids:
                grouped[frozenset(signal_ids)].append(test_run_id)
        if not grouped:
            return cls(MappingProxyType({}))
        selected = Q()
        for signal_ids, run_ids in grouped.items():
            selected |= Q(test_run_id__in=run_ids, signal_definition_id__in=signal_ids)
        rows = SignalTrace.objects.filter(selected).order_by().values_list(
            "test_run_id", "signal_definition_id", "samples",
        ).iterator(chunk_size=100)
        return cls(MappingProxyType({(run_id, signal_id): tuple(samples) for run_id, signal_id, samples in rows}))

    def read(self, test_run_id: UUID, signal_ids: tuple[UUID, ...]) -> tuple[tuple[float, ...], ...]:
        """Return the same samples in the model's explicit feature order."""
        missing = [str(signal_id) for signal_id in signal_ids if (test_run_id, signal_id) not in self.traces]
        if missing:
            raise ValueError(f"Missing measured signal(s): {', '.join(missing)}.")
        columns = tuple(self.traces[test_run_id, signal_id] for signal_id in signal_ids)
        if not columns or not columns[0] or any(len(column) != len(columns[0]) for column in columns):
            raise ValueError("Model input signals must be non-empty and have equal sample counts.")
        return columns
