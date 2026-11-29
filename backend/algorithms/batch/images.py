"""Optional PNG reports from the original inference, without a second model call."""

from io import BytesIO
import math
from threading import Lock

from django.core.files.base import ContentFile


_render_lock = Lock()  # Matplotlib rendering is not thread-safe; inference stays parallel.


class _Envelope:
    """Keep first, last, minimum and maximum per display bucket, in time order."""

    def __init__(self, start, end, buckets=1600):
        self.start = start
        self.width = (end - start) / buckets
        self.buckets = [None] * buckets

    def add(self, time, value):
        point = (time, float(value))
        index = min(len(self.buckets) - 1, max(0, int((time - self.start) / self.width)))
        bucket = self.buckets[index]
        if bucket is None:
            self.buckets[index] = [point] * 4
        else:
            if value < bucket[1][1]:
                bucket[1] = point
            if value > bucket[2][1]:
                bucket[2] = point
            bucket[3] = point

    def points(self, period):
        points = []
        previous = None
        for bucket in self.buckets:
            if bucket is None:
                continue
            for point in sorted(set(bucket)):
                # Do not draw across unsampled gaps (stride greater than window size).
                if previous is not None and point[0] - previous > max(2 * self.width, 1.5 * period):
                    points.append((math.nan, math.nan))
                points.append(point)
                previous = point[0]
        return points


class ReconstructionPlot:
    """Bounded CPU display data, retaining peaks from input and reconstruction.

    Values are in the model's preprocessing space, so normalization is never
    confused with physical units. For overlapping windows, retain each window's
    first stride samples and the final window's full tail, matching legacy
    reconstruction semantics. Stride >= window size preserves complete windows.
    Time is nominal processed-sample time, anchored to the original section.
    Only one pending window and 4 points per display bucket/series are retained.
    """

    def __init__(self, *, features, start_time, end_time, sample_rate_hz, stride):
        self.features = tuple(features)
        self.start_time = start_time
        self.period = 1 / sample_rate_hz
        self.stride = stride
        self.series = [(_Envelope(start_time, end_time), _Envelope(start_time, end_time)) for _ in features]
        self.pending = None
        self.index = 0

    def append(self, values, reconstruction):
        if len(values) != len(reconstruction) or any(
            len(row) != len(self.features) or any(not math.isfinite(value) for value in row)
            for row in reconstruction
        ):
            raise ValueError("Report reconstruction must match the finite model input shape.")
        if self.pending is not None:
            self._flush(min(self.stride, len(self.pending[0])))
        self.pending = (values, reconstruction)

    def _flush(self, count):
        values, reconstruction = self.pending
        for offset in range(count):
            time = self.start_time + (self.index * self.stride + offset) * self.period
            for feature, (original, predicted) in enumerate(self.series):
                original.add(time, values[offset][feature])
                predicted.add(time, reconstruction[offset][feature])
        self.index += 1

    def finish(self):
        if self.pending is not None:
            self._flush(len(self.pending[0]))
            self.pending = None


def save_analysis_image(analysis, result, plot, *, serial_number, test_name):
    """Save a private PNG. Caller persists the file reference with its results."""
    # Keep the plotting dependency and work out of the normal, image-free path.
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    with _render_lock:
        figure = Figure(figsize=(14, 2.7 * len(plot.features) + 2.5), layout="constrained", facecolor="white")
        FigureCanvasAgg(figure)
        axes = figure.subplots(len(plot.features) + 1, 1, sharex=True, squeeze=False)[:, 0]
        section = analysis.settings_snapshot["section"]
        title = f"{serial_number} · {test_name} · {section['name']} · {analysis.settings_snapshot['config_name']}"
        figure.suptitle(title, fontsize=14, color="#1d2939", parse_math=False)
        for axis in axes:
            axis.grid(color="#e6ebf2", linewidth=0.6)
            axis.set_axisbelow(True)
            axis.tick_params(colors="#667085", labelsize=9)
            for spine in axis.spines.values():
                spine.set_color("#e6ebf2")

        # Draw warning bands first, so critical bands win when windows overlap.
        for critical in (False, True):
            ranges = []
            for window in result.windows:
                if window.status != "anomaly" or (window.score > result.critical_threshold) != critical:
                    continue
                start, end = window.start_time_s, window.end_time_s
                if ranges and start <= ranges[-1][1]:
                    ranges[-1][1] = max(ranges[-1][1], end)
                else:
                    ranges.append([start, end])
            for start, end in ranges:
                for axis in axes:
                    axis.axvspan(start, end, color="#ef4444" if critical else "#faad14", alpha=0.14 if critical else 0.22, linewidth=0)

        for axis, feature, (original, predicted) in zip(axes, plot.features, plot.series):
            for series, label, color in ((original, "Input", "#1677ff"), (predicted, "Reconstructed", "#00b894")):
                points = series.points(plot.period)
                axis.plot(*zip(*points), label=label, color=color, linewidth=1)
            axis.set_title(feature, loc="left", fontsize=11, color="#344054", parse_math=False)
            axis.set_ylabel("Model-space value", fontsize=9, color="#667085")
            axis.legend(loc="upper right", frameon=False, fontsize=9)

        scores = _Envelope(result.windows[0].start_time_s, result.windows[-1].end_time_s)
        for window in result.windows:
            scores.add((window.start_time_s + window.end_time_s) / 2, window.score)
        axes[-1].plot(*zip(*scores.points(math.inf)), color="#1677ff", linewidth=1, label="Window MSE")
        for value, label, color in ((result.threshold, "Threshold 1", "#d48806"),
                                    (result.critical_threshold, "Threshold 2", "#ef4444")):
            axes[-1].axhline(value, label=f"{label}: {value:g}", color=color, linestyle="--", linewidth=1)
        axes[-1].set_ylabel("MSE", fontsize=9, color="#667085")
        axes[-1].set_xlabel("Time (s)", fontsize=10, color="#667085")
        axes[-1].legend(loc="upper right", frameon=False, fontsize=9)
        axes[-1].set_xlim(section["start_sample"] / result.source_sample_rate_hz,
                          section["end_sample"] / result.source_sample_rate_hz)
        output = BytesIO()
        try:
            figure.savefig(output, format="png", dpi=150)
        finally:
            figure.clear()
        analysis.image.save(f"{analysis.pk}.png", ContentFile(output.getvalue()), save=False)
