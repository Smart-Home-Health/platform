# Smart Home Health
# Copyright (C) 2026 John Carty
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""Printable morning handoff. Operates solely on the supplied report snapshot."""
from collections import Counter
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

import reportlab
from reportlab.graphics.shapes import Circle, Drawing, Line, String
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Table


_FONTS = Path(reportlab.__file__).parent / "fonts"
REGULAR, BOLD = "HandoffVera", "HandoffVeraBold"
pdfmetrics.registerFont(TTFont(REGULAR, str(_FONTS / "Vera.ttf")))
pdfmetrics.registerFont(TTFont(BOLD, str(_FONTS / "VeraBd.ttf")))

INK = HexColor("#17334A")
MUTED = HexColor("#476172")
TEAL = HexColor("#006C68")
RULE = HexColor("#CFDDE1")
ALERT = HexColor("#9C3317")
TINT = HexColor("#E8F3F2")
LEFT, RIGHT = 36, letter[0] - 36


def _p(value, size=9, color=INK, *, bold=False, **options):
    # Treat every field as plain text, never as ReportLab markup.
    style = ParagraphStyle("text", fontName=BOLD if bold else REGULAR, fontSize=size,
                           leading=size * 1.3, textColor=color, **options)
    return Paragraph("<br/>".join(escape(str(value)).splitlines()), style)


class _LogTable(LongTable):
    def split(self, availWidth, availHeight):
        # Only split oversized notes when there's room for a substantial fragment.
        # Otherwise ReportLab can print just the repeated header at the page foot.
        self.splitInRow = int(availHeight >= letter[1] / 2)
        return super().split(availWidth, availHeight)


def _table(headers, widths, rows, *, compact=False):
    cells = [[_p(v, 8.5, TEAL, bold=True) for v in headers]]
    for row in rows:
        cells.append([v if isinstance(v, Paragraph) else _p(v, 8.5 if compact else 9) for v in row])
    style = [("BACKGROUND", (0, 0), (-1, 0), TINT),
             ("ROWBACKGROUNDS", (0, 1), (-1, -1), [None, HexColor("#F5F8F9")]),
             ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
             ("LINEBELOW", (0, -1), (-1, -1), 0.5, RULE)]
    if compact:
        style.extend([("LEFTPADDING", (0, 0), (-1, -1), 4),
                      ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                      ("TOPPADDING", (0, 1), (-1, -1), 1.5),
                      ("BOTTOMPADDING", (0, 1), (-1, -1), 1.5),
                      ("LINEBEFORE", (5, 0), (5, -1), 0.8, RULE)])
    else:
        style.extend([("TOPPADDING", (0, 0), (-1, -1), 2),
                      ("BOTTOMPADDING", (0, 0), (-1, -1), 2)])
    return _LogTable(cells, colWidths=widths, repeatRows=1, spaceBefore=7, style=style)


def _time(stamp, tz):
    if stamp is None:
        return "—"
    if isinstance(stamp, (int, float)):
        when = datetime.fromtimestamp(stamp, timezone.utc)
    else:
        when = datetime.fromisoformat(stamp)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(tz).strftime("%b %-d, %-I:%M %p %Z")


def _duration(item):
    if item["unclosed"]:
        return _p("Unknown (unclosed)", color=ALERT, bold=True)
    suffix = " (inferred)" if item["end_inferred"] else ""
    return f"{item['duration_minutes']:g} min{suffix}"


def _oxygen_peak(item):
    # Older episodes may lack a unit. Do not assume flow vs concentration.
    peak = item["oxygen_highest"]
    unit = item.get("oxygen_unit") or "(unit unavailable)"
    return f"{peak:g} {unit}" if peak is not None else "—"


def _alert_readings(item, sections):
    values = []
    for key, field, flag, title, unit in (("spo2", "spo2", "spo2_alarm", "SpO2", "%"),
                                          ("heart_rate", "bpm", "hr_alarm", "Heart rate", " bpm")):
        if key not in sections:
            continue
        low, high = item.get(field + "_min"), item.get(field + "_max")
        alarm = item.get(flag)
        label = f"{title} alarm" if alarm else title
        if low is not None and high is not None:
            values.append(f"{label}: {low}–{high}{unit}")
        elif low is not None:
            values.append(f"{label}: low {low}{unit}")
        elif high is not None:
            values.append(f"{label}: high {high}{unit}")
        elif alarm:
            values.append(label)
    if "oxygen" in sections and item["oxygen_used"]:
        peak = _oxygen_peak(item)
        values.append("Oxygen used" if peak == "—" else f"Oxygen peak: {peak}")
    return "\n".join(values) or "—"


def _alerts(summary, details, alerts, tz, sections):
    items = alerts.get("items", [])
    if not items:
        summary.append(_p("No alerts recorded", 12, bold=True))
        return
    unacked = sum(not i["acknowledged"] for i in items)
    title = f"{len(items)} alert{'s' if len(items) != 1 else ''}   ·   {unacked} unacknowledged"
    summary.append(_p(title, 15, ALERT if unacked else INK, bold=True, spaceAfter=3))
    notes = []
    if alerts["unclosed"] < len(items):
        notes.append(f"{alerts['total_duration_minutes']:g} min total")
        notes.append(f"longest {alerts['longest_duration_minutes']:g} min")
    if alerts["inferred"]:
        notes.append(f"{alerts['inferred']} inferred (estimated)")
    if alerts["unclosed"]:
        notes.append(f"{alerts['unclosed']} unclosed (duration unknown, excluded)")
    summary.append(_p("   ·   ".join(notes)))
    rows = []
    readings = {"spo2", "heart_rate", "oxygen"}.intersection(sections)
    for i in items:
        status = "Acknowledged" if i["acknowledged"] else _p("Unacknowledged", color=ALERT, bold=True)
        start, end = _time(i["start_time"], tz), _time(i["end_time"], tz)
        if readings:
            rows.append([f"{start}\n{end}", _duration(i), status, _alert_readings(i, sections)])
        else:
            rows.append([start, end, _duration(i), status])
    if readings:
        details.append(_table(["Alerts / Start – end", "Duration", "Status", "Readings"],
                              [121, 123, 113, 183], rows))
    else:
        details.append(_table(["Alerts / Start", "End", "Duration", "Status"], [134, 134, 133, 139], rows))


def _oxygen(summary, details, data, tz, sections):
    oxygen = data["oxygen"]
    count = oxygen["episodes"]
    if not count:
        summary.append(_p("Oxygen: no episodes recorded", spaceBefore=4))
        return
    items = [i for i in data["alerts"]["items"] if i["oxygen_used"]]
    notes = [f"Oxygen: {count} episode{'s' if count != 1 else ''}"]
    if any(not i["unclosed"] for i in items):
        notes.append(f"{oxygen['total_minutes']:g} min in closed episodes")
    if any(i["end_inferred"] for i in items):
        notes.append("includes estimates")
    summary.append(_p("   ·   ".join(notes), bold=True, spaceBefore=4))
    if "alerts" in sections:
        return  # Already shown alongside each corresponding episode.
    rows = [[_time(i["start_time"], tz), _duration(i), _oxygen_peak(i)] for i in items]
    details.append(_table(["Oxygen / Start", "Episode duration", "Peak reported"],
                          [170, 170, 200], rows))


def _care(summary, details, key, items):
    label = "Medications" if key == "medications" else "Care tasks"
    if not items:
        summary.append(_p(f"{label}: none scheduled", spaceBefore=4))
        return
    counts = Counter(i["status"] for i in items)
    order = ("needs_review", "missed", "late", "skipped", "covered", "on_time", "completed")
    note = "   ·   ".join(f"{counts[s]} {s.replace('_', ' ')}" for s in order if counts[s])
    summary.append(_p(f"{label}: {note}", 10, ALERT if counts["missed"] or counts["needs_review"] else INK,
                      bold=True, spaceBefore=4))
    rows = []
    for i in items:
        status = i["status"].replace("_", " ").capitalize()
        if status in ("Missed", "Needs review"):
            status = _p(status, color=ALERT, bold=True)
        logged = i.get("administered_at") if key == "medications" else i.get("completed_at")
        rows.append([i["name"], i["scheduled_time"], status, logged or "—"])
    details.append(_table([label, "Scheduled", "Status", "Logged at"], [198, 128, 86, 128], rows))


def _symptoms(summary, details, items, tz):
    if not items:
        summary.append(_p("Symptoms: none recorded", spaceBefore=4))
        return
    summary.append(_p(f"Symptoms: {len(items)} recorded", bold=True, spaceBefore=4))
    rows = []
    for i in items:
        severity = f"{i['severity']}/10" if i.get("severity") is not None else "—"
        rows.append([i["symptom_type"], _time(i["timestamp"], tz), severity, i["description"] or "—"])
    details.append(_table(["Symptoms", "Recorded", "Severity", "Description"],
                          [102, 119, 62, 257], rows))


def _coverage(story, sections, vitals):
    covered = vitals.get("coverage_minutes", 0)
    if not covered:
        story.append(_p("No sensor coverage in this window", 10, ALERT, bold=True, spaceBefore=5))
    else:
        total = vitals["window_minutes"]
        label = "Incomplete sensor coverage" if covered < total else "Sensor coverage"
        story.append(_p(f"{label}: {covered:g} of {total:g} min with readings", 10,
                        ALERT if covered < total else INK, bold=True, spaceBefore=5))
    below = vitals.get("spo2", {}).get("time_below_90_minutes")
    if "spo2" in sections and below is not None:
        story.append(_p(f"SpO2 below 90% (estimate): {below:g} min", spaceBefore=2))


def _trend(label, points, minutes, start, end, low, high):
    title = _p(f"Trend / {label}", 10, bold=True)
    key = _p(f"{minutes}-min averages  ·  bars show range  ·  gaps mean no readings",
             8, MUTED, alignment=TA_RIGHT)
    heading = Table([[title, key]], colWidths=[272, 268], style=[
        ("LEFTPADDING", (0, 0), (0, 0), 0), ("RIGHTPADDING", (1, 0), (1, 0), 0),
        ("TOPPADDING", (0, 0), (-1, 0), 8), ("BOTTOMPADDING", (0, 0), (-1, 0), 5),
    ])
    plot = Drawing(540, 76)
    # Elapsed seconds, not local wall-clock differences (DST) or point indices.
    first = start.timestamp()
    span = end.timestamp() - first
    left, right = 38, 504

    def x(ts):
        return left + (right - left) * (ts - first) / span

    def y(value):
        return 17 + 51 * (value - low) / (high - low) if low != high else 42.5

    for value in ([low, (low + high) / 2, high] if low != high else [low]):
        plot.add(String(left - 6, y(value) - 3, f"{value:g}", textAnchor="end",
                        fontName=REGULAR, fontSize=8, fillColor=MUTED))
        plot.add(Line(left, y(value), right, y(value), strokeColor=RULE, strokeWidth=0.6))
    for tick in range(5):
        ts = first + span * tick / 4
        stamp = _time(ts, start.tzinfo)
        plot.add(String(x(ts), 3, stamp, textAnchor="middle", fontName=REGULAR,
                        fontSize=7.5, fillColor=MUTED))
    previous = None
    for p in points:
        ts, avg = p["ts"], p["avg"]
        plot.add(Line(x(ts), y(p["min"]), x(ts), y(p["max"]),
                      strokeWidth=2, strokeColor=HexColor("#86BFBB")))
        if previous and ts - previous["ts"] <= 60 * minutes:
            plot.add(Line(x(previous["ts"]), y(previous["avg"]), x(ts), y(avg),
                          strokeWidth=1.35, strokeColor=TEAL))
        plot.add(Circle(x(ts), y(avg), 1.45, fillColor=TEAL, strokeColor=None))
        previous = p
    return KeepTogether([heading, plot])


def _readings(label, points, minutes, tz):
    headers = [f"{label} / {minutes}-min bin start", "Min", "Avg", "Max", "Samples"]
    rows = [[_time(p["ts"], tz), f"{p['min']:g}", f"{p['avg']:g}", f"{p['max']:g}", p["count"]]
            for p in points]
    if len(rows) <= 12:
        return _table(headers, [208, 83, 83, 83, 83], rows)
    # Two consecutive bins per row keep a typical overnight log to two sheets.
    if len(rows) % 2:
        rows.append([""] * 5)
    paired = [a + b for a, b in zip(rows[::2], rows[1::2])]
    return _table(headers * 2, [112, 35, 37, 35, 51] * 2, paired, compact=True)


def _vitals(story, details, data, sections, presentation, start, end):
    tables = []
    for series in data.get("series", []):
        if series["key"] not in sections:
            continue
        # Bitstream Vera includes degree signs, but not subscript digits.
        label = series["label"].replace("₂", "2")
        if series["unit"]:
            label += f" ({series['unit']})"
        points = series["points"]
        if not points:
            story.append(_p(f"{label}: No readings", color=MUTED, spaceBefore=4))
            continue
        low = min(p["min"] for p in points)
        high = max(p["max"] for p in points)
        count = sum(p["count"] for p in points)
        avg = sum(p["avg"] * p["count"] for p in points) / count
        if count == 1:
            stats = f"{low:g}   ·   1 reading"
        else:
            stats = f"Low {low:g}   ·   Average {avg:.1f}   ·   High {high:g}   ·   {count:,} readings"
        story.append(_p(f"{label}: {stats}", bold=True, spaceBefore=4))
        minutes = data["bucket_minutes"]
        if presentation in ("charts", "both"):
            details.append(_trend(label, points, minutes, start, end, low, high))
        if presentation in ("tables", "both"):
            tables.append(_readings(label, points, minutes, start.tzinfo))
    details.extend(tables)


def render_report(*, name: str, start: datetime, end: datetime, sections: list[str],
                  presentation: str, data: dict) -> bytes:
    out = BytesIO()
    doc = SimpleDocTemplate(out, pagesize=letter, leftMargin=30, rightMargin=30,
                            topMargin=54, bottomMargin=42, title="Morning handoff",
                            author="Smart Home Health")
    period = f"{start:%b %-d, %Y  %-I:%M %p %Z}   –   {end:%b %-d, %Y  %-I:%M %p %Z}"

    def page(canvas, doc):
        canvas.setFillColor(TEAL)
        canvas.setFont(BOLD, 11)
        canvas.drawString(LEFT, 753, "Morning handoff")
        canvas.setFont(BOLD, 8)
        heading = "SMART HOME HEALTH"
        if doc.page > 1:
            short = " ".join(name.split())
            if len(short) > 35:
                short = short[:34] + "…"
            heading = f"{short}   /   {start:%b %-d} – {end:%b %-d, %Y}"
        canvas.drawRightString(RIGHT, 753, heading)
        canvas.setStrokeColor(TEAL)
        canvas.setLineWidth(1.5)
        canvas.line(LEFT, 744, RIGHT, 744)
        canvas.setStrokeColor(RULE)
        canvas.setLineWidth(0.6)
        canvas.line(LEFT, 38, RIGHT, 38)
        canvas.setFillColor(MUTED)
        canvas.setFont(REGULAR, 8)
        canvas.drawString(LEFT, 24, f"Private   /   Local time: {start.tzinfo}")
        canvas.drawRightString(RIGHT, 24, f"Page {doc.page}")

    story = [_p(name, 19, bold=True, spaceAfter=2), _p(period, 10, MUTED, spaceAfter=10)]
    details = []
    if "alerts" in sections:
        _alerts(story, details, data["alerts"], start.tzinfo, sections)
    if {"alerts", "spo2", "heart_rate"}.intersection(sections):
        _coverage(story, sections, data.get("vitals_summary", {}))
    if "oxygen" in sections:
        _oxygen(story, details, data, start.tzinfo, sections)
    for key in ("medications", "care_tasks"):
        if key in sections:
            _care(story, details, key, data["care_checklist"][key])
    if "symptoms" in sections:
        _symptoms(story, details, data["symptoms"], start.tzinfo)
    _vitals(story, details, data, sections, presentation, start, end)
    story.extend(details)
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return out.getvalue()
