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
"""Match administration logs to scheduled medication occurrences for boards, grace periods and reports."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID

from croniter import CroniterBadCronError, CroniterBadDateError, croniter
from sqlalchemy import TIMESTAMP, case, cast, func

from crud.patients import patient_account_scope
from schemas.medication import Medication
from schemas.medication_log import MedicationLog
from schemas.medication_schedule import MedicationSchedule
from utils.datetime_utils import make_utc

LOG_MATCH_WINDOW = timedelta(hours=4)


def nearest_logged_firing(cron_expression, administered_at):
    """Resolve a legacy scheduled log with no due timestamp to at most one firing."""
    at = make_utc(administered_at)
    before = croniter(cron_expression, at + timedelta(seconds=1)).get_prev(datetime)
    after = croniter(cron_expression, at).get_next(datetime)
    nearest = min((before, after), key=lambda firing: abs(firing - at))
    return nearest if abs(nearest - at) <= LOG_MATCH_WINDOW else None


def medication_local_candidate():
    """Use the same possible legacy firing for export, board, grace and reports.

    A restored row must not acquire the destination DB's timezone, even on a
    second export. Reject nonexistent wall times (spring gaps) by round-tripping
    in the source session. In that case only the original UTC key is possible.
    """
    stored = MedicationLog.scheduled_time
    local = cast(stored, TIMESTAMP(timezone=True))
    return func.coalesce(MedicationLog.source_local_candidate, case(
        (cast(local, TIMESTAMP(timezone=False)) == stored, local),
        else_=func.timezone('UTC', stored),
    ))


def medication_logs_for_window(db, schedules, patient_id, start, end):
    """Group candidate logs by schedule for a half-open UTC occurrence window."""
    if not schedules:
        return {}
    # Migration 001 stores naive UTC. Older medication-board writes could
    # store the database session's local clock instead. Fetch that alternative
    # only as a candidate; it must pass the checks below to receive credit.
    stored = MedicationLog.scheduled_time
    as_db_local = medication_local_candidate()
    logs = db.query(MedicationLog, as_db_local).filter(
        MedicationLog.patient_id == patient_id,
        MedicationLog.schedule_id.in_([s.id for s in schedules]),
        ((stored >= start.replace(tzinfo=None)) & (stored < end.replace(tzinfo=None)))
        | ((as_db_local >= start) & (as_db_local < end))
        | (stored.is_(None) & (MedicationLog.administered_at >= start - LOG_MATCH_WINDOW)
           & (MedicationLog.administered_at < end + LOG_MATCH_WINDOW)),
    ).order_by(MedicationLog.id)
    by_schedule = {}
    for log, local_candidate in logs:
        by_schedule.setdefault(log.schedule_id, []).append((log, local_candidate))
    return by_schedule


def _legacy_board_firing(schedule, log, stored, local_candidate):
    """Recover a local-clock board entry only when its firing is unambiguous."""
    candidate = make_utc(local_candidate)
    if candidate == stored or not log.is_scheduled or schedule.recurrence_since > log.created_at:
        return None
    # Take Now saved the same instant in both fields. Skip saved the scheduled
    # instant as the actual time. Other workflows cannot establish this origin.
    skipped = log.dose_amount == 0 and log.notes == 'Skipped'
    taken = log.dose_amount > 0 and log.notes == '' and log.created_at == log.administered_at
    if not (taken or skipped) or stored.second or stored.microsecond:
        return None
    cron = schedule.cron_expression
    if croniter.match(cron, stored) or not croniter.match(cron, candidate):
        return None
    actual = make_utc(log.administered_at)
    if skipped:
        return candidate if candidate == actual else None

    # The original session timezone wasn't saved. Across all possible UTC
    # offsets, only credit the candidate if no other firing fits the recorded
    # early/late flags. A valid explicit UTC key always takes precedence.
    window_start = stored - timedelta(hours=14)
    window_end = stored + timedelta(hours=12)
    matches = []
    for firing in croniter(cron, window_start - timedelta(minutes=1)).all_next(datetime):
        if firing > window_end:
            break
        delay = actual - firing
        if ((delay < -timedelta(minutes=15)) == log.administered_early
                and (delay > timedelta(minutes=15)) == log.administered_late):
            matches.append(firing)
            if len(matches) > 1:
                return None
    return candidate if matches == [candidate] else None


def _matched_firings(schedule, logs, *, explicit_only=False):
    """Keep all equally strong observations for each scheduled UTC firing."""
    # Five-field prescriptions have historically accepted any timestamp in
    # the firing minute. Extended cron expressions have a seconds field.
    minute_since = schedule.recurrence_since if len(schedule.cron_expression.split()) == 5 else None
    explicit, recovered, inferred = [], {}, {}
    prior_dues = set()
    for log, local_candidate in logs:
        if log.medication_id != schedule.medication_id:
            continue
        if log.scheduled_time is None:
            if explicit_only:
                continue
            firing = nearest_logged_firing(schedule.cron_expression, log.administered_at)
            if firing is not None:
                inferred.setdefault(firing, []).append(log)
            continue
        stored = make_utc(log.scheduled_time)
        firing = None if explicit_only else _legacy_board_firing(schedule, log, stored, local_candidate)
        if firing is not None:
            recovered.setdefault(firing, []).append(log)
            continue
        due = stored.replace(microsecond=0)
        explicit.append((due, log))
        # Keep the second for every correction if the firing or any entry
        # for it (including an early one) predates the current recurrence.
        if minute_since is not None and (due < minute_since or log.created_at < minute_since):
            prior_dues.add(due)

    # Replay in source ID order so interleaved minute aliases stay ordered.
    exact = {}
    for due, log in explicit:
        if minute_since is not None and due not in prior_dues:
            due = due.replace(second=0)
        exact.setdefault(due, []).append(log)
    # An inferred time must not override a recorded one. Exact UTC keys still
    # take priority over recovered database-local times.
    return {**inferred, **recovered}, exact


def medication_logs_by_firing(schedule, logs):
    """The actionable board and grace checks still need one log per firing."""
    fallback, exact = _matched_firings(schedule, logs)
    selected = {due: group[0] for due, group in fallback.items()}
    selected.update({due: group[-1] for due, group in exact.items()})
    return selected


@dataclass(frozen=True)
class _DetachedSchedule:
    """Only the deletion key and medication identify a former slot, not its timing."""
    key: UUID
    medication_id: int
    cron_expression: str = field(compare=False)
    recurrence_since: datetime = field(compare=False)

    @classmethod
    def from_log(cls, log):
        saved = log.detached_schedule
        if log.schedule_id is not None or not isinstance(saved, dict) or saved.get("matched") is not True:
            return None
        if not all(isinstance(saved.get(k), str) for k in ("key", "cron_expression", "updated_at")):
            return None
        try:
            key = UUID(saved["key"])
            updated_at = datetime.fromisoformat(saved["updated_at"])
        except ValueError:
            return None
        if updated_at.tzinfo is None:
            return None
        return cls(key, log.medication_id, saved["cron_expression"], updated_at)


def medication_report_history(db, patient_id, start, end):
    """Yield (UTC due time, matching logs, name), including retired schedules."""
    stored = MedicationLog.scheduled_time
    as_db_local = medication_local_candidate()
    rows = (db.query(MedicationLog, MedicationSchedule, Medication.name, as_db_local)
            .select_from(MedicationLog).join(MedicationLog.medication).outerjoin(MedicationLog.schedule)
            .filter(
                MedicationLog.patient_id == patient_id, MedicationLog.voided_at.is_(None),
                patient_account_scope(db, Medication, patient_id),
                (Medication.patient_id == patient_id) | Medication.patient_id.is_(None),
                (MedicationSchedule.patient_id == patient_id) | MedicationSchedule.patient_id.is_(None),
                ((stored >= start.replace(tzinfo=None)) & (stored < end.replace(tzinfo=None)))
                | ((as_db_local >= start) & (as_db_local < end))
                | (stored.is_(None)
                   & (MedicationLog.schedule_id.isnot(None) | MedicationLog.detached_schedule.isnot(None))
                   & (MedicationLog.administered_at >= start - LOG_MATCH_WINDOW)
                   & (MedicationLog.administered_at < end + LOG_MATCH_WINDOW)),
            ).order_by(MedicationLog.id))
    by_schedule = {}
    for log, schedule, name, local_candidate in rows:
        if log.detached_schedule is not None:
            schedule = _DetachedSchedule.from_log(log)
            if schedule is None:
                continue
        elif schedule is None:
            # Pre-upgrade orphans have no matching evidence. Keep only their
            # explicitly scheduled UTC times; never infer one for a PRN dose.
            if log.schedule_id is not None or not log.is_scheduled or log.scheduled_time is None:
                continue
            due = make_utc(log.scheduled_time)
            if start <= due < end:
                yield due, [log], name
            continue
        by_schedule.setdefault((schedule, name), []).append((log, local_candidate))

    # Match the medication ID and resolve legacy local-clock writes *before*
    # applying report boundaries. A raw timestamp can be in a different day.
    for (schedule, name), candidates in by_schedule.items():
        try:
            fallback, exact = _matched_firings(schedule, candidates)
        except (CroniterBadCronError, CroniterBadDateError):
            # A broken historical recurrence cannot justify inferring or
            # shifting times, but does not invalidate explicit UTC entries.
            fallback, exact = _matched_firings(schedule, candidates, explicit_only=True)
        for due, group in {**fallback, **exact}.items():
            if start <= due < end:
                yield due, group, name
