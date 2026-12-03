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
from datetime import date, datetime, timedelta, timezone
from io import StringIO
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from dateutil.rrule import rrulestr
from dateutil.tz import tzical
from icalendar import Calendar

from utils.calendar_ical import render_calendar


def entry(id=1, **kwargs):
    values = dict(id=id, patient_id=10, user_id=20, kind='nursing', title='Night nurse',
                  location='', categories=['nutrition'], timezone='America/New_York',
                  starts_at=datetime(2026, 3, 6, 20), ends_at=datetime(2026, 3, 7, 8),
                  repeat='none', repeat_until=None, weekdays=[],
                  created_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
                  updated_at=datetime(2026, 1, 3, tzinfo=timezone.utc))
    values.update(kwargs)
    return SimpleNamespace(**values)


def feed(*entries, now=datetime(2026, 3, 1, tzinfo=timezone.utc), **kwargs):
    return render_calendar(entries, patient_id=10, subscriber_id=20, now=now, **kwargs)


def test_subscriber_sees_patient_appointments_and_personal_assignments():
    items = [
        entry(1, kind='appointment', title='Oncology appointment', user_id=21),
        entry(2, kind='responsibility', title='Morning cares', categories=['care_task:5']),
        entry(3),
        entry(4, user_id=None),
        entry(5, user_id=21),
        entry(6, patient_id=11, kind='appointment'),
    ]
    events = Calendar.from_ical(feed(*items, category_labels={'care_task:5': 'Oral care'})).walk('VEVENT')
    assert {str(event['SUMMARY']) for event in events} == {'Oncology appointment', 'Morning cares', 'Night nurse'}
    assert str(events[0]['DESCRIPTION']) == 'Appointment'
    assert str(events[1]['DESCRIPTION']) == 'Care responsibility\nResponsible for Oral care'
    assert str(events[2]['DESCRIPTION']) == 'Nursing shift'
    assert all(str(event['CLASS']) == 'PRIVATE' for event in events)


def test_single_event_is_utf8_folded_escaped_and_updated_under_stable_uid():
    title = 'Follow-up, lab; ' + ('É🩺' * 25) + '\\clinic\r\nEND:VEVENT'
    item = entry(title=title, location='Building A\x07, Room 3', starts_at=datetime(2040, 3, 8, 9),
                 ends_at=datetime(2040, 3, 8, 10), kind='appointment')
    now = datetime(2040, 3, 1, tzinfo=timezone.utc)
    data = feed(item, now=now)
    lines = data.split(b'\r\n')
    assert all(len(line) <= 75 for line in lines)
    assert all(b'\r' not in line and b'\n' not in line for line in lines)
    assert any(line.startswith(b' ') for line in lines)
    assert lines.count(b'END:VEVENT') == 1
    assert b'\\, lab\\;' in data
    assert b'\x07' not in data
    events = Calendar.from_ical(data).walk('VEVENT')
    assert len(events) == 1
    event = events[0]
    assert str(event['SUMMARY']) == title.replace('\r\n', '\n')
    assert str(event['LOCATION']) == 'Building A, Room 3'
    assert event.decoded('DTSTART') == datetime(2040, 3, 8, 14, tzinfo=timezone.utc)
    assert event.decoded('DTEND') == datetime(2040, 3, 8, 15, tzinfo=timezone.utc)
    assert event.decoded('LAST-MODIFIED') == item.updated_at
    item.title = 'Rescheduled'
    item.updated_at += timedelta(days=1)
    changed = Calendar.from_ical(feed(item, now=now)).walk('VEVENT')[0]
    assert changed['UID'] == event['UID']
    assert changed.decoded('DTSTAMP') == item.updated_at


def test_one_time_events_must_overlap_the_next_14_days():
    now = datetime(2026, 3, 6, 15, 30, tzinfo=timezone.utc)
    local = now.replace(tzinfo=None)
    cutoff = local + timedelta(days=14)
    items = [
        entry(1, title='Just finished', starts_at=local - timedelta(hours=1), ends_at=local),
        entry(2, title='In progress', starts_at=local - timedelta(days=2), ends_at=local + timedelta(minutes=10)),
        entry(3, title='Starts now', starts_at=local, ends_at=local + timedelta(hours=1)),
        entry(4, title='Last shift', starts_at=cutoff - timedelta(seconds=1), ends_at=cutoff + timedelta(hours=8)),
        entry(5, title='At cutoff', starts_at=cutoff, ends_at=cutoff + timedelta(hours=1)),
        entry(6, title='Six-month visit', kind='appointment', starts_at=datetime(2026, 9, 6, 17),
              ends_at=datetime(2026, 9, 6, 18)),
    ]
    for item in items:
        item.timezone = 'UTC'
    events = Calendar.from_ical(feed(*items, now=now)).walk('VEVENT')
    by_title = {str(event['SUMMARY']): event for event in events}
    assert set(by_title) == {'In progress', 'Starts now', 'Last shift'}
    assert by_title['In progress'].decoded('DTSTART') == now - timedelta(days=2)
    assert by_title['Last shift'].decoded('DTEND') == now + timedelta(days=14, hours=8)

    later = Calendar.from_ical(feed(*items, now=datetime(2026, 9, 1, tzinfo=timezone.utc)))
    assert [str(e['SUMMARY']) for e in later.walk('VEVENT')] == ['Six-month visit']


def test_weekly_rule_selects_first_matching_day_and_uses_inclusive_local_until():
    # March 4 is a Wednesday, but the selected schedule starts on Friday.
    item = entry(starts_at=datetime(2026, 3, 4, 9), ends_at=datetime(2026, 3, 4, 10),
                 repeat='weekly', weekdays=[0, 4], repeat_until=date(2026, 3, 13))
    calendar = Calendar.from_ical(feed(item))
    tz, = calendar.walk('VTIMEZONE')
    assert str(tz['TZID']) == item.timezone
    assert tz.walk('DAYLIGHT') and tz.walk('STANDARD')
    event, = calendar.walk('VEVENT')
    assert event['DTSTART'].params['TZID'] == item.timezone
    assert list(event['RRULE']['BYDAY']) == ['MO', 'FR']
    starts = list(rrulestr(event['RRULE'].to_ical().decode(), dtstart=event.decoded('DTSTART')))
    assert [(dt.day, dt.hour, dt.astimezone(timezone.utc).hour) for dt in starts] == [
        (6, 9, 14), (9, 9, 13), (13, 9, 13),
    ]


def test_weekly_series_enters_at_the_exact_cutoff_then_continues_across_later_weeks():
    # At noon EST, fourteen elapsed days reach 1 pm EDT. The series anchor is
    # Saturday, but its first selected Sunday is exactly at that cutoff.
    item = entry(kind='appointment', repeat='weekly', weekdays=[6],
                 starts_at=datetime(2026, 3, 14, 13), ends_at=datetime(2026, 3, 14, 14))
    now = datetime(2026, 3, 1, 17, tzinfo=timezone.utc)
    assert not Calendar.from_ical(feed(item, now=now)).walk('VEVENT')
    visible, = Calendar.from_ical(feed(item, now=now + timedelta(seconds=1))).walk('VEVENT')
    starts = rrulestr(visible['RRULE'].to_ical().decode(), dtstart=visible.decoded('DTSTART'))
    assert starts[:4] == [now + timedelta(days=14 + 7 * i) for i in range(4)]


def test_overnight_handoffs_match_wall_clocks_at_both_dst_transitions():
    item = entry(repeat='daily', repeat_until=date(2026, 11, 2))
    events = Calendar.from_ical(feed(item)).walk('VEVENT')
    master, = (e for e in events if 'RRULE' in e)
    assert [v.dt.date() for v in master['EXDATE'].dts] == [date(2026, 3, 7), date(2026, 10, 31)]
    exceptions = sorted((e for e in events if 'RRULE' not in e), key=lambda e: e.decoded('DTSTART'))
    assert [(e.decoded('DTSTART'), e.decoded('DTEND')) for e in exceptions] == [
        (datetime(2026, 3, 8, 1, tzinfo=timezone.utc), datetime(2026, 3, 8, 12, tzinfo=timezone.utc)),
        (datetime(2026, 11, 1, 0, tzinfo=timezone.utc), datetime(2026, 11, 1, 13, tzinfo=timezone.utc)),
    ]
    assert len({str(e['UID']) for e in events}) == len(events)

    for exception in exceptions:
        # Refresh after local midnight while the previous day's shift is in progress.
        during_shift = exception.decoded('DTEND') - timedelta(minutes=10)
        events = Calendar.from_ical(feed(item, now=during_shift)).walk('VEVENT')
        ongoing, = (e for e in events if e['UID'] == exception['UID'])
        assert ongoing.decoded('DTSTART') == exception.decoded('DTSTART')
        assert ongoing.decoded('DTEND') == exception.decoded('DTEND')


def test_spring_gap_shift_and_collapsed_window_match_calendar():
    kwargs = dict(starts_at=datetime(2026, 3, 6, 2, 30), repeat='daily', repeat_until=date(2026, 3, 9))
    # The app advances the nonexistent 02:30 start to 03:30. 03:15 ends before
    # that instant, so that occurrence disappears. 04:00 leaves 30 minutes.
    collapsed = entry(**kwargs, ends_at=datetime(2026, 3, 6, 3, 15))
    master, = Calendar.from_ical(feed(collapsed)).walk('VEVENT')
    assert [v.dt.date() for v in master['EXDATE'].dts] == [date(2026, 3, 8)]
    advanced = entry(**kwargs, ends_at=datetime(2026, 3, 6, 4))
    events = Calendar.from_ical(feed(advanced)).walk('VEVENT')
    standalone, = (e for e in events if 'RRULE' not in e)
    assert standalone.decoded('DTSTART') == datetime(2026, 3, 8, 7, 30, tzinfo=timezone.utc)
    assert standalone.decoded('DTEND') == datetime(2026, 3, 8, 8, tzinfo=timezone.utc)


def test_long_running_rule_is_bounded_and_id_survives_subscription_refresh():
    item = entry(starts_at=datetime(1920, 1, 1, 9), ends_at=datetime(1920, 1, 1, 10),
                 repeat='daily', timezone='UTC', repeat_until=None)
    now = datetime(2026, 3, 6, 9, 30, tzinfo=timezone.utc)
    first, = Calendar.from_ical(feed(item, now=now)).walk('VEVENT')
    finished, = Calendar.from_ical(feed(item, now=now + timedelta(minutes=30))).walk('VEVENT')
    later, = Calendar.from_ical(feed(item, now=now + timedelta(days=2))).walk('VEVENT')
    start = now.replace(minute=0)
    assert first.decoded('DTSTART') == start
    assert first['RRULE']['UNTIL'][0].date() == now.date() + timedelta(days=730)
    assert finished.decoded('DTSTART') == start + timedelta(days=1)
    assert later.decoded('DTSTART') == start + timedelta(days=2)
    assert first['UID'] == finished['UID'] == later['UID']
    assert later.decoded('LAST-MODIFIED') > first.decoded('LAST-MODIFIED')


def test_refresh_after_reassignment_returns_valid_empty_calendar():
    shift = entry()
    assert Calendar.from_ical(feed(shift)).walk('VEVENT')
    shift.user_id = 21
    empty = Calendar.from_ical(feed(shift))
    assert empty.walk('VEVENT') == []
    timezone_component, = empty.subcomponents
    assert timezone_component.name == 'VTIMEZONE' and timezone_component['TZID'] == 'UTC'
    assert tzical(StringIO(timezone_component.to_ical().decode())).get().utcoffset(datetime(2026, 1, 1)) == timedelta()


def test_embedded_timezones_match_iana_at_actual_transition_instants():
    # Read explicit observances; using the TZID from a parser could silently
    # substitute the system's own zone database and mask an offset error.
    for zone_name, days in [
        ('America/New_York', [date(2026, 3, 8), date(2026, 11, 1)]),
        ('Australia/Lord_Howe', [date(2026, 4, 4), date(2026, 10, 3)]),
        ('Africa/Casablanca', [date(2026, 2, 15), date(2026, 3, 22)]),
    ]:
        item = entry(timezone=zone_name, repeat='daily', starts_at=datetime(2026, 1, 1, 9),
                     ends_at=datetime(2026, 1, 1, 10))
        for day in days:
            start = datetime.combine(day, datetime.min.time(), timezone.utc)
            timezone_component, = Calendar.from_ical(feed(item, now=start - timedelta(days=3))).walk('VTIMEZONE')
            transitions = sorted(
                ((o.decoded('DTSTART') - o.decoded('TZOFFSETFROM')).replace(tzinfo=timezone.utc),
                 o.decoded('TZOFFSETTO'))
                for o in timezone_component.subcomponents
            )
            for minute in range(0, 24 * 60, 15):
                at = start + timedelta(minutes=minute)
                _, offset = max(change for change in transitions if change[0] <= at)
                assert offset == at.astimezone(ZoneInfo(zone_name)).utcoffset()
