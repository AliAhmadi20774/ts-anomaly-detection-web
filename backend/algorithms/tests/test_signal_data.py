from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase

from algorithms.services.signal_data import SignalData
from devices.models import DeviceRun, DeviceType, MeasurementBatch, SignalDefinition, SignalTrace, TestDefinition, TestRun


class SignalDataTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user = get_user_model().objects.create_user(username="signal-snapshot")
        device = DeviceType.objects.create(name="Snapshot device")
        test = TestDefinition.objects.create(name="Test", device_type=device, sample_rate_hz=1000)
        batch = MeasurementBatch.objects.create(recorded_by=user)
        cls.signals = [SignalDefinition.objects.create(test=test, name=name) for name in ("current", "pressure", "unused")]
        cls.runs = []
        for index in range(2):
            serial = DeviceRun.objects.create(batch=batch, device_type=device, serial_number=f"SN-{index}")
            run = TestRun.objects.create(test=test, device_run=serial, recorded_by=user)
            cls.runs.append(run)
            for signal, samples in zip(cls.signals, ([1, 2, 3], [10, 20, 30], [99]), strict=True):
                SignalTrace.objects.create(test_run=run, signal_definition=signal, samples=samples)

    def test_one_query_loads_only_requested_pairs_and_reads_reuse_samples_in_feature_order(self):
        first, second = self.runs
        current, pressure, unused = [signal.pk for signal in self.signals]
        with self.assertNumQueries(1):
            data = SignalData.load({first.pk: {current, pressure}, second.pk: {current}})
        self.assertEqual(set(data.traces), {(first.pk, current), (first.pk, pressure), (second.pk, current)})
        with self.assertNumQueries(0):
            ordered = data.read(first.pk, (pressure, current))
            repeated = data.read(first.pk, (current,))
            self.assertEqual(ordered, ((10, 20, 30), (1, 2, 3)))
            self.assertIs(ordered[1], repeated[0])
            with self.assertRaisesMessage(ValueError, "Missing measured signal"):
                data.read(second.pk, (pressure,))
        with self.assertRaises(TypeError):
            data.traces[first.pk, current] = (0,)
        with self.assertRaises(TypeError):
            ordered[0][0] = 0

    def test_empty_selection_does_not_read_any_measurements(self):
        with self.assertNumQueries(0):
            self.assertEqual(dict(SignalData.load({}).traces), {})
            self.assertEqual(dict(SignalData.load({self.runs[0].pk: set()}).traces), {})

    def test_missing_empty_and_unequal_inputs_are_not_padded_or_replaced(self):
        run = self.runs[0]
        current, pressure = self.signals[:2]
        missing = uuid4()
        SignalTrace.objects.filter(test_run=run, signal_definition=pressure).update(samples=[])
        data = SignalData.load({run.pk: {current.pk, pressure.pk, missing}})
        with self.assertRaisesMessage(ValueError, "Missing measured signal"):
            data.read(run.pk, (missing,))
        for ids in ((pressure.pk,), (current.pk, pressure.pk)):
            with self.subTest(ids=ids), self.assertRaisesMessage(ValueError, "non-empty and have equal sample counts"):
                data.read(run.pk, ids)
        SignalTrace.objects.filter(test_run=run, signal_definition=pressure).update(samples=[10])
        data = SignalData.load({run.pk: {current.pk, pressure.pk}})
        with self.assertRaisesMessage(ValueError, "equal sample counts"):
            data.read(run.pk, (current.pk, pressure.pk))

    def test_snapshot_is_stable_during_execution_but_a_new_batch_reads_current_data(self):
        run, signal = self.runs[0], self.signals[0]
        requirements = {run.pk: {signal.pk}}
        first = SignalData.load(requirements)
        SignalTrace.objects.filter(test_run=run, signal_definition=signal).update(samples=[4, 5, 6])
        second = SignalData.load(requirements)
        self.assertEqual(first.read(run.pk, (signal.pk,)), ((1, 2, 3),))
        self.assertEqual(second.read(run.pk, (signal.pk,)), ((4, 5, 6),))
