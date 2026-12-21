"""Create a serial's PDF in memory from saved decisions and optional saved PNGs.

This path never loads weights, reads raw signal samples, runs inference or saves
report files. The caller streams the returned buffer and owns its lifetime.
"""

from collections import defaultdict
from io import BytesIO
from pathlib import Path
from threading import Lock
from xml.sax.saxutils import escape

from matplotlib import get_data_path
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from algorithms.analysis_jobs.reports import section_report, serial_report_tasks


_font_lock = Lock()
_INK = colors.HexColor("#1d2939")
_MUTED = colors.HexColor("#667085")
_STATUS = {"anomaly": ("Anomaly", "#cf1322"), "normal": ("Normal", "#237804"),
           "unassessed": ("Not evaluated", "#8c6d1f")}


def _styles():
    # Matplotlib already ships these fonts; embed them for portable Unicode text.
    with _font_lock:
        if "ReportSans" not in pdfmetrics.getRegisteredFontNames():
            root = Path(get_data_path()) / "fonts" / "ttf"
            pdfmetrics.registerFont(TTFont("ReportSans", str(root / "DejaVuSans.ttf")))
            pdfmetrics.registerFont(TTFont("ReportSans-Bold", str(root / "DejaVuSans-Bold.ttf")))
            pdfmetrics.registerFontFamily("ReportSans", normal="ReportSans", bold="ReportSans-Bold")
    body = ParagraphStyle("Body", fontName="ReportSans", fontSize=9, leading=13, textColor=_INK,
                          splitLongWords=True)
    return {
        "body": body,
        "title": ParagraphStyle("Title", parent=body, fontName="ReportSans-Bold", fontSize=19, leading=24, spaceAfter=8),
        "heading": ParagraphStyle("Heading", parent=body, fontName="ReportSans-Bold", fontSize=12, leading=17,
                                  spaceBefore=14, spaceAfter=8, keepWithNext=True),
        "chart_heading": ParagraphStyle("ChartHeading", parent=body, fontName="ReportSans-Bold", fontSize=12, leading=17,
                                        spaceBefore=0, spaceAfter=8, keepWithNext=False),
        "muted": ParagraphStyle("Muted", parent=body, textColor=_MUTED, spaceAfter=8),
        "cell": ParagraphStyle("Cell", parent=body, fontSize=8, leading=11),
    }


def _paragraph(value, style):
    return Paragraph(escape(str(value)), style)


def _number(value):
    return "-" if value is None else f"{value:.6g}"


def _table(rows, widths, styles):
    table = LongTable([[_paragraph(value, styles["cell"]) for value in row] for row in rows],
                      colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#edf3fc")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#d9e2ef")),
    ]))
    return table


def _status(section):
    if section["decision"] != "unassessed":
        return _STATUS[section["decision"]][0]
    return {"unconfigured": "No model", "missing_test": "Missing test", "failed": "Failed",
            "interrupted": "Interrupted", "running": "Running", "pending": "Pending"}.get(section["status"], "Not evaluated")


def build_serial_pdf(job, device_run_id):
    """Return (serial number, rewound BytesIO), or None for a foreign serial.

    Decisions, bindings, bounds and thresholds come from the execution snapshot.
    Missing/failed tasks remain unassessed. Images are read only for anomalous
    sections; a missing image cannot prevent exporting the numerical results.
    """
    tasks = list(serial_report_tasks(job, device_run_id))
    if not tasks:
        return None
    styles = _styles()
    serial = tasks[0].serial_number
    groups = defaultdict(list)
    for task in tasks:
        analysis = getattr(task, "analysis", None)
        signals = ", ".join(binding["signal_name"] for binding in analysis.settings_snapshot["inputs"]) if analysis else "-"
        groups[(task.test_id, task.test_run_id, task.test_name)].append((task, section_report(task), signals))
    sections = [section for rows in groups.values() for _, section, _ in rows]
    decision = "anomaly" if any(row["decision"] == "anomaly" for row in sections) else (
        "unassessed" if any(row["decision"] == "unassessed" for row in sections) else "normal")
    label, color = _STATUS[decision]
    output = BytesIO()
    document = SimpleDocTemplate(output, pagesize=landscape(A4), leftMargin=32, rightMargin=32,
                                 topMargin=30, bottomMargin=32, title=f"Anomaly report - {serial}",
                                 author="Anomaly Detection")
    width = document.width
    elements = [_paragraph("Anomaly detection report", styles["title"]),
                _paragraph(f"Serial: {serial} | Device: {tasks[0].device_run.device_type.name}", styles["body"]),
                Paragraph(f'<font color="{color}"><b>{label}</b></font>', styles["body"]),
                _paragraph(f"{len(groups)} tests | {sum(s['decision'] != 'unassessed' for s in sections)}/{len(sections)} evaluated analyses",
                           styles["muted"])]
    if job.status in ("queued", "running"):
        elements.append(_paragraph("Partial report - analysis is still in progress.", styles["muted"]))
    for (_, _, test_name), rows in groups.items():
        elements.append(_paragraph(test_name, styles["heading"]))
        values = [["Section / configuration", "Signals", "Time range (s)", "Anomalous windows", "Max score",
                   "Threshold 1", "Threshold 2", "Result"]]
        for task, section, signals in rows:
            values.append([
                f"{task.section_name} / {task.config_name}" if task.section_name else "-", signals,
                f"{_number(section['start_time_s'])} - {_number(section['end_time_s'])}",
                f"{section['anomaly_count']} / {section['window_count']}", _number(section["max_score"]),
                _number(section["threshold"]), _number(section["critical_threshold"]), _status(section),
            ])
        elements.append(_table(values, [width * n for n in (.19, .18, .14, .12, .09, .09, .09, .10)], styles))
        intervals = [["Section / configuration", "Severity", "Start (s)", "End (s)"]]
        for task, section, _ in rows:
            ranges = [("Warning", section["warning_ranges"]), ("Critical", section["critical_ranges"])] if (
                section["critical_ranges"] is not None) else [("Anomaly", section["anomaly_ranges"])]
            for severity, bounds in ranges:
                for start, end in bounds:
                    intervals.append([f"{task.section_name} / {task.config_name}", severity, _number(start), _number(end)])
        if len(intervals) > 1:
            elements.extend([Spacer(1, 10), _table(intervals, [width * n for n in (.46, .18, .18, .18)], styles)])
    missing_charts = 0
    # SimpleDocTemplate's Frame subtracts 6 pt padding on every edge.
    frame_width = width - 12
    frame_height = document.height - 12
    for rows in groups.values():
        for task, section, _ in rows:
            if section["decision"] != "anomaly":
                continue
            analysis = task.analysis
            if not analysis.image:
                missing_charts += 1
                continue
            heading = _paragraph(f"{task.test_name} / {task.section_name} / {task.config_name}", styles["chart_heading"])
            subtitle = _paragraph("Model input and reconstruction after the configured preprocessing.", styles["muted"])
            _, heading_height = heading.wrap(frame_width, frame_height)
            _, subtitle_height = subtitle.wrap(frame_width, frame_height)
            used_height = (
                heading_height
                + max(heading.getSpaceAfter(), subtitle.getSpaceBefore())
                + subtitle_height
                + subtitle.getSpaceAfter()
                + 4
            )
            available_height = frame_height - used_height
            try:
                with analysis.image.open("rb") as source:
                    image = Image(BytesIO(source.read()))
                    if available_height >= 120:
                        image._restrictSize(frame_width, available_height)
                        chart_elements = [PageBreak(), heading, subtitle, image]
                    else:
                        image._restrictSize(frame_width, frame_height - 4)
                        chart_elements = [PageBreak(), heading, subtitle, PageBreak(), image]
            except (OSError, ValueError):
                missing_charts += 1
                continue
            elements.extend(chart_elements)
    if missing_charts:
        elements.extend([Spacer(1, 10), _paragraph(
            f"Saved charts unavailable for {missing_charts} anomalous analyses. Numerical results are included above.", styles["muted"])])

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("ReportSans", 8)
        canvas.setFillColor(_MUTED)
        canvas.drawString(32, 16, "Anomaly detection report")
        canvas.drawRightString(landscape(A4)[0] - 32, 16, str(doc.page))
        canvas.restoreState()

    document.build(elements, onFirstPage=footer, onLaterPages=footer)
    output.seek(0)
    return serial, output
