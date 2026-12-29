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
"""Wave 4 — reports: day-over-day / overnight / weekly-summary contract,
the vital_type + aggregation allowlists (400), date parsing (400), and the
require_read_access gate."""
from datetime import datetime, timedelta, timezone
from io import BytesIO

import pytest
from pypdf import PdfReader


def test_day_over_day_ok(admin_client, patient):
    resp = admin_client.get("/api/reports/day-over-day", params={
        "patient_id": patient.id, "vital_type": "heart_rate",
        "dates": "2026-06-01", "aggregation": "hour",
    })
    assert resp.status_code == 200, resp.text


def test_day_over_day_rejects_bad_vital_type(admin_client, patient):
    resp = admin_client.get("/api/reports/day-over-day", params={
        "patient_id": patient.id, "vital_type": "telepathy", "dates": "2026-06-01",
    })
    assert resp.status_code == 400


def test_day_over_day_rejects_bad_aggregation(admin_client, patient):
    resp = admin_client.get("/api/reports/day-over-day", params={
        "patient_id": patient.id, "vital_type": "heart_rate",
        "dates": "2026-06-01", "aggregation": "decade",
    })
    assert resp.status_code == 400


def test_overnight_ok(admin_client, patient):
    resp = admin_client.get("/api/reports/overnight", params={
        "patient_id": patient.id, "report_date": "2026-06-01",
    })
    assert resp.status_code == 200, resp.text


_CARE_TIME = datetime(2026, 6, 2, 3, tzinfo=timezone.utc)


def _checklist_pdf(client, patient, start, end, section):
    pdf = client.post("/api/reports/builder/pdf", json={
        "patient_id": patient.id, "start": start, "end": end,
        "sections": [section], "presentation": "tables",
    })
    assert pdf.status_code == 200, pdf.text
    pages = PdfReader(BytesIO(pdf.content)).pages
    return " ".join(" ".join(page.extract_text().split()) for page in pages)


def _care_reports(client, patient, section="care_tasks"):
    overnight = client.get("/api/reports/overnight", params={
        "patient_id": patient.id, "report_date": "2026-06-01",
    })
    assert overnight.status_code == 200, overnight.text
    return overnight.json(), _checklist_pdf(client, patient, "2026-06-01T20:00", "2026-06-02T08:00", section)


def _weekly_compliance(client, patient):
    response = client.get("/api/reports/weekly-summary", params={
        "patient_id": patient.id, "end_date": "2026-06-07",
    })
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["period"] == {"start": "2026-06-01", "end": "2026-06-07"}
    return data["compliance"]


def _task(name, **kwargs):
    from schemas.care_task import CareTask

    return CareTask(name=name, created_at=_CARE_TIME, updated_at=_CARE_TIME, **kwargs)


@pytest.fixture
def other_household(db_session):
    from models.users import Account

    household = Account(name="Other household", slug="other-checklist", password_hash="!")
    db_session.add(household)
    db_session.flush()
    return household


@pytest.fixture(params=[
    ('day-over-day', {'vital_type': 'heart_rate', 'dates': '2026-06-01'}),
    ('overnight', {'report_date': '2026-06-01'}),
    ('weekly-summary', {'end_date': '2026-06-07'}),
])
def read_report(request):
    endpoint, params = request.param
    return lambda client, profile: client.get(f'/api/reports/{endpoint}', params={
        'patient_id': profile.id, **params,
    })


def test_report_requires_current_profile_grant(db_session, limited_client, limited_user, patient, read_report):
    from crud.patients import create_patient
    from schemas.patient import AccessLevel, PatientAccess

    sibling = create_patient(db_session, dict(first_name='Second', last_name='Profile', account_id=patient.account_id))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    grant = PatientAccess(user_id=limited_user.id, patient_id=patient.id, access_level=AccessLevel.VIEWER,
                          granted_at=now - timedelta(days=2), expires_at=now + timedelta(days=1))
    db_session.add(grant)
    db_session.commit()
    allowed = read_report(limited_client, patient)
    assert allowed.status_code == 200
    denied = read_report(limited_client, sibling)
    assert denied.status_code == 404
    assert allowed.headers['cache-control'] == 'no-store'
    grant.expires_at = now - timedelta(days=1)
    db_session.commit()
    expired = read_report(limited_client, patient)
    assert expired.status_code == 404 and expired.json() == denied.json()
    grant.expires_at = None
    grant.is_active = False
    db_session.commit()
    revoked = read_report(limited_client, patient)
    assert revoked.status_code == 404 and revoked.json() == denied.json()


def test_report_admin_scope(db_session, admin_client, patient, other_household, read_report):
    from crud.patients import create_patient

    foreign = create_patient(db_session, dict(first_name='Outside', last_name='Profile', account_id=other_household.id))
    assert read_report(admin_client, patient).status_code == 200
    assert read_report(admin_client, foreign).status_code == 404
    patient.is_active = False
    db_session.commit()
    assert read_report(admin_client, patient).status_code == 404


def test_care_reports_filter_legacy_ad_hoc_task_ownership(db_session, admin_client, patient, other_household):
    from crud.patients import create_patient
    from schemas.care_task_log import CareTaskLog

    sibling = create_patient(db_session, dict(first_name="Other", last_name="Profile", account_id=patient.account_id))
    # Legacy rows can name the selected patient on the log but a different owner on the task.
    tasks = [
        _task("Private sibling task", patient_id=sibling.id, account_id=patient.account_id),
        _task("Private household task", account_id=other_household.id),
        _task("Household task", account_id=patient.account_id, active=False),
        _task("Global task"),
    ]
    for i, task in enumerate(tasks):
        db_session.add(CareTaskLog(care_task=task, patient_id=patient.id, created_at=_CARE_TIME,
                                   completed_at=_CARE_TIME + timedelta(minutes=i)))
    db_session.commit()

    data, pdf = _care_reports(admin_client, patient)
    assert [item["name"] for item in data["care_checklist"]["care_tasks"]] == ["Household task", "Global task"]
    assert "Private sibling task" not in pdf and "Private household task" not in pdf
    assert "Household task" in pdf and "Global task" in pdf and "2 completed" in pdf


def test_ad_hoc_writes_cannot_cross_report_profiles(db_session, admin_client, patient, other_household):
    from crud.patients import create_patient
    from schemas.care_task_log import CareTaskLog

    sibling = create_patient(db_session, dict(first_name="Other", last_name="Profile", account_id=patient.account_id))
    foreign = create_patient(db_session, dict(first_name="Outside", last_name="Profile", account_id=other_household.id))
    owned = _task("Profile task", patient_id=patient.id)
    outside = _task("Outside household", account_id=other_household.id)
    shared = _task("Shared check")
    db_session.add_all([owned, outside, shared])
    db_session.commit()

    def record(task, **kwargs):
        return admin_client.post(f"/api/care-tasks/{task.id}/complete", json={
            "completed_at": _CARE_TIME.isoformat(), **kwargs,
        })

    for task, target in [(owned, sibling), (outside, patient), (shared, foreign)]:
        response = record(task, patient_id=target.id)
        assert response.status_code == 404 and task.name not in response.text
    assert db_session.query(CareTaskLog).count() == 0

    # Older clients may omit the profile for a task with a known owner.
    assert record(owned).status_code == 200
    assert record(shared, patient_id=sibling.id).status_code == 200
    data, pdf = _care_reports(admin_client, patient)
    assert [item["name"] for item in data["care_checklist"]["care_tasks"]] == [owned.name]
    assert owned.name in pdf and shared.name not in pdf


def test_care_reports_ignore_mismatched_scheduled_logs(db_session, admin_client, patient, other_household):
    from crud.patients import create_patient
    from schemas.care_task_log import CareTaskLog
    from schemas.care_task_schedule import CareTaskSchedule

    sibling = create_patient(db_session, dict(first_name="Other", last_name="Profile", account_id=patient.account_id))
    current = _task("Current task", patient_id=patient.id)
    outside = _task("Sibling task", patient_id=sibling.id)
    foreign = _task("Other household task", account_id=other_household.id)
    shared = _task("Shared task", account_id=patient.account_id)
    retired = _task("Retired task", patient_id=patient.id, active=False)

    def schedule(task, profile):
        return CareTaskSchedule(care_task=task, patient_id=profile.id, cron_expression="0 3,4 2 6 *",
                                created_at=_CARE_TIME, updated_at=_CARE_TIME)

    ours = schedule(current, patient)
    historical = schedule(retired, patient)
    for task, slot, hour, status in [
        # Neither a completion nor a skip for the wrong task clears a valid firing.
        (outside, ours, 3, "completed"), (outside, ours, 4, "skipped"),
        # Historical rows must agree on schedule owner, task owner and task ID.
        (shared, schedule(shared, sibling), 5, "completed"),
        (retired, historical, 6, "completed"),
        (outside, schedule(outside, patient), 7, "completed"),
        (foreign, schedule(foreign, patient), 8, "completed"),
        (shared, historical, 9, "skipped"),
    ]:
        at = _CARE_TIME.replace(hour=hour)
        db_session.add(CareTaskLog(care_task=task, patient_id=patient.id, schedule=slot, is_scheduled=True,
                                   scheduled_time=at.replace(tzinfo=None), completed_at=at, created_at=at, status=status))
    undone = _CARE_TIME.replace(hour=10)
    db_session.add(CareTaskLog(care_task=retired, patient_id=patient.id, schedule=historical, is_scheduled=True,
                               scheduled_time=undone.replace(tzinfo=None), completed_at=undone, created_at=undone,
                               voided_at=undone))
    db_session.commit()

    data, pdf = _care_reports(admin_client, patient)
    assert [(i["name"], i["status"]) for i in data["care_checklist"]["care_tasks"]] == [
        ("Current task", "missed"), ("Current task", "missed"), ("Retired task", "completed"),
    ]
    assert "Sibling task" not in pdf and "Shared task" not in pdf
    assert "2 missed" in pdf and "1 completed" in pdf and "Retired task" in pdf
    weekly = _weekly_compliance(admin_client, patient)
    assert weekly["care_tasks"] == {"total_scheduled": 3, "completed": 1, "skipped": 0, "missed": 2}
    assert weekly["overall_pct"] == 33.3


@pytest.mark.parametrize('section', ['care_tasks', 'medications'])
@pytest.mark.parametrize('skips', [(True, False), (False, True)])
def test_conflicting_entries_need_review_until_undone(db_session, admin_client, patient, section, skips):
    from crud.medications import delete_medication_schedule
    from crud.scheduling import delete_care_task_schedule
    from schemas.care_task_log import CareTaskLog
    from schemas.care_task_schedule import CareTaskSchedule
    from schemas.medication import Medication
    from schemas.medication_log import MedicationLog
    from schemas.medication_schedule import MedicationSchedule

    med = section == 'medications'
    stamps = dict(patient_id=patient.id, created_at=_CARE_TIME, updated_at=_CARE_TIME)
    if med:
        item = Medication(name='Night dose', quantity=10, **stamps)
        slot = MedicationSchedule(medication=item, cron_expression='0 3 2 6 *', **stamps)
        delete = delete_medication_schedule
        actual = 'administered_at'
    else:
        item = _task('Night task', patient_id=patient.id)
        slot = CareTaskSchedule(care_task=item, cron_expression='0 3 2 6 *', **stamps)
        delete = delete_care_task_schedule
        actual = 'completed_at'
    logs = []
    for index, skip in enumerate(skips):
        at = _CARE_TIME + timedelta(minutes=index)
        fields = dict(patient_id=patient.id, schedule=slot, is_scheduled=True, created_at=at,
                      scheduled_time=_CARE_TIME.replace(tzinfo=None))
        if med:
            log = MedicationLog(medication=item, administered_at=at, dose_amount=0 if skip else 1, **fields)
        else:
            log = CareTaskLog(care_task=item, completed_at=at, status='skipped' if skip else 'completed', **fields)
        db_session.add(log)
        db_session.flush()
        logs.append(log)
    db_session.commit()

    def check():
        data, pdf = _care_reports(admin_client, patient, section)
        assert data['care_checklist'][section] == [{
            'name': item.name, 'scheduled_time': '11:00 PM', 'status': 'needs_review', actual: None,
        }]
        assert data['compliance_pct'] is None
        assert '1 needs review' in pdf and 'Needs review —' in pdf and pdf.count(item.name) == 1
        weekly = _weekly_compliance(admin_client, patient)
        assert weekly['overall_pct'] is None
        counts = weekly[section]
        assert counts['total_scheduled'] == counts['needs_review'] == 1
        assert not any(value for key, value in counts.items() if key not in ('total_scheduled', 'needs_review'))

    check()
    slot.active = False
    db_session.commit()
    check()
    assert delete(db_session, slot.id)
    check()
    for log in logs:
        db_session.refresh(log)
        assert not log.voided_at and log.scheduled_time == _CARE_TIME.replace(tzinfo=None)
    if med:
        assert item.quantity == 10 and [log.dose_amount for log in logs] == [int(not skip) for skip in skips]
    logs[-1].voided_at = _CARE_TIME + timedelta(minutes=5)
    db_session.commit()
    data, pdf = _care_reports(admin_client, patient, section)
    remaining, = data['care_checklist'][section]
    assert remaining['status'] == ('skipped' if skips[0] else 'on_time' if med else 'completed')
    assert remaining[actual] == '11:00 PM' and 'needs review' not in pdf.lower()


@pytest.mark.parametrize('section', ['care_tasks', 'medications'])
def test_distinct_firings_in_one_minute(db_session, admin_client, patient, section):
    from crud.backup import export_patient_to_targz, restore_patient_from_targz
    from crud.medications import delete_medication_schedule
    from crud.scheduling import care_task_occurrence_log, delete_care_task_schedule, get_scheduled_care_tasks_for_date
    from schemas.care_task_schedule import CareTaskSchedule
    from schemas.medication import Medication
    from schemas.medication_schedule import MedicationSchedule
    from schemas.patient import Patient

    med = section == 'medications'
    if med:
        item = Medication(name='Night dose', quantity=10, patient_id=patient.id,
                          created_at=_CARE_TIME, updated_at=_CARE_TIME)
        add_path, complete_path = 'schedule', 'medication'
        delete = delete_medication_schedule
        done, label = 'on_time', 'administered'
    else:
        item = _task('Night task', patient_id=patient.id)
        add_path, complete_path = 'care-task-schedule', 'care-task'
        delete = delete_care_task_schedule
        done = label = 'completed'
    db_session.add(item)
    db_session.commit()
    response = admin_client.post(f'/api/add/{add_path}/{item.id}', json={
        'patient_id': patient.id, 'cron_expression': '0 3 2 6 * 0,30', 'description': 'Two firings',
        **({'dose_amount': 1} if med else {}),
    })
    assert response.status_code == 200, response.text
    slot = response.json()['id']

    def record(second, skip):
        due = _CARE_TIME.replace(second=second).isoformat()
        response = admin_client.post(f'/api/schedule/complete/{complete_path}', json={
            'patient_id': patient.id, 'schedule_id': slot, 'scheduled_time': due, 'completed_at': due,
            **({'dose_amount': 0 if skip else 1} if med else {'skipped': skip}),
        })
        assert response.status_code == 200, response.text

    def check_reports(profile):
        data, pdf = _care_reports(admin_client, profile, section)
        assert [(r['scheduled_time'], r['status']) for r in data['care_checklist'][section]] == [
            ('11:00 PM', done), ('11:00:30 PM', 'skipped'),
        ]
        assert '11:00:30 PM' in pdf and '1 skipped' in pdf and 'needs review' not in pdf.lower()
        counts = _weekly_compliance(admin_client, profile)[section]
        assert counts['total_scheduled'] == 2 and counts[label] == counts['skipped'] == 1
        assert not counts['missed'] and not counts.get('needs_review')

    record(0, False)
    record(30, True)
    check_reports(patient)
    board = admin_client.get('/api/schedule/daily', params={'patient_id': patient.id, 'target_date': '2026-06-01'})
    rows = [r for r in board.json()[section] if r['schedule_id'] == slot]
    assert [datetime.fromisoformat(r['scheduled_time']).second for r in rows] == [0, 30]
    assert all(r['completed'] for r in rows) and rows[0]['log_id'] != rows[1]['log_id']
    if not med:
        occurrences = get_scheduled_care_tasks_for_date(db_session, _CARE_TIME.date(), patient.id)
        assert [care_task_occurrence_log(db_session, o).id for o in occurrences] == [r['log_id'] for r in rows]
    # A later change to minute-only timing must not merge explicit history.
    schedule = db_session.get(MedicationSchedule if med else CareTaskSchedule, slot)
    schedule.cron_expression = '0 3 2 6 *'
    schedule.active = False
    db_session.commit()
    check_reports(patient)
    assert delete(db_session, slot)
    check_reports(patient)
    archive, _ = export_patient_to_targz(db_session, patient.id, patient.account_id)
    restored = restore_patient_from_targz(db_session, archive, patient.account_id)
    check_reports(db_session.get(Patient, restored['new_patient_id']))
    if med:
        db_session.refresh(item)
        assert item.quantity == 9


@pytest.mark.parametrize('edit_minutes', [1, -1], ids=['past-due', 'entered-early'])
def test_medication_firing_across_cron_edit(db_session, admin_client, patient, edit_minutes):
    from crud.medications import delete_medication_schedule
    from schemas.medication import Medication
    from schemas.medication_log import MedicationLog
    from schemas.medication_schedule import MedicationSchedule

    start = _CARE_TIME - timedelta(hours=1)
    due = _CARE_TIME.replace(second=30)
    edit = _CARE_TIME + timedelta(minutes=edit_minutes)
    med = Medication(name='Night dose', quantity=10, patient_id=patient.id, created_at=start, updated_at=start)
    # Persist the state after changing from :00 and :30 to just :00.
    slot = MedicationSchedule(medication=med, patient_id=patient.id, cron_expression='0 3 2 6 *',
                              created_at=start, updated_at=edit, cron_updated_at=edit)
    fields = dict(medication=med, schedule=slot, patient_id=patient.id, is_scheduled=True,
                  scheduled_time=due.replace(tzinfo=None))
    before = due if due < edit else edit - timedelta(minutes=1)
    after = _CARE_TIME + timedelta(minutes=2)
    skip = MedicationLog(**fields, dose_amount=0, created_at=before, administered_at=before)
    given = MedicationLog(**fields, dose_amount=1, created_at=after, administered_at=after)
    # A restore can assign the earlier observation the higher ID.
    db_session.add_all([given, skip])
    db_session.commit()

    data, pdf = _care_reports(admin_client, patient, 'medications')
    rows = data['care_checklist']['medications']
    assert [(r['scheduled_time'], r['status']) for r in rows] == [
        ('11:00 PM', 'missed'), ('11:00:30 PM', 'needs_review'),
    ]
    assert rows[1]['administered_at'] is None and '1 needs review' in pdf
    board = admin_client.get('/api/schedule/daily', params={'patient_id': patient.id, 'target_date': '2026-06-01'})
    assert board.status_code == 200
    firing, = [r for r in board.json()['medications'] if r['schedule_id'] == slot.id]
    assert not firing['completed'] and firing['log_id'] is None

    assert delete_medication_schedule(db_session, slot.id)
    detached, _ = _care_reports(admin_client, patient, 'medications')
    assert detached['care_checklist']['medications'] == [rows[1]]
    assert detached['compliance_pct'] is None
    if due < edit:
        # With the skip undone, the due time alone still predates the edit.
        skip.voided_at = after + timedelta(minutes=1)
        db_session.commit()
        corrected, _ = _care_reports(admin_client, patient, 'medications')
        remaining, = corrected['care_checklist']['medications']
        assert (remaining['scheduled_time'], remaining['status']) == ('11:00:30 PM', 'on_time')


def test_medication_firing_across_cron_edit_keeps_minute_alias_order():
    from crud.medication_occurrences import medication_logs_by_firing
    from schemas.medication_log import MedicationLog
    from schemas.medication_schedule import MedicationSchedule

    slot = MedicationSchedule(medication_id=1, cron_expression='0 3 2 6 *', updated_at=_CARE_TIME)
    half = _CARE_TIME.replace(second=30)
    # A mismatched historical row cannot establish precision for this medication.
    logs = [
        (MedicationLog(id=i, medication_id=med_id, scheduled_time=due.replace(tzinfo=None), created_at=at), due)
        for i, med_id, due, at in [
            (1, 2, half, _CARE_TIME - timedelta(minutes=1)),
            (2, 1, half, half), (3, 1, _CARE_TIME, _CARE_TIME), (4, 1, half, half),
        ]
    ]
    assert medication_logs_by_firing(slot, logs) == {_CARE_TIME: logs[-1][0]}


def test_care_reports_keep_distinct_ad_hoc_logs_in_one_minute(db_session, admin_client, patient):
    from schemas.care_task_log import CareTaskLog

    repeat = _task("Reposition", patient_id=patient.id)
    for task in (repeat, _task("Check filter"), repeat):
        db_session.add(CareTaskLog(care_task=task, patient_id=patient.id, created_at=_CARE_TIME,
                                   completed_at=_CARE_TIME))
    # A deleted schedule also leaves a null schedule_id. Its one log can be
    # returned by both the day loader and the historical scheduled-log query.
    db_session.add(CareTaskLog(care_task=_task("Former schedule"), patient_id=patient.id,
                               status="skipped", is_scheduled=True, scheduled_time=_CARE_TIME.replace(tzinfo=None),
                               created_at=_CARE_TIME, completed_at=_CARE_TIME + timedelta(minutes=5)))
    db_session.commit()

    data, pdf = _care_reports(admin_client, patient)
    assert sorted(item["name"] for item in data["care_checklist"]["care_tasks"]) == [
        "Check filter", "Former schedule", "Reposition", "Reposition",
    ]
    former = next(item for item in data["care_checklist"]["care_tasks"] if item["name"] == "Former schedule")
    assert (former["status"], former["scheduled_time"], former["completed_at"]) == ("skipped", "11:00 PM", "11:05 PM")
    assert "3 completed" in pdf and "1 skipped" in pdf and pdf.count("Reposition") == 2
    assert "Check filter" in pdf and pdf.count("Former schedule") == 1
    weekly = _weekly_compliance(admin_client, patient)
    assert weekly["care_tasks"] == {"total_scheduled": 4, "completed": 3, "skipped": 1, "missed": 0}
    assert weekly["overall_pct"] == 100.0


def test_deleted_schedule_skip_only_counts_in_its_due_window(db_session, admin_client, patient):
    from crud.scheduling import delete_care_task_schedule
    from schemas.care_task_log import CareTaskLog
    from schemas.care_task_schedule import CareTaskSchedule

    # Sunday 23:55 in New York, skipped Monday 00:05, then schedule removed.
    due = datetime(2026, 6, 8, 3, 55, tzinfo=timezone.utc)
    logged = due + timedelta(minutes=10)
    task = _task("Bedtime check", patient_id=patient.id)
    slot = CareTaskSchedule(care_task=task, patient_id=patient.id, cron_expression="55 3 8 6 *",
                            created_at=_CARE_TIME, updated_at=_CARE_TIME)
    log = CareTaskLog(care_task=task, schedule=slot, patient_id=patient.id, is_scheduled=True,
                      scheduled_time=due.replace(tzinfo=None), status="skipped", completed_at=logged, created_at=logged)
    db_session.add(log)
    db_session.commit()
    assert delete_care_task_schedule(db_session, slot.id)
    db_session.refresh(log)
    assert log.schedule_id is None and log.scheduled_time is not None

    assert _weekly_compliance(admin_client, patient)["care_tasks"] == {
        "total_scheduled": 1, "completed": 0, "skipped": 1, "missed": 0,
    }
    following = admin_client.get("/api/reports/weekly-summary", params={
        "patient_id": patient.id, "end_date": "2026-06-14",
    })
    assert following.status_code == 200
    assert following.json()["compliance"]["care_tasks"]["total_scheduled"] == 0
    before = _checklist_pdf(admin_client, patient, "2026-06-07T20:00", "2026-06-08T00:00", "care_tasks")
    after = _checklist_pdf(admin_client, patient, "2026-06-08T00:00", "2026-06-08T08:00", "care_tasks")
    assert "1 skipped" in before and before.count("Bedtime check") == 1
    assert "none scheduled" in after and "Bedtime check" not in after


def test_deleting_task_schedule_does_not_validate_mismatched_logs(db_session, admin_client, patient):
    from crud.patients import create_patient
    from crud.scheduling import delete_care_task_schedule
    from schemas.care_task_log import CareTaskLog
    from schemas.care_task_schedule import CareTaskSchedule

    sibling = create_patient(db_session, dict(first_name="Another", last_name="Profile", account_id=patient.account_id))
    shared = _task("Shared check", account_id=patient.account_id)
    wrong = _task("Unrelated check", patient_id=patient.id)
    for owner, item in [(sibling.id, shared), (patient.id, wrong), (None, shared)]:
        slot = CareTaskSchedule(care_task=shared, patient_id=owner, cron_expression="0 3 2 6 *",
                                created_at=_CARE_TIME, updated_at=_CARE_TIME)
        log = CareTaskLog(care_task=item, patient_id=patient.id, schedule=slot, is_scheduled=True,
                          scheduled_time=_CARE_TIME.replace(tzinfo=None), completed_at=_CARE_TIME,
                          status="skipped", created_at=_CARE_TIME)
        db_session.add(log)
        db_session.commit()
        assert delete_care_task_schedule(db_session, slot.id)
        db_session.refresh(log)
        assert log.schedule_id is None and log.is_scheduled and log.status == "skipped"

    data, pdf = _care_reports(admin_client, patient)
    assert [(i["name"], i["status"]) for i in data["care_checklist"]["care_tasks"]] == [("Shared check", "skipped")]
    assert "1 skipped" in pdf and "Unrelated check" not in pdf
    assert _weekly_compliance(admin_client, patient)["care_tasks"]["total_scheduled"] == 1


@pytest.mark.parametrize("mixed, expected_pct", [(False, None), (True, 50.0)])
def test_calendar_coverage_is_not_a_care_completion(db_session, admin_client, patient, mixed, expected_pct):
    from models.calendar_coverage import CalendarCoverage
    from schemas.care_task_log import CareTaskLog
    from schemas.care_task_schedule import CareTaskSchedule

    task = _task("Equipment check", patient_id=patient.id)
    schedule = CareTaskSchedule(care_task=task, patient_id=patient.id, created_at=_CARE_TIME,
                                updated_at=_CARE_TIME, cron_expression="0 3,4,5,6 2 6 *" if mixed else "0 3 2 6 *")
    db_session.add(schedule)
    db_session.flush()
    # A real log wins over calendar coverage at the same firing.
    for hour in ([3, 4] if mixed else [3]):
        db_session.add(CalendarCoverage(patient_id=patient.id, care_task_schedule_id=schedule.id,
                                        scheduled_time=_CARE_TIME.replace(hour=hour), recorded_at=_CARE_TIME,
                                        title="Confidential appointment"))
    if mixed:
        for hour, status in [(4, "completed"), (5, "skipped")]:
            at = _CARE_TIME.replace(hour=hour)
            db_session.add(CareTaskLog(care_task=task, patient_id=patient.id, schedule=schedule,
                                       scheduled_time=at.replace(tzinfo=None), is_scheduled=True,
                                       completed_at=at, created_at=at, status=status))
    db_session.commit()

    data, pdf = _care_reports(admin_client, patient)
    items = data["care_checklist"]["care_tasks"]
    expected = ["covered", "completed", "skipped", "missed"] if mixed else ["covered"]
    assert [item["status"] for item in items] == expected
    assert items[0]["completed_at"] is None
    assert data["compliance_pct"] == expected_pct
    assert "1 covered" in pdf and "Covered —" in pdf
    assert "Confidential appointment" not in pdf
    assert ("1 completed" in pdf) == mixed
    weekly = _weekly_compliance(admin_client, patient)
    assert weekly["overall_pct"] == expected_pct
    assert weekly["care_tasks"] == (
        {"total_scheduled": 3, "completed": 1, "skipped": 1, "missed": 1} if mixed else
        {"total_scheduled": 0, "completed": 0, "skipped": 0, "missed": 0}
    )


def test_overnight_reports_sensor_coverage(admin_client, db_session, patient):
    """The overnight header says how much of the window the sensor actually
    covered. It is derived from the sample count at the same ~4s cadence the
    time-below-90 figure already assumes, and capped at the window itself."""
    from datetime import datetime, timedelta, timezone
    from schemas.pulse_ox_data import PulseOxData

    # 3 AM UTC on the 2nd sits inside the 8 PM–8 AM window whether the account
    # keeps UTC or a US timezone, so the count is the same either way.
    start = datetime(2026, 6, 2, 3, 0, tzinfo=timezone.utc)
    db_session.add_all([
        PulseOxData(patient_id=patient.id, timestamp=start + timedelta(seconds=i * 4),
                    spo2=97, bpm=90, pa=2.0, created_at=start)
        for i in range(150)  # 150 samples × 4s = 10 minutes of wall clock
    ])
    db_session.commit()

    resp = admin_client.get("/api/reports/overnight", params={
        "patient_id": patient.id, "report_date": "2026-06-01",
    })
    assert resp.status_code == 200, resp.text
    vs = resp.json()["vitals_summary"]
    assert vs["sample_count"] == 150
    assert vs["coverage_minutes"] == 10.0        # ten minutes hold a reading
    assert vs["window_minutes"] == 720.0        # 8 PM -> 8 AM
    assert vs["coverage_minutes"] <= vs["window_minutes"]


def test_overnight_rejects_bad_date(admin_client, patient):
    resp = admin_client.get("/api/reports/overnight", params={
        "patient_id": patient.id, "report_date": "not-a-date",
    })
    assert resp.status_code == 400


def test_weekly_summary_ok(admin_client, patient):
    resp = admin_client.get("/api/reports/weekly-summary", params={"patient_id": patient.id})
    assert resp.status_code == 200, resp.text


def test_direct_medication_entry_cannot_cross_household(db_session, admin_client, patient, other_household):
    from crud.patients import create_patient
    from schemas.medication import Medication
    from schemas.medication_log import MedicationLog

    foreign = create_patient(db_session, dict(first_name="Other", last_name="Profile", account_id=other_household.id))
    med = Medication(name="Private stock", quantity=10, account_id=other_household.id,
                     created_at=_CARE_TIME, updated_at=_CARE_TIME)
    db_session.add(med)
    db_session.commit()
    for profile in (patient, foreign):
        response = admin_client.post(f"/api/medications/{med.id}/administer", json={
            "dose_amount": 1, "patient_id": profile.id,
        })
        assert response.status_code in (400, 404) and med.name not in response.text
    db_session.refresh(med)
    assert med.quantity == 10 and db_session.query(MedicationLog).count() == 0


def test_medication_reports_only_credit_matching_schedules(db_session, admin_client, patient):
    from crud.medications import delete_medication_schedule
    from crud.patients import create_patient
    from schemas.medication import Medication
    from schemas.medication_log import MedicationLog
    from schemas.medication_schedule import MedicationSchedule

    sibling = create_patient(db_session, dict(first_name="Other", last_name="Profile", account_id=patient.account_id))

    def medication(name, **kwargs):
        return Medication(name=name, quantity=10, account_id=patient.account_id,
                          created_at=_CARE_TIME, updated_at=_CARE_TIME, **kwargs)

    def slot(med, owner):
        return MedicationSchedule(medication=med, patient_id=owner, cron_expression="0 3,4,5 2 6 *",
                                  created_at=_CARE_TIME, updated_at=_CARE_TIME)

    expected = medication("Scheduled item", patient_id=patient.id)
    other = medication("Different item", patient_id=patient.id)
    shared = medication("Shared item")
    retired = medication("Former item", active=False)
    ours = slot(expected, patient.id)
    theirs = slot(shared, sibling.id)
    former = slot(retired, None)
    # Seed historical rows directly: these should stay harmless after new writes are guarded.
    for med, schedule, hour, amount in [
        (other, ours, 3, 0), (other, ours, 4, 1), (expected, ours, 5, 0),
        (other, ours, 6, 1), (shared, theirs, 7, 1), (shared, theirs, 8, 0),
        (retired, former, 9, 1),
    ]:
        due = _CARE_TIME.replace(hour=hour)
        db_session.add(MedicationLog(medication=med, patient_id=patient.id, schedule=schedule, is_scheduled=True,
                                     scheduled_time=due.replace(tzinfo=None), administered_at=due,
                                     dose_amount=amount, created_at=due))
    db_session.commit()

    data, pdf = _care_reports(admin_client, patient, "medications")
    assert [(i["name"], i["status"]) for i in data["care_checklist"]["medications"]] == [
        ("Scheduled item", "missed"), ("Scheduled item", "missed"),
        ("Scheduled item", "skipped"), ("Former item", "on_time"),
    ]
    assert "Shared item" not in pdf and "Different item" not in pdf
    assert "2 missed" in pdf and "1 skipped" in pdf and "1 on time" in pdf
    assert _weekly_compliance(admin_client, patient)["medications"] == {
        "total_scheduled": 4, "administered": 1, "on_time": 1, "late": 0, "skipped": 1, "missed": 2,
    }

    # Deletion removes the two unlogged firings, not the evidence that the
    # other rows referenced the wrong medication or another profile's slot.
    for schedule in (ours, theirs, former):
        assert delete_medication_schedule(db_session, schedule.id)
    data, pdf = _care_reports(admin_client, patient, "medications")
    assert [(i["name"], i["status"]) for i in data["care_checklist"]["medications"]] == [
        ("Scheduled item", "skipped"), ("Former item", "on_time"),
    ]
    assert "Shared item" not in pdf and "Different item" not in pdf
    assert "1 skipped" in pdf and "1 on time" in pdf
    assert _weekly_compliance(admin_client, patient)["medications"] == {
        "total_scheduled": 2, "administered": 1, "on_time": 1, "late": 0, "skipped": 1, "missed": 0,
    }


@pytest.mark.parametrize("state", ["active", "medication_off", "schedule_off", "deleted"])
def test_medication_reports_recover_missing_due_across_utc_week(db_session, admin_client, account, patient, state):
    from crud.medications import delete_medication_schedule
    from schemas.medication import Medication
    from schemas.medication_log import MedicationLog
    from schemas.medication_schedule import MedicationSchedule

    account.timezone = "UTC"
    due = datetime(2026, 6, 7, 23, 55, tzinfo=timezone.utc)
    med = Medication(name="Night dose", account_id=account.id, quantity=10, created_at=_CARE_TIME, updated_at=_CARE_TIME)
    # Two independent slots for the same medication. Both were logged Monday
    # without a due timestamp; one is exactly at the four-hour match limit.
    logs = []
    for owner, amount, delay in [(patient.id, 0, 10), (None, 1, 240)]:
        slot = MedicationSchedule(medication=med, patient_id=owner, cron_expression="55 23 7 6 *",
                                  created_at=_CARE_TIME, updated_at=_CARE_TIME)
        at = due + timedelta(minutes=delay)
        logs.append(MedicationLog(medication=med, schedule=slot, patient_id=patient.id, is_scheduled=True,
                                  administered_at=at, dose_amount=amount, created_at=at))
    db_session.add_all(logs)
    db_session.commit()
    if state == "medication_off":
        med.active = False
    elif state == "schedule_off":
        for log in logs:
            log.schedule.active = False
    elif state == "deleted":
        for log in logs:
            assert delete_medication_schedule(db_session, log.schedule_id)
    db_session.commit()

    assert _weekly_compliance(admin_client, patient)["medications"] == {
        "total_scheduled": 2, "administered": 1, "on_time": 0, "late": 1, "skipped": 1, "missed": 0,
    }
    following = admin_client.get("/api/reports/weekly-summary", params={
        "patient_id": patient.id, "end_date": "2026-06-14",
    })
    assert following.status_code == 200
    assert following.json()["compliance"]["medications"]["total_scheduled"] == 0
    night = admin_client.get("/api/reports/overnight", params={"patient_id": patient.id, "report_date": "2026-06-07"})
    assert night.status_code == 200
    assert sorted((i["scheduled_time"], i["status"], i["administered_at"])
                  for i in night.json()["care_checklist"]["medications"]) == [
        ("11:55 PM", "late", "3:55 AM"), ("11:55 PM", "skipped", "12:05 AM"),
    ]
    before = _checklist_pdf(admin_client, patient, "2026-06-07T20:00", "2026-06-08T00:00", "medications")
    after = _checklist_pdf(admin_client, patient, "2026-06-08T00:00", "2026-06-08T08:00", "medications")
    assert before.count("Night dose") == 2 and "1 late" in before and "1 skipped" in before
    assert "none scheduled" in after and "Night dose" not in after
    for log in logs:
        db_session.refresh(log)
        assert log.scheduled_time is None and log.is_scheduled and not log.administered_late
    assert [(log.dose_amount, log.administered_at) for log in logs] == [
        (0, due + timedelta(minutes=10)), (1, due + timedelta(hours=4)),
    ]


@pytest.mark.parametrize("change", ["active", "delete", "toggle", "update", "retire", "reschedule"])
def test_legacy_medication_skip_only_counts_at_the_recovered_due_time(db_session, admin_client, patient, change):
    from sqlalchemy import text
    from crud.medication_plan import MedicationPlan
    from crud.medications import delete_medication_schedule
    from schemas.medication import Medication
    from schemas.medication_log import MedicationLog
    from schemas.medication_schedule import MedicationSchedule

    # The old board could save 01:00 local instead of 05:00 UTC. The daily
    # schedule recognizes this skip; the history pass must not add a second one.
    db_session.execute(text("SET LOCAL TIME ZONE 'America/New_York'"))
    due = _CARE_TIME.replace(hour=5)
    med = Medication(name="Night dose", patient_id=patient.id, quantity=10, created_at=_CARE_TIME, updated_at=_CARE_TIME)
    slot = MedicationSchedule(medication=med, patient_id=patient.id, cron_expression="0 5 2 6 *",
                              created_at=_CARE_TIME, updated_at=_CARE_TIME)
    db_session.add(MedicationLog(medication=med, patient_id=patient.id, schedule=slot, is_scheduled=True,
                                 scheduled_time=due.replace(hour=1, tzinfo=None), administered_at=due,
                                 dose_amount=0, notes="Skipped", created_at=due))
    db_session.commit()
    endpoint = f"/api/schedules/{slot.id}"
    if change == "toggle":
        assert admin_client.post(endpoint + "/toggle-active").status_code == 200
    elif change in ("update", "reschedule"):
        if change == "reschedule":
            # Even switching back to the same cron must not rewrite old UTC entries.
            assert admin_client.put(endpoint, json={"cron_expression": "0 8 2 6 *"}).status_code == 200
        assert admin_client.put(endpoint, json={"cron_expression": "0 5 2 6 *", "active": False}).status_code == 200
    elif change == "retire":
        MedicationPlan(db_session, patient.id, lock=True).retire(med.id)
        db_session.commit()
    elif change == "delete":
        assert delete_medication_schedule(db_session, slot.id)

    def check():
        data, pdf = _care_reports(admin_client, patient, "medications")
        items = data["care_checklist"]["medications"]
        expected_time = "9:00 PM" if change == "reschedule" else "1:00 AM"
        assert [(i["scheduled_time"], i["status"]) for i in items] == [(expected_time, "skipped")]
        assert "1 skipped" in pdf
        before = _checklist_pdf(admin_client, patient, "2026-06-01T20:00", "2026-06-02T00:00", "medications")
        assert ("1 skipped" if change == "reschedule" else "none scheduled") in before
        assert _weekly_compliance(admin_client, patient)["medications"]["total_scheduled"] == 1

    check()
    if change not in ("active", "delete"):
        db_session.refresh(slot)
        assert not slot.active and slot.updated_at > due
        assert delete_medication_schedule(db_session, slot.id)
        check()


@pytest.mark.parametrize('source, destination', [('America/New_York', 'UTC'), ('UTC', 'America/New_York')])
@pytest.mark.parametrize('state', ['active', 'retired', 'deleted'])
def test_backup_preserves_medication_clock_evidence(db_session, admin_client, patient, account, state,
                                                    source, destination):
    from sqlalchemy import text
    from crud.backup import export_patient_to_targz, restore_patient_from_targz
    from crud.medication_plan import MedicationPlan
    from schemas.medication import Medication
    from schemas.medication_log import MedicationLog
    from schemas.medication_schedule import MedicationSchedule
    from schemas.patient import Patient

    db = db_session
    account.timezone = 'America/New_York'
    db.execute(text("SELECT set_config('TimeZone', :zone, true)"), {'zone': source})
    due = _CARE_TIME.replace(hour=5)
    wall = due.replace(hour=1, tzinfo=None)
    med = Medication(name='Night dose', patient_id=patient.id, quantity=10, created_at=_CARE_TIME, updated_at=_CARE_TIME)
    slot = MedicationSchedule(medication=med, patient_id=patient.id, cron_expression='0 5 2 6 *',
                              created_at=_CARE_TIME, updated_at=_CARE_TIME)
    # Only New York can recover the recorded skip at 05:00 UTC. There it takes
    # precedence over the possible administration with no recorded due time.
    for stored, amount in [(wall, 0), (None, 1)]:
        db.add(MedicationLog(medication=med, patient_id=patient.id, schedule=slot, is_scheduled=True,
                             scheduled_time=stored, administered_at=due, dose_amount=amount,
                             notes='Skipped' if not amount else '', created_at=due))
    db.commit()
    if state == 'retired':
        MedicationPlan(db, patient.id, lock=True).retire(med.id)
    elif state == 'deleted':
        db.delete(slot)
    db.commit()

    def check(profile):
        data, pdf = _care_reports(admin_client, profile, 'medications')
        items = data['care_checklist']['medications']
        expected = ([('1:00 AM', 'skipped')] if source != 'UTC' else
                    [('9:00 PM', 'skipped'), ('1:00 AM', 'on_time')])
        assert [(i['scheduled_time'], i['status']) for i in items] == expected
        assert pdf.count('Night dose') == len(expected) and '1 skipped' in pdf
        assert _weekly_compliance(admin_client, profile)['medications']['total_scheduled'] == len(expected)
        logs = db.query(MedicationLog).filter_by(patient_id=profile.id).order_by(MedicationLog.id)
        assert [(r.scheduled_time, r.dose_amount, r.administered_at) for r in logs] == [(wall, 0, due), (None, 1, due)]

    check(patient)
    archive, _ = export_patient_to_targz(db, patient.id, account.id)
    db.execute(text("SELECT set_config('TimeZone', :zone, true)"), {'zone': destination})
    restored_id = restore_patient_from_targz(db, archive, account.id)['new_patient_id']
    db.expire_all()
    check(db.get(Patient, restored_id))


@pytest.mark.parametrize("conflicting", [False, True])
def test_deleted_medication_slot_prefers_exact_logs_over_fallbacks(db_session, admin_client, patient, conflicting):
    from crud.medications import delete_medication_schedule
    from schemas.medication import Medication
    from schemas.medication_log import MedicationLog
    from schemas.medication_schedule import MedicationSchedule

    med = Medication(name="Shared dose", account_id=patient.account_id, quantity=10,
                     created_at=_CARE_TIME, updated_at=_CARE_TIME)
    slot = MedicationSchedule(medication=med, cron_expression="0 0,2,3,4 2 6 *",
                              created_at=_CARE_TIME, updated_at=_CARE_TIME)
    due = _CARE_TIME.replace(tzinfo=None)
    for stored, at, amount, voided in [
        # The first firing is exactly at the report start, logged four hours early.
        (None, datetime(2026, 6, 1, 20, tzinfo=timezone.utc), 1, None),
        (due, _CARE_TIME, 0 if conflicting else 1, None),
        (due, _CARE_TIME + timedelta(minutes=5), 1, None),  # Compare exact entries, not the inferred skip below.
        (None, _CARE_TIME, 0, None),
        (None, _CARE_TIME.replace(hour=2), 1, _CARE_TIME),
        (None, _CARE_TIME.replace(hour=8, minute=1), 1, None),  # Over four hours from the last firing.
    ]:
        db_session.add(MedicationLog(medication=med, schedule=slot, patient_id=patient.id, is_scheduled=True,
                                     scheduled_time=stored, administered_at=at, dose_amount=amount,
                                     created_at=at, voided_at=voided))
    db_session.commit()
    assert delete_medication_schedule(db_session, slot.id)
    data, pdf = _care_reports(admin_client, patient, "medications")
    items = data["care_checklist"]["medications"]
    assert [(i["scheduled_time"], i["status"], i["administered_at"]) for i in items] == [
        ("8:00 PM", "late", "4:00 PM"),
        ("11:00 PM", "needs_review", None) if conflicting else ("11:00 PM", "on_time", "11:05 PM"),
    ]
    assert pdf.count("Shared dose") == 2 and "1 late" in pdf
    assert ("1 needs review" if conflicting else "1 on time") in pdf
    weekly = _weekly_compliance(admin_client, patient)
    assert weekly["medications"]["total_scheduled"] == 2
    assert weekly["medications"]["administered"] == (1 if conflicting else 2)
    assert weekly["overall_pct"] == data["compliance_pct"] == 100


@pytest.mark.parametrize("deleted", [False, True])
def test_medication_reports_keep_explicit_due_with_invalid_old_cron(db_session, admin_client, patient, deleted):
    from crud.medications import delete_medication_schedule
    from schemas.medication import Medication
    from schemas.medication_log import MedicationLog
    from schemas.medication_schedule import MedicationSchedule

    med = Medication(name="Retired dose", patient_id=patient.id, quantity=10,
                     created_at=_CARE_TIME, updated_at=_CARE_TIME)
    slot = MedicationSchedule(medication=med, patient_id=patient.id, active=False, cron_expression="invalid",
                              created_at=_CARE_TIME, updated_at=_CARE_TIME)
    for stored, amount in [(None, 1), (_CARE_TIME.replace(tzinfo=None), 0)]:
        db_session.add(MedicationLog(medication=med, schedule=slot, patient_id=patient.id, is_scheduled=True,
                                     scheduled_time=stored, administered_at=_CARE_TIME, dose_amount=amount,
                                     created_at=_CARE_TIME))
    db_session.commit()
    if deleted:
        assert delete_medication_schedule(db_session, slot.id)

    data, pdf = _care_reports(admin_client, patient, "medications")
    items = data["care_checklist"]["medications"]
    assert [(i["scheduled_time"], i["status"]) for i in items] == [("11:00 PM", "skipped")]
    assert pdf.count("Retired dose") == 1 and "1 skipped" in pdf


def test_medication_reports_ignore_malformed_detachment_evidence(db_session, admin_client, patient):
    from schemas.medication import Medication
    from schemas.medication_log import MedicationLog

    med = Medication(name="Old dose", patient_id=patient.id, quantity=10, created_at=_CARE_TIME, updated_at=_CARE_TIME)
    snapshot = {"matched": True, "key": "feeb2026-9fc5-49ee-92ba-3fe0b27a1c90",
                "cron_expression": "0 3 2 6 *", "updated_at": _CARE_TIME.isoformat()}
    for evidence in [None, [], {"matched": True}, {**snapshot, "key": []}, {**snapshot, "key": "bad"},
                     {**snapshot, "matched": "false"},
                     {**snapshot, "updated_at": "bad"}, {**snapshot, "updated_at": "2026-06-02T03:00"},
                     {**snapshot, "cron_expression": 42}]:
        db_session.add(MedicationLog(medication=med, patient_id=patient.id, is_scheduled=True,
                                     detached_schedule=evidence, administered_at=_CARE_TIME,
                                     dose_amount=0, created_at=_CARE_TIME))
    # An explicitly timed pre-upgrade orphan is still reportable.
    db_session.add(MedicationLog(medication=med, patient_id=patient.id, is_scheduled=True,
                                 scheduled_time=_CARE_TIME.replace(tzinfo=None), administered_at=_CARE_TIME,
                                 dose_amount=1, created_at=_CARE_TIME))
    db_session.commit()

    data, pdf = _care_reports(admin_client, patient, "medications")
    assert [i["status"] for i in data["care_checklist"]["medications"]] == ["on_time"]
    assert pdf.count("Old dose") == 1 and "1 on time" in pdf


def test_deleted_medication_schedules_keep_distinct_logs_not_prn(db_session, admin_client, patient):
    from schemas.medication import Medication
    from schemas.medication_log import MedicationLog

    for name, scheduled, dose in [("First", True, 1), ("Second", True, 0), ("Ad hoc", False, 1)]:
        med = Medication(name=name, patient_id=patient.id, quantity=10, created_at=_CARE_TIME, updated_at=_CARE_TIME)
        db_session.add(MedicationLog(medication=med, patient_id=patient.id, is_scheduled=scheduled,
                                     scheduled_time=_CARE_TIME.replace(tzinfo=None), administered_at=_CARE_TIME,
                                     dose_amount=dose, created_at=_CARE_TIME))
    db_session.commit()
    data, pdf = _care_reports(admin_client, patient, "medications")
    assert sorted((i["name"], i["status"]) for i in data["care_checklist"]["medications"]) == [
        ("First", "on_time"), ("Second", "skipped"),
    ]
    assert "First" in pdf and "Second" in pdf and "Ad hoc" not in pdf
    assert _weekly_compliance(admin_client, patient)["medications"]["total_scheduled"] == 2


def test_weekly_compliance_uses_local_days_and_excludes_prn_doses(db_session, admin_client, patient):
    from schemas.care_task_log import CareTaskLog
    from schemas.medication import Medication
    from schemas.medication_log import MedicationLog
    from schemas.medication_schedule import MedicationSchedule

    # The New York week starts at 04:00 UTC, excluding the 03:00 firing.
    start = datetime(2026, 6, 1, 4, tzinfo=timezone.utc)
    end = start + timedelta(days=7)
    med = Medication(name="Daily dose", patient_id=patient.id, quantity=10, created_at=start, updated_at=start)
    schedule = MedicationSchedule(medication=med, patient_id=patient.id, cron_expression="0 3,4,5,6,7 1 6 *",
                                  created_at=start, updated_at=start)
    for hour, delay, amount in [(4, 15, 1), (5, 16, 1), (6, 0, 0)]:
        due = start.replace(hour=hour)
        db_session.add(MedicationLog(medication=med, patient_id=patient.id, schedule=schedule, is_scheduled=True,
                                     scheduled_time=due.replace(tzinfo=None), administered_at=due + timedelta(minutes=delay),
                                     dose_amount=amount, created_at=due))
    db_session.add(MedicationLog(medication=med, patient_id=patient.id, administered_at=_CARE_TIME,
                                 dose_amount=1, created_at=_CARE_TIME))
    task = _task("Final check", patient_id=patient.id)
    for at in (end - timedelta(minutes=1), end):
        db_session.add(CareTaskLog(care_task=task, patient_id=patient.id, completed_at=at, created_at=at))
    db_session.commit()

    assert _weekly_compliance(admin_client, patient) == {
        "medications": {"total_scheduled": 4, "administered": 2, "on_time": 1, "late": 1, "skipped": 1, "missed": 1},
        "care_tasks": {"total_scheduled": 1, "completed": 1, "skipped": 0, "missed": 0},
        "overall_pct": 75.0,
    }


def test_weekly_summary_daily_carries_the_days_range(admin_client, db_session, patient):
    """Each day in the weekly sparkline reports its own low/high, not just the
    mean — a week of 97% averages hides the night that dipped to 55."""
    from datetime import datetime, timedelta, timezone
    from schemas.pulse_ox_data import PulseOxData

    day = datetime(2026, 6, 10, 15, 0, tzinfo=timezone.utc)  # mid-afternoon: same date in any US tz
    db_session.add_all([
        PulseOxData(patient_id=patient.id, timestamp=day + timedelta(seconds=i * 4),
                    spo2=spo2, bpm=90, pa=2.0, created_at=day)
        for i, spo2 in enumerate([99, 55, 97])
    ])
    db_session.commit()

    resp = admin_client.get("/api/reports/weekly-summary", params={
        "patient_id": patient.id, "end_date": "2026-06-10",
    })
    assert resp.status_code == 200, resp.text
    daily = resp.json()["vitals"]["spo2"]["daily"]
    entry = next(d for d in daily if d["date"] == "2026-06-10")
    assert entry["low"] == 55
    assert entry["high"] == 99
    assert entry["avg"] == pytest.approx(83.7, abs=0.1)


def test_read_restricted_blocked(client, admin_user, account, patient):
    from routes.auth import create_access_token
    token = create_access_token(user=admin_user, account=account,
                                auth_level="full", read_restricted=True)
    resp = client.get("/api/reports/weekly-summary",
                      params={"patient_id": patient.id},
                      headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 403


def test_requires_auth(client):
    assert client.get("/api/reports/weekly-summary", params={"patient_id": 1}).status_code == 401


def _alert(patient_id, start, end=None, **kw):
    """A monitoring alert row. end=None is an alert that was never closed —
    the reader restarts mid-episode and the closing write never lands."""
    from schemas.monitoring_alert import MonitoringAlert
    return MonitoringAlert(
        patient_id=patient_id, start_time=start, end_time=end,
        created_at=start, spo2_min=kw.pop("spo2_min", 88), **kw,
    )


def test_overnight_survives_an_unclosed_alert(admin_client, db_session, patient):
    """An alert with no end_time used to 500 the whole page. start_time is
    timestamptz, so the driver returns an aware datetime, while the window
    bounds are naive UTC — the `end_time or utc_end` fallback subtracted one
    from the other and raised 'can't subtract offset-naive and offset-aware
    datetimes'. One orphaned row took out the entire night's report."""
    from datetime import datetime, timezone

    db_session.add(_alert(patient.id, datetime(2026, 6, 2, 3, 0, tzinfo=timezone.utc)))
    db_session.commit()

    resp = admin_client.get("/api/reports/overnight", params={
        "patient_id": patient.id, "report_date": "2026-06-01",
    })
    assert resp.status_code == 200, resp.text


def test_overnight_counts_unclosed_alert_but_not_its_duration(admin_client, db_session, patient):
    """The episode is real so it stays in the count, but its length is not
    knowable. Running it to the end of the window would have charged this
    night ~9 hours of alert time for a desat that recovered in minutes."""
    from datetime import datetime, timedelta, timezone

    closed_start = datetime(2026, 6, 2, 2, 0, tzinfo=timezone.utc)
    db_session.add_all([
        _alert(patient.id, closed_start, closed_start + timedelta(minutes=3)),
        _alert(patient.id, datetime(2026, 6, 2, 3, 0, tzinfo=timezone.utc)),  # never closed
    ])
    db_session.commit()

    resp = admin_client.get("/api/reports/overnight", params={
        "patient_id": patient.id, "report_date": "2026-06-01",
    })
    assert resp.status_code == 200, resp.text
    alerts = resp.json()["alerts"]

    assert alerts["total"] == 2                      # both episodes counted
    assert alerts["unclosed"] == 1
    assert alerts["total_duration_minutes"] == 3.0   # only the closed one
    assert alerts["longest_duration_minutes"] == 3.0

    unclosed = [i for i in alerts["items"] if i["unclosed"]]
    assert len(unclosed) == 1
    assert unclosed[0]["duration_minutes"] is None
    assert unclosed[0]["end_time"] is None


def test_overnight_unclosed_alert_does_not_inflate_oxygen_minutes(admin_client, db_session, patient):
    """Same rule for the oxygen tile: the episode counts, the minutes don't."""
    from datetime import datetime, timezone

    db_session.add(_alert(
        patient.id, datetime(2026, 6, 2, 3, 0, tzinfo=timezone.utc),
        oxygen_used=True, oxygen_highest=2.0,
    ))
    db_session.commit()

    resp = admin_client.get("/api/reports/overnight", params={
        "patient_id": patient.id, "report_date": "2026-06-01",
    })
    assert resp.status_code == 200, resp.text
    oxygen = resp.json()["oxygen"]
    assert oxygen["episodes"] == 1
    assert oxygen["total_minutes"] == 0
    assert oxygen["highest_flow"] == 2.0


def test_weekly_summary_excludes_unclosed_alerts_from_duration(admin_client, db_session, patient):
    """The weekly total ran unclosed alerts to NOW(), so a months-old orphan
    reported more alert minutes than there are minutes in the week."""
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    closed_start = now - timedelta(days=1)
    db_session.add_all([
        _alert(patient.id, closed_start, closed_start + timedelta(minutes=5)),
        _alert(patient.id, now - timedelta(days=2)),  # never closed
    ])
    db_session.commit()

    resp = admin_client.get("/api/reports/weekly-summary", params={"patient_id": patient.id})
    assert resp.status_code == 200, resp.text
    alerts = resp.json()["alerts"]

    assert alerts["total"] == 2
    assert alerts["unclosed"] == 1
    assert alerts["total_duration_minutes"] == 5.0
    # A week only holds 10080 minutes; the old COALESCE(end_time, NOW()) put
    # roughly 2880 of them here on its own.
    assert alerts["total_duration_minutes"] < 10080
