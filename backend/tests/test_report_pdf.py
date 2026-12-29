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
"""Exercise the actual PDF with synthetic overnight responses only."""
from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo

from pypdf import PdfReader

from report_pdf import render_report


TZ = ZoneInfo("America/New_York")
START = datetime(2026, 10, 31, 20, tzinfo=TZ)
END = datetime(2026, 11, 1, 8, tzinfo=TZ)


def _pages(sections, data, presentation="charts", name="Sam Example"):
    result = render_report(name=name, start=START, end=END, sections=sections,
                           presentation=presentation, data=data)
    assert isinstance(result, bytes) and result.startswith(b"%PDF-")
    return PdfReader(BytesIO(result)).pages


def _text(*args, **kwargs):
    return " ".join(" ".join(p.extract_text().split()) for p in _pages(*args, **kwargs))


def test_printable_local_window_and_literal_name():
    name = 'Zoë & Renée <a href="https://invalid.test">A</a>'
    pages = _pages(["alerts"], {"alerts": {"total": 0, "items": []}}, name=name)
    assert len(pages) == 1
    page = pages[0]
    text = " ".join(page.extract_text().split())
    assert name in text and "Morning handoff" in text
    assert "Oct 31, 2026" in text and "8:00 PM EDT" in text
    assert "Nov 1, 2026" in text and "8:00 AM EST" in text
    assert "America/New_York" in text and "Page 1" in text
    assert not page.get("/Annots") and not page.images
    assert any("Vera" in f["/BaseFont"] for f in page["/Resources"]["/Font"].values())


def _episodes():
    event = dict(start_time="2026-11-01T05:02:00+00:00", end_time="2026-11-01T05:05:30+00:00",
                 acknowledged=True, duration_minutes=3.5, unclosed=False, end_inferred=True,
                 spo2_alarm=True, spo2_min=83, spo2_max=97, hr_alarm=False, bpm_min=69,
                 bpm_max=126, oxygen_used=True, oxygen_highest=2.5)
    open_event = dict(event, start_time="2026-11-01T06:02:00+00:00", end_time=None,
                      duration_minutes=None, unclosed=True, end_inferred=False,
                      acknowledged=False, oxygen_highest=None)
    return {
        "alerts": {"total": 2, "unclosed": 1, "inferred": 1, "total_duration_minutes": 3.5,
                   "longest_duration_minutes": 3.5, "items": [event, open_event]},
        "oxygen": {"episodes": 2, "total_minutes": 3.5, "highest_flow": 2.5},
    }


def test_alerts_only_acknowledgment_and_duration_not_omitted_readings():
    text = _text(["alerts"], _episodes())
    assert "2 alerts" in text and "1 unacknowledged" in text
    assert "Acknowledged" in text and "Unacknowledged" in text
    assert "1:02 AM EDT" in text and "1:02 AM EST" in text
    assert "3.5 min" in text and "inferred" in text and "estimate" in text
    assert "Unknown" in text and "unclosed" in text and "excluded" in text
    for suppressed in ("missed", "SpO2", "83", "126", "heart rate", "bpm", "oxygen", "2.5"):
        assert suppressed.lower() not in text.lower()
    assert "No alerts recorded" in _text(["alerts"], {"alerts": {"total": 0, "items": []}})


def test_oxygen_alone_shows_only_oxygen_episodes_with_duration_caveats():
    data = _episodes()
    data["alerts"]["items"].append(dict(data["alerts"]["items"][0], oxygen_used=False,
                                        start_time="2026-11-01T10:33:00+00:00"))
    text = _text(["oxygen"], data, "tables")
    assert "Oxygen" in text and "2 episodes" in text and "2.5" in text and "unit unavailable" in text
    assert "3.5 min" in text and "inferred" in text and "estimate" in text
    assert "Unknown" in text and "unclosed" in text
    for suppressed in ("5:33 AM", "alert", "acknowledged", "SpO2", "126"):
        assert suppressed.lower() not in text.lower()
    data["alerts"]["items"] = data["alerts"]["items"][1:2]
    data["oxygen"] = {"episodes": 1, "total_minutes": 0, "highest_flow": 0}
    text = _text(["oxygen"], data)
    assert "Unknown" in text and "0 min" not in text and "L/min" not in text


def test_care_summary_and_checklist_only_count_selected_items():
    data = {"compliance_pct": 33.3, "care_checklist": {
        "medications": [
            {"name": "Dose A & B", "status": "late", "scheduled_time": "Oct 31 9:00 PM",
             "administered_at": "9:33 PM"},
            {"name": "Dose C", "status": "skipped", "scheduled_time": "Nov 1 3:00 AM",
             "administered_at": None},
        ],
        "care_tasks": [
            {"name": "Reposition", "status": "missed", "scheduled_time": "Nov 1 3:15 AM",
             "completed_at": None},
            {"name": "Check filter", "status": "completed", "scheduled_time": "Nov 1 4:15 AM",
             "completed_at": "4:18 AM"},
            {"name": "Change linen", "status": "covered", "scheduled_time": "Nov 1 5:15 AM",
             "completed_at": None},
        ],
    }}
    meds = _text(["medications"], data)
    assert "Medications" in meds and "1 late" in meds and "1 skipped" in meds
    assert "Dose A & B" in meds and "Oct 31 9:00 PM" in meds and "9:33 PM" in meds
    assert "Reposition" not in meds and "33.3" not in meds and "1 missed" not in meds
    assert "1 covered" not in meds and "Change linen" not in meds
    tasks = _text(["care_tasks"], data, "tables")
    assert "Care tasks" in tasks and "1 missed" in tasks and tasks.index("1 missed") < tasks.index("Reposition")
    assert "Nov 1 3:15 AM" in tasks and "Missed" in tasks and "4:18 AM" in tasks
    assert "1 covered" in tasks and "1 completed" in tasks and "Change linen Nov 1 5:15 AM Covered —" in tasks
    assert "Dose" not in tasks and "skipped" not in tasks and "33.3" not in tasks


def test_long_symptom_log_wraps_as_plain_text_with_repeating_headers():
    symptom = {"symptom_type": "Cough & sneeze", "severity": 4,
               "description": '<img src="ignored"/> <b>twice</b> & < 5',
               "timestamp": "2026-11-01T03:25:00"}  # naive UTC
    data = {"symptoms": [symptom] + [dict(symptom, description="notes " * 1150 + "End-marker")]
            + [dict(symptom, description=f"Entry-{i:03}", severity=None) for i in range(65)]}
    name = "Alex " + "A" * 180 + " Example"
    pages = _pages(["symptoms"], data, "both", name)
    assert len(pages) > 2
    text = ""
    for n, page in enumerate(pages, 1):
        content = " ".join(page.extract_text().split())
        assert f"Page {n}" in content and "Alex" in content and "Oct 31" in content
        assert "Symptoms" in content and "Severity" in content and "Description" in content
        assert not page.get("/Annots") and not page.images
        text += content
    assert "Example" in text and symptom["description"] in text
    assert "11:25 PM EDT" in text and "4/10" in text and "None" not in text
    assert "End-marker" in text and text.count("Entry-") == 65


def _vitals():
    # Both occurrences of 01:00 on the fall-back night, with a long sample gap.
    points = [
        {"ts": START.timestamp() + minute * 60, "min": lo, "avg": avg, "max": hi, "count": n}
        for minute, lo, avg, hi, n in [(300, 87, 94, 99, 10), (305, 89, 95, 98, 10),
                                      (360, 94, 96.5, 99, 20)]
    ]
    return {
        "vitals_summary": {"sample_count": 40, "coverage_minutes": 12, "window_minutes": 780,
                           "spo2": {"time_below_90_minutes": 0.7}, "heart_rate": {}},
        "vitals_chart": [{"ts": START.timestamp(), "spo2": 12345, "hr": 65432}],
        "bucket_minutes": 5,
        "series": [{"key": "spo2", "label": "SpO2", "unit": "%", "points": points},
                   {"key": "heart_rate", "label": "Heart rate", "unit": "bpm", "points": []}],
    }


def test_sensor_coverage_and_below_90_estimate_follow_section_filters():
    data = _vitals()
    text = _text(["spo2"], data)
    assert "Incomplete sensor coverage" in text and "12 of 780 min" in text
    assert "below 90% (estimate): 0.7 min" in text and "Heart rate" not in text
    data["vitals_summary"]["spo2"]["time_below_90_minutes"] = 0
    assert "below 90% (estimate): 0 min" in _text(["spo2"], data)
    data["vitals_summary"] = {}
    text = _text(["heart_rate"], data)
    assert "No sensor coverage" in text and "Heart rate" in text and "No readings" in text
    assert "SpO2" not in text and "below 90" not in text


def test_numeric_tables_use_selected_bins_and_a_weighted_summary():
    data = _vitals()
    data["series"].append({"key": "weight", "label": "Weight", "unit": "lbs",
                           "points": [dict(data["series"][0]["points"][0], min=176)]})
    text = _text(["spo2"], data, "tables")
    assert "SpO2 (%)" in text and "Average 95.5" in text and "40 readings" in text
    assert "5-min" in text and "Min Avg Max Samples" in text
    assert "Nov 1, 1:00 AM EDT 87 94 99 10" in text
    assert "Nov 1, 1:00 AM EST 94 96.5 99 20" in text
    for omitted in ("12345", "65432", "Heart rate", "Weight", "176", "Trend"):
        assert omitted not in text


def test_chart_uses_real_elapsed_time_and_does_not_connect_missing_bins():
    data = _vitals()
    page, = _pages(["spo2"], data, "charts")
    text = " ".join(page.extract_text().split())
    assert "Trend" in text and "5-min" in text and "gaps" in text
    assert "Samples" not in text and "12345" not in text
    # Inspect the vector art, not just the legend. Three range bars are at
    # 01:00 EDT, 01:05 EDT and 01:00 EST; only the first two may be joined.
    bars, segments = [], []
    for args, op in page.get_contents().operations:
        if op == b"m":
            x, y = map(float, args)
        if op == b"l":
            x2, y2 = map(float, args)
            if x2 == x and abs(y2 - y) > 10:
                bars.append(x)
            if x2 != x and y2 != y:
                segments.append((x, x2))
            x, y = x2, y2
    assert len(bars) == 3
    assert abs((bars[2] - bars[0]) / (bars[1] - bars[0]) - 12) < 0.01
    assert segments == [(bars[0], bars[1])]
    both = _text(["spo2"], data, "both")
    assert "Trend" in both and "Min Avg Max Samples" in both


def test_overnight_numeric_log_is_compact_with_repeating_bin_headers():
    data = _vitals()
    points = data["series"][0]["points"]
    points[:] = [dict(points[0], ts=START.timestamp() + 300 * i) for i in range(155)]
    pages = _pages(["spo2"], data, "tables")
    assert len(pages) == 2
    texts = [" ".join(p.extract_text().split()) for p in pages]
    for text in texts:
        assert "SpO2 (%)" in text and "5-min" in text
        assert "Min Avg Max Samples" in text and not text.endswith("Samples")
    assert " ".join(texts).count("87 94 99 10") == 155


def test_split_units_and_single_readings_keep_labels_in_both_views():
    data = _vitals()
    data["series"][0]["label"] = "SpO₂"
    expected = ["SpO2 (%)"]  # packaged Vera lacks a subscript two
    selected = ["spo2", "temperature", "blood_pressure", "weight", "respiratory_rate"]
    for key, label, unit, value in [
        ("temperature", "Temperature", "°F", 98.6),
        ("respiratory_rate", "Respiratory rate", "/min", 17),
        ("blood_pressure", "Blood pressure / systolic", "mmHg", 112),
        ("weight", "Weight", "kg", 40),
        ("weight", "Weight", "lb", 88),
    ]:
        point = dict(ts=START.timestamp(), min=value, avg=value, max=value, count=1)
        data["series"].append(dict(key=key, label=label, unit=unit, points=[point]))
        expected.append(f"{label} ({unit})")
    text = _text(selected, data, "both")
    for label in expected:
        assert text.count(label) >= 3  # summary, trend, bin table
    assert "1 readings" not in text and "Heart rate" not in text


def test_alert_trigger_and_ranges_only_for_selected_vitals():
    data = {**_episodes(), **_vitals()}
    sats = _text(["alerts", "spo2"], data)
    assert "SpO2 alarm" in sats and "83–97%" in sats
    assert "126" not in sats and "bpm" not in sats and "Oxygen" not in sats
    pulse = _text(["alerts", "heart_rate"], data)
    assert "69–126 bpm" in pulse and "SpO2" not in pulse and "83" not in pulse
    assert "Heart rate alarm" not in pulse and "2.5" not in pulse


def test_quiet_alert_log_still_warns_about_monitoring_gaps_without_disclosing_vitals():
    data = {**_vitals(), "alerts": {"total": 0, "items": []}}
    text = _text(["alerts"], data)
    assert "No alerts recorded" in text and "Incomplete sensor coverage" in text
    assert "SpO2" not in text and "below 90" not in text and "Heart rate" not in text
    data["vitals_summary"] = {}
    assert "No sensor coverage" in _text(["alerts"], data)


def test_typical_full_handoff_keeps_both_trends_on_one_sheet():
    data = {**_episodes(), **_vitals()}
    point = dict(min=69, avg=80, max=91, count=40, ts=START.timestamp())
    data["series"][1]["points"] = [point]
    data["care_checklist"] = {
        key: [{"name": "Example", "status": status, "scheduled_time": "Oct 31, 8:30 PM"}
              for status in ("missed", "skipped")] for key in ("medications", "care_tasks")
    }
    data["symptoms"] = [{"timestamp": "2026-11-01T03:48:00", "symptom_type": "Cough",
                         "severity": 3, "description": "Two short episodes after turning. Settled after 10 minutes."}]
    sections = ["alerts", "spo2", "heart_rate", "oxygen", "medications", "care_tasks", "symptoms"]
    pages = _pages(sections, data)
    assert len(pages) == 1
    text = pages[0].extract_text()
    assert text.count("Trend") == 2 and "2.5" in text and "Oxygen" in text
    assert "Cough" in text and text.count("Example") == 5


def test_long_recorded_vital_name_wraps_in_the_chart_too():
    data = _vitals()
    long_name = "W" * 95
    data["series"][0]["label"] = "SpO2 · " + long_name + " (recorded vitals)"
    page, = _pages(["spo2"], data)
    lines = page.extract_text().splitlines()
    assert all(long_name not in line for line in lines)
    assert "".join("".join(lines).split()).count(long_name) == 2


def test_long_alert_log_never_repeats_a_header_at_the_foot_of_a_page():
    data = _episodes()
    data["alerts"]["items"] *= 20
    data["alerts"].update(total=40, inferred=20, unclosed=20, total_duration_minutes=70)
    data["oxygen"].update(episodes=40, total_minutes=70)
    pages = _pages(["alerts", "spo2", "heart_rate", "oxygen"], data)
    assert len(pages) > 1
    for page in pages:
        text = page.extract_text().strip()
        assert text.count("Alerts / Start") == 1
        assert not text.endswith("Readings")
