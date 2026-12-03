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
"""Serialize the portion of a patient's calendar visible in a personal subscription."""
import re
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from icalendar import Calendar, Event, Timezone, TimezoneDaylight, TimezoneStandard

from crud.care_calendar import BASE_CATEGORIES, expand_entry, recurring_windows_on_dates
from utils.datetime_utils import make_utc, utc_now

KINDS = {'appointment': 'Appointment', 'nursing': 'Nursing shift', 'responsibility': 'Care responsibility'}
WEEKDAYS = ('MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU')
LOOKAHEAD = timedelta(days=14)
RECURRENCE_LOOKAHEAD = timedelta(days=730)
# Newlines and tabs are valid TEXT; the serializer escapes and folds them.
INVALID_TEXT = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')


def _text(value):
    return INVALID_TEXT.sub('', value)


def _event(entry, start, end, subscriber_id, category_labels, *, exception_day=None):
    event = Event()
    # The creation timestamp distinguishes independent installations even when
    # they use identical database IDs. No account, patient or user name goes on the wire.
    origin = f'urn:shh:calendar:{entry.patient_id}:{entry.id}:{make_utc(entry.created_at).isoformat()}'
    if exception_day is not None:
        origin += f':{exception_day.isoformat()}'
    event.add('uid', str(uuid5(NAMESPACE_URL, origin)))
    event.add('dtstamp', make_utc(entry.updated_at))
    event.add('last-modified', make_utc(entry.updated_at))
    event.add('dtstart', start)
    event.add('dtend', end)
    event.add('summary', _text(entry.title))
    event.add('class', 'PRIVATE')
    if entry.location:
        event.add('location', _text(entry.location))
    kind = KINDS[entry.kind]
    event.add('categories', kind)
    description = kind
    if entry.user_id == subscriber_id:
        names = [category_labels[key] for key in entry.categories if key in category_labels]
        if names:
            description += '\nResponsible for ' + ', '.join(names)
    event.add('description', _text(description))
    return event


def _series_events(entry, first, last, zone, subscriber_id, category_labels, now):
    # RFC 5545 repeats the master's elapsed duration. The app repeats both
    # local wall clocks. Export changed/shifted instances as individual UTC
    # events and exclude those dates from the master. This also handles
    # clients that disagree on whether nonexistent starts should be skipped.
    master = None
    excluded = []
    wall_duration = entry.ends_at - entry.starts_at
    stamp = make_utc(entry.updated_at)
    if entry.starts_at.date() <= now.astimezone(zone).date() or not entry.repeat_until or entry.repeat_until > last:
        stamp = max(stamp, datetime.combine(now.date(), time.min, timezone.utc))
    for day, window in recurring_windows_on_dates(entry, first, last, zone):
        if window.ends_at <= now and window.starts_at < now:
            stamp = max(stamp, window.ends_at)
            continue
        nominal = datetime.combine(day, entry.starts_at.time(), zone)
        local_start = window.starts_at.astimezone(zone)
        if local_start == nominal and window.ends_at - window.starts_at == wall_duration:
            if master is None:
                master = _event(entry, local_start, window.ends_at.astimezone(zone),
                                subscriber_id, category_labels)
        else:
            if master is not None:
                excluded.append(nominal)
            if window.ends_at > window.starts_at:
                yield _event(entry, window.starts_at, window.ends_at, subscriber_id, category_labels,
                             exception_day=day)

    if master is not None:
        until = min(last, entry.repeat_until or last)
        rule = {'FREQ': entry.repeat.upper(),
                'UNTIL': datetime.combine(until, time(23, 59, 59), zone).astimezone(timezone.utc)}
        if entry.repeat == 'weekly':
            rule['BYDAY'] = [WEEKDAYS[index] for index in sorted(entry.weekdays)]
        master.add('rrule', rule)
        master.DTSTAMP = stamp
        master.LAST_MODIFIED = stamp
        if excluded:
            master.add('exdate', excluded)
        yield master


@lru_cache(maxsize=128)
def _vtimezone(tzid, first_year, last_year):
    """Derive RFC 5545 observances from IANA offsets over the feed's bounded horizon."""
    zone = ZoneInfo(tzid)
    component = Timezone()
    component.add('tzid', tzid)

    def add_observance(at, offset_from):
        local = at.astimezone(zone)
        observance = TimezoneDaylight() if local.dst() else TimezoneStandard()
        # RFC 5545 section 3.6.5 uses the wall clock *before* the transition,
        # including for spring gaps and half-hour changes.
        observance.add('dtstart', at.replace(tzinfo=None) + offset_from)
        observance.add('tzoffsetfrom', offset_from)
        observance.add('tzoffsetto', local.utcoffset())
        observance.add('tzname', local.tzname())
        component.add_component(observance)

    instant = datetime(first_year, 1, 1, tzinfo=timezone.utc)
    end = datetime(last_year, 12, 31, tzinfo=timezone.utc)
    offset = instant.astimezone(zone).utcoffset()
    add_observance(instant, offset)
    while instant < end:
        following = instant + timedelta(days=1)
        next_offset = following.astimezone(zone).utcoffset()
        if next_offset != offset:
            # Probe daily so closely spaced seasonal changes are retained.
            # Binary search UTC instants to identify the first changed second.
            low, high = 0, 86400
            while high - low > 1:
                middle = (low + high) // 2
                if (instant + timedelta(seconds=middle)).astimezone(zone).utcoffset() == offset:
                    low = middle
                else:
                    high = middle
            add_observance(instant + timedelta(seconds=high), offset)
            offset = next_offset
        instant = following
    return component


def render_calendar(entries, *, patient_id: int, subscriber_id: int, category_labels=None, now=None) -> bytes:
    """Publish entries active in the next fortnight, retaining future repeats of visible series."""
    calendar = Calendar()
    calendar.add('prodid', '-//Smart Home Health//Care Calendar//EN')
    calendar.add('version', '2.0')
    calendar.add('name', 'Care calendar')
    calendar.add('x-wr-calname', 'Care calendar')
    category_labels = BASE_CATEGORIES if category_labels is None else category_labels
    now = make_utc(now or utc_now())
    cutoff = now + LOOKAHEAD
    last = now.date() + RECURRENCE_LOOKAHEAD
    events = []
    for entry in entries:
        if entry.patient_id != patient_id or entry.kind not in KINDS:
            continue
        if entry.kind != 'appointment' and entry.user_id != subscriber_id:
            continue
        # Use the same overlap and local recurrence rules as the care calendar.
        # In particular the first selected weekday may be later than the anchor.
        occurrence = next(expand_entry(entry, now, cutoff), None)
        if occurrence is None:
            continue
        if entry.repeat == 'none':
            events.append(_event(entry, occurrence.starts_at, occurrence.ends_at, subscriber_id, category_labels))
        else:
            zone = ZoneInfo(entry.timezone)
            # Include an overnight occurrence that started yesterday and is still underway.
            first = now.astimezone(zone).date() - timedelta(days=1)
            events.extend(_series_events(entry, first, last, zone, subscriber_id, category_labels, now))

    tzids = {event['dtstart'].params['TZID'] for event in events if 'TZID' in event['dtstart'].params}
    if not events:
        # An empty subscription still needs a component (RFC 5545 section 3.4).
        tzids.add('UTC')
    for tzid in sorted(tzids):
        calendar.add_component(_vtimezone(tzid, now.year - 1, last.year + 1))
    for event in events:
        calendar.add_component(event)
    return calendar.to_ical()
