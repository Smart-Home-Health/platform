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
import logging
from collections import Counter
from datetime import datetime, date, time, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Query, HTTPException, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from zoneinfo import ZoneInfo

from db import get_db
from dependencies import require_unlocked_user, schedule_profile_level
from crud.medication_occurrences import medication_report_history
from crud.scheduling import get_scheduled_medications, get_scheduled_care_tasks
from utils.datetime_utils import resolve_tz_for_patient, make_utc


def _pg_tz(db: Session, patient_id: int) -> str:
    """The patient's account IANA timezone name, safe to embed in SQL.

    `resolve_tz_for_patient` only ever returns a ZoneInfo built from the tz
    database (falling back to the default on anything invalid), so `.key` is
    always a real IANA name (e.g. "America/Los_Angeles") with no quoting risk.
    Used for `AT TIME ZONE '<tz>'` day-bucketing instead of a hardcoded zone.
    """
    return resolve_tz_for_patient(db, patient_id).key

logger = logging.getLogger("app")


def _require_report_profile(patient_id: int, response: Response, db: Session = Depends(get_db),
                            user=Depends(require_unlocked_user)):
    """Read-only grants are sufficient, but never cross the signed-in account."""
    schedule_profile_level(db, user, patient_id)
    response.headers['Cache-Control'] = 'no-store'


router = APIRouter(prefix="/api/reports", tags=["reports"], dependencies=[Depends(_require_report_profile)])

VITAL_UNITS = {
    "spo2": "%",
    "heart_rate": "bpm",
    "respiratory_rate": "/min",
    "blood_pressure": "mmHg",
    "temperature": "°F",
    "weight": "lbs",
}

ALLOWED_VITAL_TYPES = set(VITAL_UNITS.keys())
ALLOWED_AGGREGATIONS = {"hour", "15min", "5min", "none"}


def _local_day_bounds(d: date, tz_name: str):
    """Naive-UTC [start, end) bounds for the local calendar day ``d`` in the
    given account timezone (DST-safe via zoneinfo). Naive because the compared
    columns are stored as naive UTC."""
    tz = ZoneInfo(tz_name)
    local_start = datetime.combine(d, time.min, tzinfo=tz)
    local_end = datetime.combine(d + timedelta(days=1), time.min, tzinfo=tz)
    return (
        local_start.astimezone(timezone.utc).replace(tzinfo=None),
        local_end.astimezone(timezone.utc).replace(tzinfo=None),
    )


def _parse_dates(dates_str: str) -> list[date]:
    parts = [p.strip() for p in dates_str.split(",") if p.strip()]
    if not parts:
        raise HTTPException(status_code=400, detail="No dates provided")
    if len(parts) > 7:
        raise HTTPException(status_code=400, detail="Maximum 7 dates allowed")
    parsed = []
    for p in parts:
        try:
            parsed.append(datetime.strptime(p, "%Y-%m-%d").date())
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid date: {p}")
    return sorted(set(parsed))


# ---------------------------------------------------------------------------
# Time-bucket SQL expressions by aggregation level
# ---------------------------------------------------------------------------

def _bucket_sql(ts_col: str, agg: str, tz_name: str):
    """Return (select_expr, group_expr) for the given aggregation level.
    For 'none', group_expr is None (no GROUP BY). ``tz_name`` is a validated
    IANA zone (see _pg_tz)."""
    tz = f"{ts_col} AT TIME ZONE '{tz_name}'"
    if agg == "none":
        return (
            f"EXTRACT(HOUR FROM {tz}) "
            f"+ EXTRACT(MINUTE FROM {tz}) / 60.0 "
            f"+ EXTRACT(SECOND FROM {tz}) / 3600.0",
            None,
        )
    if agg == "5min":
        bucket = f"floor((EXTRACT(HOUR FROM {tz}) * 60 + EXTRACT(MINUTE FROM {tz})) / 5)"
        return f"{bucket} * 5 / 60.0", bucket
    if agg == "15min":
        bucket = f"floor((EXTRACT(HOUR FROM {tz}) * 60 + EXTRACT(MINUTE FROM {tz})) / 15)"
        return f"{bucket} * 15 / 60.0", bucket
    # hour (default)
    return f"EXTRACT(HOUR FROM {tz})::int", f"EXTRACT(HOUR FROM {tz})"


# ---------------------------------------------------------------------------
# Pulse-ox: stuck-sensor CTE (shared), then aggregate or raw select
# ---------------------------------------------------------------------------

_PULSE_OX_CTE = """
    WITH samples AS (
        SELECT
            timestamp, spo2, bpm,
            LAG(spo2) OVER w AS prev_spo2,
            LAG(bpm)  OVER w AS prev_bpm,
            LAG(timestamp) OVER w AS prev_ts
        FROM pulse_ox_data
        WHERE patient_id = :patient_id
          AND timestamp >= :start_ts
          AND timestamp < :end_ts
          AND spo2 IS NOT NULL AND spo2 > 0
          AND bpm IS NOT NULL AND bpm > 0
        WINDOW w AS (ORDER BY timestamp)
    ),
    marked AS (
        SELECT *,
            CASE
                WHEN spo2 = prev_spo2 AND bpm = prev_bpm
                     AND timestamp - prev_ts < INTERVAL '10 seconds'
                THEN 0 ELSE 1
            END AS new_run
        FROM samples
    ),
    runs AS (
        SELECT *, SUM(new_run) OVER (ORDER BY timestamp) AS run_id FROM marked
    ),
    with_dur AS (
        SELECT *,
            MAX(timestamp) OVER (PARTITION BY run_id)
              - MIN(timestamp) OVER (PARTITION BY run_id) AS run_dur
        FROM runs
    )
"""


def _build_pulse_ox_sql(col: str, agg: str, tz_name: str) -> str:
    sel_expr, grp_expr = _bucket_sql("timestamp", agg, tz_name)
    col_safe = "spo2" if col == "spo2" else "bpm"

    if grp_expr is None:  # raw
        return _PULSE_OX_CTE + f"""
    SELECT
        date(timestamp AT TIME ZONE '{tz_name}') AS day,
        ({sel_expr}) AS bucket,
        {col_safe}::float AS val
    FROM with_dur
    WHERE run_dur <= INTERVAL '60 seconds'
    ORDER BY day, bucket
"""
    return _PULSE_OX_CTE + f"""
    SELECT
        date(timestamp AT TIME ZONE '{tz_name}') AS day,
        ({sel_expr}) AS bucket,
        MIN({col_safe}) AS lo,
        AVG({col_safe})::float AS mean,
        MAX({col_safe}) AS hi,
        COUNT(*) AS n
    FROM with_dur
    WHERE run_dur <= INTERVAL '60 seconds'
    GROUP BY day, {grp_expr}
    ORDER BY day, bucket
"""


# ---------------------------------------------------------------------------
# Vent samples
# ---------------------------------------------------------------------------

def _build_vent_sql(agg: str, tz_name: str) -> str:
    sel_expr, grp_expr = _bucket_sql("recorded_at", agg, tz_name)

    base_where = """
    FROM vent_samples
    WHERE patient_id = :patient_id
      AND parameter_key = '9408'
      AND parameter_suffix = '50'
      AND recorded_at >= :start_ts
      AND recorded_at < :end_ts
      AND value_numeric IS NOT NULL
      AND value_numeric > 0 AND value_numeric <= 100
"""
    if grp_expr is None:
        return f"""
    SELECT
        date(recorded_at AT TIME ZONE '{tz_name}') AS day,
        ({sel_expr}) AS bucket,
        value_numeric::float AS val
    {base_where}
    ORDER BY day, bucket
"""
    return f"""
    SELECT
        date(recorded_at AT TIME ZONE '{tz_name}') AS day,
        ({sel_expr}) AS bucket,
        MIN(value_numeric) AS lo,
        AVG(value_numeric)::float AS mean,
        MAX(value_numeric) AS hi,
        COUNT(*) AS n
    {base_where}
    GROUP BY day, {grp_expr}
    ORDER BY day, bucket
"""


# ---------------------------------------------------------------------------
# Manual vitals
# ---------------------------------------------------------------------------

def _build_vitals_sql(agg: str, tz_name: str, vital_group: Optional[str] = None) -> str:
    sel_expr, grp_expr = _bucket_sql("timestamp", agg, tz_name)

    group_filter = "AND vital_group = :vital_group" if vital_group else ""

    base_where = f"""
    FROM vitals
    WHERE patient_id = :patient_id
      AND vital_type = :vital_type
      AND timestamp >= :start_ts
      AND timestamp < :end_ts
      {group_filter}
      AND value IS NOT NULL
"""
    if grp_expr is None:
        return f"""
    SELECT
        date(timestamp AT TIME ZONE '{tz_name}') AS day,
        ({sel_expr}) AS bucket,
        value::float AS val
    {base_where}
    ORDER BY day, bucket
"""
    return f"""
    SELECT
        date(timestamp AT TIME ZONE '{tz_name}') AS day,
        ({sel_expr}) AS bucket,
        MIN(value) AS lo,
        AVG(value)::float AS mean,
        MAX(value) AS hi,
        COUNT(*) AS n
    {base_where}
    GROUP BY day, {grp_expr}
    ORDER BY day, bucket
"""


# ---------------------------------------------------------------------------
# Row converters
# ---------------------------------------------------------------------------

def _rows_to_points_agg(rows):
    """Aggregated rows (day, t, lo, mean, hi, n) → per-date point lists."""
    by_date: dict[str, list] = {}
    for r in rows:
        day_str = str(r.day)
        by_date.setdefault(day_str, []).append({
            "hour": round(float(r.bucket), 4),
            "min": float(r.lo) if r.lo is not None else None,
            "avg": round(float(r.mean), 1) if r.mean is not None else None,
            "max": float(r.hi) if r.hi is not None else None,
            "count": int(r.n),
        })
    return by_date


def _rows_to_points_raw(rows):
    """Raw rows (day, t, val) → per-date point lists."""
    by_date: dict[str, list] = {}
    for r in rows:
        day_str = str(r.day)
        by_date.setdefault(day_str, []).append({
            "hour": round(float(r.bucket), 4),
            "avg": round(float(r.val), 1) if r.val is not None else None,
        })
    return by_date


def _rows_to_points(rows, agg: str):
    if agg == "none":
        return _rows_to_points_raw(rows)
    return _rows_to_points_agg(rows)


# ---------------------------------------------------------------------------
# Query helpers
# ---------------------------------------------------------------------------

def _query_pulse_ox(db: Session, patient_id: int, dates: list[date], col: str, agg: str):
    if not dates:
        return {}
    tz_name = _pg_tz(db, patient_id)
    earliest_start, _ = _local_day_bounds(dates[0], tz_name)
    _, latest_end = _local_day_bounds(dates[-1], tz_name)

    sql_str = _build_pulse_ox_sql(col, agg, tz_name)
    rows = db.execute(
        text(sql_str),
        {"patient_id": patient_id, "start_ts": earliest_start, "end_ts": latest_end},
    ).all()
    return _rows_to_points(rows, agg)


def _query_vent(db: Session, patient_id: int, dates: list[date], agg: str):
    if not dates:
        return {}
    tz_name = _pg_tz(db, patient_id)
    earliest_start, _ = _local_day_bounds(dates[0], tz_name)
    _, latest_end = _local_day_bounds(dates[-1], tz_name)

    sql_str = _build_vent_sql(agg, tz_name)
    rows = db.execute(
        text(sql_str),
        {"patient_id": patient_id, "start_ts": earliest_start, "end_ts": latest_end},
    ).all()
    return _rows_to_points(rows, agg)


def _query_vitals(db: Session, patient_id: int, dates: list[date], vital_type: str,
                  agg: str, vital_group: Optional[str] = None):
    if not dates:
        return {}
    tz_name = _pg_tz(db, patient_id)
    earliest_start, _ = _local_day_bounds(dates[0], tz_name)
    _, latest_end = _local_day_bounds(dates[-1], tz_name)

    params: dict = {
        "patient_id": patient_id,
        "vital_type": vital_type,
        "start_ts": earliest_start,
        "end_ts": latest_end,
    }
    if vital_group:
        params["vital_group"] = vital_group

    sql_str = _build_vitals_sql(agg, tz_name, vital_group)
    rows = db.execute(text(sql_str), params).all()
    return _rows_to_points(rows, agg)


def _dates_with_pulse_ox(db: Session, patient_id: int, dates: list[date]) -> set[str]:
    if not dates:
        return set()
    tz_name = _pg_tz(db, patient_id)
    earliest_start, _ = _local_day_bounds(dates[0], tz_name)
    _, latest_end = _local_day_bounds(dates[-1], tz_name)
    rows = db.execute(text(f"""
        SELECT DISTINCT date(timestamp AT TIME ZONE '{tz_name}')::text AS d
        FROM pulse_ox_data
        WHERE patient_id = :pid
          AND timestamp >= :start_ts AND timestamp < :end_ts
          AND spo2 IS NOT NULL AND spo2 > 0
    """), {"pid": patient_id, "start_ts": earliest_start, "end_ts": latest_end}).all()
    return {r.d for r in rows}


def _dates_with_vent(db: Session, patient_id: int, dates: list[date]) -> set[str]:
    if not dates:
        return set()
    tz_name = _pg_tz(db, patient_id)
    earliest_start, _ = _local_day_bounds(dates[0], tz_name)
    _, latest_end = _local_day_bounds(dates[-1], tz_name)
    rows = db.execute(text(f"""
        SELECT DISTINCT date(recorded_at AT TIME ZONE '{tz_name}')::text AS d
        FROM vent_samples
        WHERE patient_id = :pid
          AND parameter_key = '9408' AND parameter_suffix = '50'
          AND recorded_at >= :start_ts AND recorded_at < :end_ts
          AND value_numeric IS NOT NULL AND value_numeric > 0
    """), {"pid": patient_id, "start_ts": earliest_start, "end_ts": latest_end}).all()
    return {r.d for r in rows}


@router.get("/day-over-day")
async def day_over_day(
    patient_id: int,
    vital_type: str,
    dates: str = Query(..., description="Comma-separated YYYY-MM-DD (max 7)"),
    aggregation: str = Query("hour", description="Aggregation: hour, 15min, 5min, none"),
    db: Session = Depends(get_db),
):
    if vital_type not in ALLOWED_VITAL_TYPES:
        raise HTTPException(status_code=400, detail=f"Invalid vital_type: {vital_type}")
    if aggregation not in ALLOWED_AGGREGATIONS:
        raise HTTPException(status_code=400, detail=f"Invalid aggregation: {aggregation}")

    parsed_dates = _parse_dates(dates)
    empty_points: list = []

    days_result = []

    if vital_type in ("spo2", "heart_rate"):
        col = "spo2" if vital_type == "spo2" else "bpm"
        device_dates = _dates_with_pulse_ox(db, patient_id, parsed_dates)
        device_date_objs = [d for d in parsed_dates if d.isoformat() in device_dates]
        manual_date_objs = [d for d in parsed_dates if d.isoformat() not in device_dates]

        device_data = _query_pulse_ox(db, patient_id, device_date_objs, col, aggregation)
        manual_data = _query_vitals(db, patient_id, manual_date_objs, vital_type, aggregation)

        for d in parsed_dates:
            ds = d.isoformat()
            if ds in device_data:
                days_result.append({"date": ds, "source": "pulse_ox", "hourly": device_data[ds]})
            elif ds in manual_data:
                days_result.append({"date": ds, "source": "manual", "hourly": manual_data[ds]})
            else:
                days_result.append({"date": ds, "source": "none", "hourly": list(empty_points)})

    elif vital_type == "respiratory_rate":
        vent_dates = _dates_with_vent(db, patient_id, parsed_dates)
        vent_date_objs = [d for d in parsed_dates if d.isoformat() in vent_dates]
        manual_date_objs = [d for d in parsed_dates if d.isoformat() not in vent_dates]

        vent_data = _query_vent(db, patient_id, vent_date_objs, aggregation)
        manual_data = _query_vitals(db, patient_id, manual_date_objs, "respiratory_rate", aggregation)

        for d in parsed_dates:
            ds = d.isoformat()
            if ds in vent_data:
                days_result.append({"date": ds, "source": "vent", "hourly": vent_data[ds]})
            elif ds in manual_data:
                days_result.append({"date": ds, "source": "manual", "hourly": manual_data[ds]})
            else:
                days_result.append({"date": ds, "source": "none", "hourly": list(empty_points)})

    elif vital_type == "blood_pressure":
        data = _query_vitals(db, patient_id, parsed_dates, "blood_pressure", aggregation, vital_group="map")
        for d in parsed_dates:
            ds = d.isoformat()
            days_result.append({"date": ds, "source": "manual", "hourly": data.get(ds, list(empty_points))})

    elif vital_type == "temperature":
        data = _query_vitals(db, patient_id, parsed_dates, "temperature", aggregation, vital_group="body")
        for d in parsed_dates:
            ds = d.isoformat()
            days_result.append({"date": ds, "source": "manual", "hourly": data.get(ds, list(empty_points))})

    else:
        data = _query_vitals(db, patient_id, parsed_dates, vital_type, aggregation)
        for d in parsed_dates:
            ds = d.isoformat()
            days_result.append({"date": ds, "source": "manual", "hourly": data.get(ds, list(empty_points))})

    return {
        "vital_type": vital_type,
        "unit": VITAL_UNITS.get(vital_type, ""),
        "aggregation": aggregation,
        "days": days_result,
    }


# ---------------------------------------------------------------------------
# Overnight monitoring summary
# ---------------------------------------------------------------------------

def _overnight_bounds(d: date, start_hour: int, end_hour: int, tz_name: str):
    tz = ZoneInfo(tz_name)
    local_start = datetime.combine(d, time(start_hour), tzinfo=tz)
    local_end = datetime.combine(d + timedelta(days=1), time(end_hour), tzinfo=tz)
    return local_start, local_end


@router.get("/overnight")
async def overnight_summary(
    patient_id: int,
    report_date: str = Query(..., description="Night-of date YYYY-MM-DD"),
    start_hour: int = Query(20, description="Start hour (local, 0-23)"),
    end_hour: int = Query(8, description="End hour next day (local, 0-23)"),
    db: Session = Depends(get_db),
):
    try:
        d = datetime.strptime(report_date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format")

    if start_hour < 0 or start_hour > 23 or end_hour < 0 or end_hour > 23:
        raise HTTPException(status_code=400, detail="Hours must be 0-23")

    bounds = _overnight_bounds(d, start_hour, end_hour, _pg_tz(db, patient_id))
    return window_summary(db, patient_id, *bounds)


def _pulse_summary(db, patient_id, utc_start, utc_end):

    # --- Vitals summary (pulse ox) ---
    vitals_rows = db.execute(text("""
        WITH filtered AS (
            SELECT spo2, bpm, timestamp
            FROM pulse_ox_data
            WHERE patient_id = :pid
              AND timestamp >= :start AND timestamp < :end
              AND spo2 IS NOT NULL AND spo2 > 0
              AND bpm IS NOT NULL AND bpm > 0
        )
        SELECT
            MIN(spo2) AS spo2_min, AVG(spo2)::float AS spo2_avg, MAX(spo2) AS spo2_max,
            MIN(bpm)  AS hr_min,   AVG(bpm)::float  AS hr_avg,   MAX(bpm)  AS hr_max,
            COUNT(*)  AS sample_count
        FROM filtered
    """), {"pid": patient_id, "start": utc_start, "end": utc_end}).first()

    vitals_summary = {}
    if vitals_rows and vitals_rows.sample_count and vitals_rows.sample_count > 0:
        # Time below SpO2 90
        below_90 = db.execute(text("""
            SELECT COUNT(*) AS cnt
            FROM pulse_ox_data
            WHERE patient_id = :pid
              AND timestamp >= :start AND timestamp < :end
              AND spo2 IS NOT NULL AND spo2 > 0 AND spo2 < 90
              AND bpm IS NOT NULL AND bpm > 0
        """), {"pid": patient_id, "start": utc_start, "end": utc_end}).scalar() or 0

        # Estimate minutes below 90 — each sample is roughly 4 seconds apart
        time_below_90_min = round(below_90 * 4 / 60, 1)

        # How much of the window the sensor actually covered: minutes that hold
        # at least one reading. Counted rather than derived from the sample
        # count, because readers differ in cadence — at 2s per sample a
        # 4s-per-sample estimate reports a full night no matter how many gaps
        # there were.
        window_minutes = round((utc_end - utc_start).total_seconds() / 60, 1)
        covered_minutes = db.execute(text("""
            SELECT COUNT(DISTINCT date_trunc('minute', timestamp)) AS mins
            FROM pulse_ox_data
            WHERE patient_id = :pid
              AND timestamp >= :start AND timestamp < :end
              AND spo2 IS NOT NULL AND spo2 > 0
              AND bpm IS NOT NULL AND bpm > 0
        """), {"pid": patient_id, "start": utc_start, "end": utc_end}).scalar() or 0
        coverage_minutes = round(min(float(covered_minutes), window_minutes), 1)

        vitals_summary = {
            "sample_count": int(vitals_rows.sample_count),
            "coverage_minutes": coverage_minutes,
            "window_minutes": window_minutes,
            "spo2": {
                "min": int(vitals_rows.spo2_min),
                "avg": round(vitals_rows.spo2_avg, 1),
                "max": int(vitals_rows.spo2_max),
                "time_below_90_minutes": time_below_90_min,
            },
            "heart_rate": {
                "min": int(vitals_rows.hr_min),
                "avg": round(vitals_rows.hr_avg, 1),
                "max": int(vitals_rows.hr_max),
            },
        }

    return vitals_summary


def _pulse_chart(db, patient_id, utc_start, utc_end):
    chart_rows = db.execute(text("""
        SELECT
            EXTRACT(EPOCH FROM timestamp)::bigint AS ts,
            spo2, bpm
        FROM pulse_ox_data
        WHERE patient_id = :pid
          AND timestamp >= :start AND timestamp < :end
          AND spo2 IS NOT NULL AND spo2 > 0
          AND bpm IS NOT NULL AND bpm > 0
        ORDER BY timestamp
    """), {"pid": patient_id, "start": utc_start, "end": utc_end}).all()

    # Downsample to ~1 point per 5 minutes for chart performance
    vitals_chart = []
    last_ts = 0
    for r in chart_rows:
        if r.ts - last_ts >= 300:
            vitals_chart.append({"ts": r.ts, "spo2": int(r.spo2), "hr": int(r.bpm)})
            last_ts = r.ts

    return vitals_chart


def _alert_summary(db, patient_id, utc_start, utc_end):
    alert_rows = db.execute(text("""
        SELECT id, start_time, end_time,
               spo2_min, spo2_max, bpm_min, bpm_max,
               spo2_alarm_triggered, hr_alarm_triggered,
               oxygen_used, oxygen_highest, oxygen_unit, acknowledged, end_source
        FROM monitoring_alerts
        WHERE patient_id = :pid
          AND (account_id IS NULL OR account_id = (SELECT account_id FROM patients WHERE id = :pid))
          AND start_time >= :start AND start_time < :end
        ORDER BY start_time
    """), {"pid": patient_id, "start": utc_start, "end": utc_end}).all()

    alert_items = []
    total_alert_minutes = 0
    longest_alert_minutes = 0
    oxygen_episodes = 0
    oxygen_total_minutes = 0
    oxygen_highest_flow = 0

    for a in alert_rows:
        start_t = make_utc(a.start_time)
        end_t = make_utc(a.end_time) if a.end_time else None

        # An alert with no end_time was never closed. The episode itself is
        # real, but its length is not knowable: the sensor data usually shows
        # the desat recovered minutes later while the row stayed open, so
        # running it to the end of the window would invent hours of alert
        # time. Count the episode, leave the duration unknown, and keep it
        # out of the totals.
        duration = round((end_t - start_t).total_seconds() / 60, 1) if end_t else None
        if duration is not None:
            total_alert_minutes += duration
            if duration > longest_alert_minutes:
                longest_alert_minutes = duration

        if a.oxygen_used:
            oxygen_episodes += 1
            if duration is not None:
                oxygen_total_minutes += duration
            if a.oxygen_highest and a.oxygen_highest > oxygen_highest_flow:
                oxygen_highest_flow = a.oxygen_highest

        alert_items.append({
            "start_time": a.start_time.isoformat(),
            "end_time": a.end_time.isoformat() if a.end_time else None,
            "duration_minutes": duration,
            "unclosed": end_t is None,
            # The end was reconstructed from the sensor stream rather than
            # watched happening, so the duration is an estimate.
            "end_inferred": bool(a.end_source) and a.end_source.startswith("inferred"),
            "end_source": a.end_source,
            "spo2_min": a.spo2_min,
            "spo2_max": a.spo2_max,
            "bpm_min": a.bpm_min,
            "bpm_max": a.bpm_max,
            "spo2_alarm": bool(a.spo2_alarm_triggered),
            "hr_alarm": bool(a.hr_alarm_triggered),
            "oxygen_used": bool(a.oxygen_used),
            "oxygen_highest": float(a.oxygen_highest) if a.oxygen_highest is not None else None,
            "oxygen_unit": a.oxygen_unit,
            "acknowledged": bool(a.acknowledged),
        })

    return {
        'total': len(alert_items),
        'total_duration_minutes': round(total_alert_minutes, 1),
        'longest_duration_minutes': round(longest_alert_minutes, 1),
        'unclosed': sum(1 for i in alert_items if i['unclosed']),
        'inferred': sum(1 for i in alert_items if i['end_inferred']),
        'items': alert_items,
    }, {
        'episodes': oxygen_episodes,
        'total_minutes': round(oxygen_total_minutes, 1),
        'highest_flow': oxygen_highest_flow,
    }


def _care_checklists(db, patient_id, local_start, local_end, sections):
    tz = local_start.tzinfo
    all_meds, all_tasks = [], []
    day = local_start.date()
    while datetime.combine(day, time.min, tzinfo=tz) < local_end:
        if sections is None or 'medications' in sections:
            all_meds.extend(get_scheduled_medications(db, day, patient_id, tz=tz, strict=sections is not None))
        if sections is None or 'care_tasks' in sections:
            all_tasks.extend(get_scheduled_care_tasks(db, day, patient_id, tz=tz, strict=sections is not None))
        day += timedelta(days=1)

    local_start_aware = local_start.astimezone(timezone.utc)
    local_end_aware = local_end.astimezone(timezone.utc)
    # Unlike vitals and alerts, both scheduled_time columns store naive UTC.
    utc_start = local_start_aware.replace(tzinfo=None)
    utc_end = local_end_aware.replace(tzinfo=None)

    all_med_log_rows = (medication_report_history(db, patient_id, local_start_aware, local_end_aware)
                        if sections is None or 'medications' in sections else ())

    # The day view places unlinked logs at completion time. In a report only
    # a true ad hoc log belongs there: deleting a schedule keeps its due time.
    all_task_log_rows = db.execute(text("""
        SELECT ctl.id AS log_id, ctl.schedule_id, ctl.scheduled_time, ctl.completed_at,
               ctl.status, ct.name AS task_name, ctl.detached_schedule->>'key' AS detached_key
        FROM care_task_log ctl
        JOIN care_task ct ON ct.id = ctl.care_task_id
        LEFT JOIN care_task_schedule cts ON cts.id = ctl.schedule_id
        WHERE ctl.patient_id = :pid AND ctl.voided_at IS NULL
          AND (ct.patient_id IS NULL OR ct.patient_id = :pid)
          AND (ct.account_id IS NULL OR ct.account_id = (SELECT account_id FROM patients WHERE id = :pid))
          AND ((ctl.schedule_id IS NULL AND (ctl.detached_schedule IS NULL
               OR ctl.detached_schedule->>'matched' = 'true')) OR (cts.care_task_id = ctl.care_task_id
               AND (cts.patient_id IS NULL OR cts.patient_id = :pid)))
          AND ((ctl.scheduled_time >= :start AND ctl.scheduled_time < :end)
               OR (ctl.schedule_id IS NULL AND ctl.detached_schedule IS NULL AND ctl.scheduled_time IS NULL
                   AND ctl.completed_at >= :actual_start AND ctl.completed_at < :actual_end))
        ORDER BY ctl.id
    """), {"pid": patient_id, "start": utc_start, "end": utc_end,
           "actual_start": local_start_aware, "actual_end": local_end_aware}).all()

    def _occurrence_key(schedule_id, scheduled_time, log_id):
        # Use log identity for ad hoc entries and older deletions without a
        # saved schedule key. Distinct records can legitimately share a minute.
        if schedule_id is None:
            return (None, log_id)
        # Cron can fire more than once per minute. Medication history has
        # already resolved the precision of any legacy due time.
        return (schedule_id, make_utc(scheduled_time).replace(microsecond=0))

    def _fmt_time(dt, *, scheduled=False):
        if dt is None:
            return None
        if isinstance(dt, str):
            dt = datetime.fromisoformat(dt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        local = dt.astimezone(tz)
        prefix = "%b %-d, " if sections is not None else ""
        clock = "%-I:%M:%S %p" if scheduled and local.second else "%-I:%M %p"
        return local.strftime(prefix + clock)

    def _log_med_status(scheduled_dt, administered_dt, dose_amount):
        if dose_amount == 0:
            return "skipped"
        if scheduled_dt and administered_dt:
            diff = (administered_dt - scheduled_dt).total_seconds() / 60
            return "on_time" if abs(diff) <= 15 else "late"
        return "on_time"

    def _scheduled(rows, name_field, time_field):
        # The board selects one actionable record. Use it only for expected
        # firings and coverage; the scoped logs below determine every outcome.
        items = {}
        for row in rows:
            if row.get("is_prn") or row.get("scheduled_time") is None:
                continue
            due = row["scheduled_time"]
            due = make_utc(datetime.fromisoformat(due) if isinstance(due, str) else due)
            if local_start_aware <= due < local_end_aware:
                key = _occurrence_key(row["schedule_id"], due, row.get("log_id"))
                items[key] = (due, {
                    "name": row[name_field], "scheduled_time": _fmt_time(due, scheduled=True),
                    "status": "covered" if row.get("status") == "covered" else "missed",
                    time_field: None,
                })
        return items

    def _record(items, key, due, name, status, time_field, actual):
        # Both queries return logs in source ID order. For agreeing entries,
        # display the last recorded time. A skip and a completion cannot be
        # reconciled by picking a winner, even if more entries follow.
        if key in items:
            previous = items[key][1]["status"]
            if previous == "needs_review" or (
                previous not in ("missed", "covered") and (previous == "skipped") != (status == "skipped")
            ):
                status, actual = "needs_review", None
        items[key] = (due, {
            "name": name, "scheduled_time": _fmt_time(due, scheduled=True), "status": status,
            time_field: _fmt_time(actual),
        })

    internal_meds = _scheduled(all_meds, "medication_name", "administered_at")
    for due, group, name in all_med_log_rows:
        # A detached group already represents one former slot. Do not merge
        # different schedules for the same drug just because their times agree.
        key = _occurrence_key(group[0].schedule_id, due, group[0].id)
        for log in group:
            actual = make_utc(log.administered_at)
            status = _log_med_status(due, actual, log.dose_amount)
            _record(internal_meds, key, due, name, status, "administered_at", actual)

    internal_tasks = _scheduled(all_tasks, "care_task_name", "completed_at")
    for r in all_task_log_rows:
        key = _occurrence_key(r.schedule_id if r.schedule_id is not None else r.detached_key,
                              r.scheduled_time, r.log_id)
        due = make_utc(r.scheduled_time or r.completed_at)
        status = "skipped" if r.status == "skipped" else "completed"
        _record(internal_tasks, key, due, r.task_name, status, "completed_at", r.completed_at)

    med_checklist = [item for _, item in sorted(internal_meds.values(), key=lambda pair: pair[0])]
    task_checklist = [item for _, item in sorted(internal_tasks.values(), key=lambda pair: pair[0])]

    return (med_checklist if sections is None or 'medications' in sections else [],
            task_checklist if sections is None or 'care_tasks' in sections else [])


def _care_compliance(med_checklist, task_checklist):
    """Count checklist outcomes consistently for Overnight, PDF and Weekly."""
    meds = Counter(item["status"] for item in med_checklist)
    tasks = Counter(item["status"] for item in task_checklist)
    administered = meds["on_time"] + meds["late"]
    done = administered + tasks["completed"]
    # Skips and conflicts each count once in scheduled totals, coverage does
    # not. Only confirmed completions and missed occurrences are graded.
    eligible = done + meds["missed"] + tasks["missed"]
    return {
        "medications": {
            "total_scheduled": len(med_checklist),
            "administered": administered,
            "on_time": meds["on_time"],
            "late": meds["late"],
            "skipped": meds["skipped"],
            "missed": meds["missed"],
            **({"needs_review": meds["needs_review"]} if meds["needs_review"] else {}),
        },
        "care_tasks": {
            "total_scheduled": len(task_checklist) - tasks["covered"],
            "completed": tasks["completed"],
            "skipped": tasks["skipped"],
            "missed": tasks["missed"],
            **({"needs_review": tasks["needs_review"]} if tasks["needs_review"] else {}),
        },
        "overall_pct": round(done / eligible * 100, 1) if eligible else None,
    }


def _symptoms(db, patient_id, utc_start, utc_end):
    symptom_rows = db.execute(text("""
        SELECT symptom_type, severity, timestamp, description
        FROM symptoms
        WHERE patient_id = :pid
          AND (account_id IS NULL OR account_id = (SELECT account_id FROM patients WHERE id = :pid))
          AND timestamp >= :start AND timestamp < :end
        ORDER BY timestamp
    """), {"pid": patient_id, "start": utc_start, "end": utc_end}).all()

    return [
        {
            "symptom_type": s.symptom_type,
            "severity": s.severity,
            "timestamp": s.timestamp.isoformat() if s.timestamp else None,
            "description": s.description,
        }
        for s in symptom_rows
    ]


def window_summary(db, patient_id, local_start, local_end, sections=None):
    """Shared Overnight definitions. PDFs use bounded series instead of raw chart rows."""
    args = db, patient_id, make_utc(local_start), make_utc(local_end)
    full = sections is None
    vitals_summary = {}
    if full or sections.intersection({'alerts', 'spo2', 'heart_rate'}):
        vitals_summary = _pulse_summary(*args)
    alerts, oxygen = {}, {}
    if full or sections.intersection({'alerts', 'oxygen'}):
        alerts, oxygen = _alert_summary(*args)
    med_checklist, task_checklist = [], []
    if full or sections.intersection({'medications', 'care_tasks'}):
        med_checklist, task_checklist = _care_checklists(db, patient_id, local_start, local_end, sections)

    return {
        "date": local_start.date().isoformat(),
        "window": {
            "start": local_start.strftime("%Y-%m-%dT%H:%M"),
            "end": local_end.strftime("%Y-%m-%dT%H:%M"),
            "start_hour": local_start.hour,
            "end_hour": local_end.hour,
        },
        "vitals_summary": vitals_summary,
        "vitals_chart": _pulse_chart(*args) if full else [],
        "alerts": alerts,
        "oxygen": oxygen,
        "care_checklist": {
            "medications": med_checklist,
            "care_tasks": task_checklist,
        },
        "symptoms": _symptoms(*args) if full or 'symptoms' in sections else [],
        "compliance_pct": _care_compliance(med_checklist, task_checklist)["overall_pct"],
    }


# ---------------------------------------------------------------------------
# Weekly care summary
# ---------------------------------------------------------------------------

@router.get("/weekly-summary")
async def weekly_summary(
    patient_id: int,
    end_date: str = Query(None, description="End date YYYY-MM-DD, defaults to today"),
    db: Session = Depends(get_db),
):
    tz = resolve_tz_for_patient(db, patient_id)
    tz_name = tz.key

    if end_date:
        try:
            end_d = datetime.strptime(end_date, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format")
    else:
        end_d = datetime.now(tz).date()

    start_d = end_d - timedelta(days=6)
    local_start = datetime.combine(start_d, time.min, tzinfo=tz)
    local_end = datetime.combine(end_d + timedelta(days=1), time.min, tzinfo=tz)
    utc_start = make_utc(local_start).replace(tzinfo=None)
    utc_end = make_utc(local_end).replace(tzinfo=None)

    # --- Vitals sparklines ---
    vitals_result = {}
    # SpO2 + HR from pulse_ox
    for col, key in [("spo2", "spo2"), ("bpm", "heart_rate")]:
        rows = db.execute(text(f"""
            SELECT
                date(timestamp AT TIME ZONE '{tz_name}') AS day,
                MIN({col}) AS lo, AVG({col})::float AS avg, MAX({col}) AS hi
            FROM pulse_ox_data
            WHERE patient_id = :pid
              AND timestamp >= :start AND timestamp < :end
              AND {col} IS NOT NULL AND {col} > 0
            GROUP BY day ORDER BY day
        """), {"pid": patient_id, "start": utc_start, "end": utc_end}).all()

        # Each day carries its own range, not just its mean: a week of 97%
        # averages hides the night that dipped to 55, which is the thing the
        # reader is looking for.
        daily = [
            {"date": str(r.day), "avg": round(r.avg, 1),
             "low": round(float(r.lo), 1) if r.lo is not None else None,
             "high": round(float(r.hi), 1) if r.hi is not None else None}
            for r in rows
        ]
        all_vals = [r.avg for r in rows if r.avg]
        vitals_result[key] = {
            "min": int(min(r.lo for r in rows)) if rows else None,
            "avg": round(sum(all_vals) / len(all_vals), 1) if all_vals else None,
            "max": int(max(r.hi for r in rows)) if rows else None,
            "daily": daily,
        }

    # Respiratory rate from vent_samples
    rr_rows = db.execute(text(f"""
        SELECT
            date(recorded_at AT TIME ZONE '{tz_name}') AS day,
            MIN(value_numeric) AS lo, AVG(value_numeric)::float AS avg, MAX(value_numeric) AS hi
        FROM vent_samples
        WHERE patient_id = :pid
          AND parameter_key = '9408' AND parameter_suffix = '50'
          AND recorded_at >= :start AND recorded_at < :end
          AND value_numeric IS NOT NULL AND value_numeric > 0 AND value_numeric <= 100
        GROUP BY day ORDER BY day
    """), {"pid": patient_id, "start": utc_start, "end": utc_end}).all()

    rr_daily = [
        {"date": str(r.day), "avg": round(r.avg, 1),
         "low": round(float(r.lo), 1) if r.lo is not None else None,
         "high": round(float(r.hi), 1) if r.hi is not None else None}
        for r in rr_rows
    ]
    rr_vals = [r.avg for r in rr_rows if r.avg]
    vitals_result["respiratory_rate"] = {
        "min": round(min(r.lo for r in rr_rows), 1) if rr_rows else None,
        "avg": round(sum(rr_vals) / len(rr_vals), 1) if rr_vals else None,
        "max": round(max(r.hi for r in rr_rows), 1) if rr_rows else None,
        "daily": rr_daily,
    }

    # Temperature + weight from vitals table
    for vtype, vgroup in [("temperature", "body"), ("weight", None)]:
        group_filter = "AND vital_group = :vgroup" if vgroup else ""
        params = {"pid": patient_id, "start": utc_start, "end": utc_end, "vital_type": vtype}
        if vgroup:
            params["vgroup"] = vgroup
        rows = db.execute(text(f"""
            SELECT
                date(timestamp AT TIME ZONE '{tz_name}') AS day,
                MIN(value) AS lo, AVG(value)::float AS avg, MAX(value) AS hi
            FROM vitals
            WHERE patient_id = :pid
              AND vital_type = :vital_type
              AND timestamp >= :start AND timestamp < :end
              AND value IS NOT NULL
              {group_filter}
            GROUP BY day ORDER BY day
        """), params).all()

        daily = [
            {"date": str(r.day), "avg": round(r.avg, 1),
             "low": round(float(r.lo), 1) if r.lo is not None else None,
             "high": round(float(r.hi), 1) if r.hi is not None else None}
            for r in rows
        ]
        vals = [r.avg for r in rows if r.avg]
        vitals_result[vtype] = {
            "min": round(min(r.lo for r in rows), 1) if rows else None,
            "avg": round(sum(vals) / len(vals), 1) if vals else None,
            "max": round(max(r.hi for r in rows), 1) if rows else None,
            "daily": daily,
        }

    # --- Compliance ---
    med_checklist, task_checklist = _care_checklists(db, patient_id, local_start, local_end, sections=None)
    compliance = _care_compliance(med_checklist, task_checklist)

    # --- Nutrition ---
    nutrition_rows = db.execute(text(f"""
        SELECT
            date(consumed_at AT TIME ZONE '{tz_name}') AS day,
            COALESCE(SUM(calories), 0)::float AS calories,
            COALESCE(SUM(CASE WHEN item_type = 'liquid' THEN
                CASE amount_unit
                    WHEN 'ml' THEN amount
                    WHEN 'oz' THEN amount * 29.5735
                    WHEN 'cups' THEN amount * 236.588
                    ELSE 0
                END ELSE 0 END), 0)::float AS fluid_ml,
            COALESCE(SUM(protein_grams), 0)::float AS protein_g
        FROM nutrition_intake
        WHERE patient_id = :pid
          AND consumed_at >= :start AND consumed_at < :end
        GROUP BY day ORDER BY day
    """), {"pid": patient_id, "start": utc_start, "end": utc_end}).all()

    nutrition_daily = [
        {"date": str(r.day), "calories": round(r.calories, 0), "fluid_ml": round(r.fluid_ml, 0), "protein_g": round(r.protein_g, 1)}
        for r in nutrition_rows
    ]

    # Get active nutrition goals
    goal_row = db.execute(text("""
        SELECT calories_target, water_ml_target, protein_grams_target
        FROM nutrition_goals
        WHERE patient_id = :pid AND is_active = true
        ORDER BY effective_date DESC LIMIT 1
    """), {"pid": patient_id}).first()

    nutrition_goals = {}
    if goal_row:
        nutrition_goals = {
            "calories_target": goal_row.calories_target,
            "water_ml_target": goal_row.water_ml_target,
            "protein_grams_target": goal_row.protein_grams_target,
        }

    cal_vals = [r.calories for r in nutrition_rows if r.calories]
    fluid_vals = [r.fluid_ml for r in nutrition_rows if r.fluid_ml]

    # --- Alerts ---
    alert_summary_rows = db.execute(text(f"""
        SELECT
            date(start_time AT TIME ZONE '{tz_name}') AS day,
            COUNT(*) AS cnt,
            -- Unclosed alerts (end_time IS NULL) are counted in cnt but
            -- excluded from the duration: COALESCE(..., NOW()) charged the
            -- day for every minute since the row was opened, which for a
            -- months-old orphan is a wildly inflated total.
            SUM(EXTRACT(EPOCH FROM (end_time - start_time)) / 60)::float AS total_min,
            SUM(CASE WHEN end_time IS NULL THEN 1 ELSE 0 END) AS unclosed,
            SUM(CASE WHEN end_source LIKE 'inferred%' THEN 1 ELSE 0 END) AS inferred,
            SUM(CASE WHEN spo2_alarm_triggered THEN 1 ELSE 0 END) AS spo2_alarms,
            SUM(CASE WHEN hr_alarm_triggered THEN 1 ELSE 0 END) AS hr_alarms,
            SUM(CASE WHEN external_alarm_triggered THEN 1 ELSE 0 END) AS ext_alarms
        FROM monitoring_alerts
        WHERE patient_id = :pid
          AND start_time >= :start AND start_time < :end
        GROUP BY day ORDER BY day
    """), {"pid": patient_id, "start": utc_start, "end": utc_end}).all()

    alert_total = sum(r.cnt for r in alert_summary_rows)
    alert_total_min = sum(r.total_min for r in alert_summary_rows if r.total_min)
    alert_by_type = {
        "spo2_alarm": sum(r.spo2_alarms for r in alert_summary_rows),
        "hr_alarm": sum(r.hr_alarms for r in alert_summary_rows),
        "external": sum(r.ext_alarms for r in alert_summary_rows),
    }
    alert_unclosed = sum(r.unclosed for r in alert_summary_rows)
    alert_inferred = sum(r.inferred for r in alert_summary_rows)
    alert_daily = [{"date": str(r.day), "count": r.cnt} for r in alert_summary_rows]

    # --- Equipment due ---
    end_check_dt = datetime.combine(end_d + timedelta(days=7), time.min)
    equip_rows = db.execute(text("""
        SELECT name, last_changed, useful_days,
               last_changed + CAST(useful_days || ' days' AS interval) AS due_date
        FROM equipment
        WHERE patient_id = :pid
          AND scheduled_replacement = true
          AND useful_days IS NOT NULL AND useful_days > 0
          AND last_changed IS NOT NULL
          AND last_changed + CAST(useful_days || ' days' AS interval) <= :end_check
        ORDER BY due_date
    """), {"pid": patient_id, "end_check": end_check_dt}).all()

    equipment_due = []
    for e in equip_rows:
        due = e.due_date.date() if e.due_date else None
        days_overdue = (end_d - due).days if due and due <= end_d else 0
        equipment_due.append({
            "name": e.name,
            "last_changed": e.last_changed.isoformat() if e.last_changed else None,
            "due_date": due.isoformat() if due else None,
            "days_overdue": max(0, days_overdue),
        })

    # --- Symptoms ---
    symptom_rows = db.execute(text("""
        SELECT symptom_type, severity, timestamp, is_resolved, description
        FROM symptoms
        WHERE patient_id = :pid
          AND (timestamp >= :start AND timestamp < :end
               OR (is_resolved = false AND timestamp < :end))
        ORDER BY timestamp DESC
    """), {"pid": patient_id, "start": utc_start, "end": utc_end}).all()

    new_symptoms = []
    unresolved_count = 0
    resolved_count = 0
    for s in symptom_rows:
        if s.timestamp and s.timestamp >= utc_start:
            new_symptoms.append({
                "symptom_type": s.symptom_type,
                "severity": s.severity,
                "timestamp": s.timestamp.isoformat(),
                "is_resolved": bool(s.is_resolved),
                "description": s.description,
            })
        if not s.is_resolved:
            unresolved_count += 1
        else:
            resolved_count += 1

    return {
        "period": {"start": start_d.isoformat(), "end": end_d.isoformat()},
        "vitals": vitals_result,
        "compliance": compliance,
        "nutrition": {
            "daily": nutrition_daily,
            "goals": nutrition_goals,
            "avg_calories": round(sum(cal_vals) / len(cal_vals), 0) if cal_vals else None,
            "avg_fluid_ml": round(sum(fluid_vals) / len(fluid_vals), 0) if fluid_vals else None,
        },
        "alerts": {
            "total": alert_total,
            "total_duration_minutes": round(alert_total_min, 1),
            "unclosed": alert_unclosed,
            "inferred": alert_inferred,
            "by_type": alert_by_type,
            "daily_counts": alert_daily,
        },
        "equipment_due": equipment_due,
        "symptoms": {
            "new": new_symptoms,
            "unresolved_count": unresolved_count,
            "resolved_count": resolved_count,
        },
    }
