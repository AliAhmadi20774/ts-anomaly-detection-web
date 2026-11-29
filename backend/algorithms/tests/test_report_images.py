from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase

from PIL import Image

from algorithms.batch.images import ReconstructionPlot, _Envelope, save_analysis_image
from algorithms.services.inference import WindowScore


class ReconstructionPlotTests(TestCase):
    def plot(self, stride=2, rate=10):
        return ReconstructionPlot(features=["current_a"], start_time=1, end_time=2,
                                  sample_rate_hz=rate, stride=stride)

    def test_overlap_keeps_first_stride_and_full_final_tail(self):
        plot = self.plot()
        plot.append([[1], [2], [3], [4]], [[11], [12], [13], [14]])
        plot.append([[3], [4], [5], [6]], [[23], [24], [25], [26]])
        plot.finish()
        original, predicted = plot.series[0]
        self.assertEqual(original.points(plot.period), [(1, 1), (1.1, 2), (1.2, 3), (1.3, 4), (1.4, 5), (1.5, 6)])
        self.assertEqual([value for _, value in predicted.points(plot.period)], [11, 12, 23, 24, 25, 26])

    def test_nonoverlap_does_not_repeat_final_window_and_gaps_are_not_connected(self):
        for stride in (2, 4):
            with self.subTest(stride=stride):
                plot = self.plot(stride=stride)
                plot.append([[1], [2]], [[3], [4]])
                plot.append([[5], [6]], [[7], [8]])
                plot.finish()
                points = plot.series[0][0].points(plot.period)
                self.assertEqual(len(points), 4 if stride == 2 else 5)
                self.assertEqual(points[-1], (1 + (stride + 1) / 10, 6))

    def test_envelope_bounds_memory_and_preserves_short_peak_and_trough(self):
        envelope = _Envelope(0, 10, buckets=20)
        for index in range(10000):
            envelope.add(index / 1000, 30 if index == 123 else -20 if index == 124 else 0)
        points = envelope.points(0.001)
        self.assertLessEqual(len(points), 80)
        self.assertIn((0.123, 30), points)
        self.assertIn((0.124, -20), points)

    def test_resampled_time_uses_processed_rate_and_section_offset(self):
        plot = self.plot(stride=1, rate=2)
        plot.append([[1], [2]], [[3], [4]])
        plot.finish()
        self.assertEqual(plot.series[0][0].points(plot.period), [(1, 1), (1.5, 2)])

    def test_png_has_signal_score_panels_and_yellow_red_severity_bands(self):
        plot = self.plot()
        plot.append([[1], [2], [3], [4]], [[1], [1], [2], [3]])
        plot.finish()
        saved = []
        analysis = SimpleNamespace(pk="image-test", settings_snapshot={
            "section": {"name": "Start", "start_sample": 10, "end_sample": 20}, "config_name": "Current",
        }, image=SimpleNamespace(save=lambda name, content, save: saved.append((name, content.read()))))
        windows = tuple(WindowScore(start, end, start / 10, end / 10, score, status) for start, end, score, status in (
            (10, 12, 0.1, "normal"), (12, 15, 0.4, "anomaly"), (15, 20, 0.6, "anomaly"),
        ))
        result = SimpleNamespace(windows=windows, source_sample_rate_hz=10, threshold=0.35, critical_threshold=0.5)
        save_analysis_image(analysis, result, plot, serial_number="SN-001", test_name="Test")
        image = Image.open(BytesIO(saved[0][1])).convert("RGB")
        self.assertEqual(saved[0][0], "image-test.png")
        self.assertEqual(image.size[0], 2100)
        colors = set(image.getdata())
        for expected in ((254, 236, 203), (252, 228, 228)):
            # Agg rounds alpha blending to integer color channels.
            self.assertTrue(any(all(abs(a - b) <= 2 for a, b in zip(color, expected)) for color in colors), expected)
