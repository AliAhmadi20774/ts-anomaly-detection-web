from unittest import TestCase

from algorithms.analysis_jobs.reports import _signal_points


class ReportSamplingTests(TestCase):
    def test_signal_sampling_preserves_short_peaks_troughs_endpoints_and_source_times(self):
        values = [0.0] * 20000
        values[123] = 50
        values[124] = -40
        points = _signal_points(values, 1000)
        self.assertIn([0.123, 50], points)
        self.assertIn([0.124, -40], points)
        self.assertEqual(points[0], [0, 0])
        self.assertEqual(points[-1], [19.999, 0])
        self.assertLessEqual(len(points), 12002)
