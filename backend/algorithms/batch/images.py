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
    """Save a legacy-style signal comparison. Caller persists its file reference."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    with _render_lock:
        figure = Figure(figsize=(12, 6), layout="constrained", facecolor="white")
        FigureCanvasAgg(figure)
        axis = figure.subplots()
        section = analysis.settings_snapshot["section"]
        axis.set_title(f"Original vs Reconstructed - {serial_number} - {test_name} - {section['name']}",
                       fontsize=12, parse_math=False)
        for feature, (original, predicted) in zip(plot.features, plot.series):
            for series, name in ((original, "Original"), (predicted, "Reconstructed")):
                points = series.points(plot.period)
                label = name if len(plot.features) == 1 else f"{name} ({feature})"
                axis.plot(*zip(*points), label=label, linewidth=1.2)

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
                axis.axvspan(start, end, color="red" if critical else "yellow", alpha=0.15, linewidth=0)

        # Bound guides and labels for long recordings; bands retain every scored window.
        step = max(1, math.ceil(len(result.windows) / 60))
        guides = list(result.windows[::step])
        if guides[-1] is not result.windows[-1]:
            guides.append(result.windows[-1])
        for boundary in sorted({time for window in guides for time in (window.start_time_s, window.end_time_s)}):
            axis.axvline(boundary, linestyle="--", color="black", linewidth=0.8, alpha=0.3)
        for index, window in enumerate(guides):
            axis.text((window.start_time_s + window.end_time_s) / 2, 0.98 if index % 2 == 0 else 0.02,
                      f"{window.score:.5f}", transform=axis.get_xaxis_transform(), ha="center",
                      va="top" if index % 2 == 0 else "bottom", fontsize=6,
                      color="black" if index % 2 == 0 else "red",
                      bbox={"facecolor": "white", "alpha": 0.5, "edgecolor": "none", "boxstyle": "round,pad=0.2"})
        axis.set_ylabel("Model-space value")
        axis.set_xlabel("Time (s)")
        axis.grid(True, linestyle="--", alpha=0.3)
        figure.legend(loc="outside upper right", fontsize=7,
                      ncols=min(4, 2 * len(plot.features)), frameon=False,
                      title=plot.features[0] if len(plot.features) == 1 else None, title_fontsize=7,
                      handlelength=1.5, handletextpad=0.4, labelspacing=0.2, borderpad=0.4,
                      borderaxespad=0.2)
        axis.set_xlim(section["start_sample"] / result.source_sample_rate_hz,
                      section["end_sample"] / result.source_sample_rate_hz)
        output = BytesIO()
        try:
            figure.savefig(output, format="png", dpi=300)
        finally:
            figure.clear()
        analysis.image.save(f"{analysis.pk}.png", ContentFile(output.getvalue()), save=False)
