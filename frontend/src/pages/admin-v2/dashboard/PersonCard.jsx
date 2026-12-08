/*
 * Smart Home Health
 * Copyright (C) 2026 John Carty
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU Affero General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU Affero General Public License for more details.
 *
 * You should have received a copy of the GNU Affero General Public License
 * along with this program.  If not, see <https://www.gnu.org/licenses/>.
 */
import { useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import * as Dialog from '@radix-ui/react-dialog';
import {
  AlertIcon, CalendarIcon, CameraIcon, ChecklistIcon, ClipboardListIcon,
  MoreHorizontalIcon, ProfileIcon, XIcon,
} from '../../../components/Icons';
import PersonAvatar from '../../../components/vc/PersonAvatar';
import { useAdminPatient } from '../../../contexts/AdminPatientContext';
import { displayName } from '../../../utils/person';
import { parseScheduleTimestamp } from '../../../utils/timezone';
import { ageFrom } from '../care-profile/careProfileFormat';
import { DASHBOARD_CATEGORIES } from './dashboardCategories';

const sections = [
  { name: 'Details', path: '/care/profile', Icon: ProfileIcon },
  { name: 'Diary', path: '/care/diary', permission: 'vitals.read', Icon: ClipboardListIcon },
  { name: 'Calendar', path: '/care/calendar', permission: 'calendar.read', Icon: CalendarIcon },
  { name: 'Schedule', path: '/care/schedule', Icon: ChecklistIcon },
];

function ReadingTime({ timestamp }) {
  const date = parseScheduleTimestamp(timestamp);
  if (!date) return null;
  const now = new Date();
  const showDate = date.toDateString() !== now.toDateString();
  const label = date.toLocaleString(undefined, {
    ...(showDate && { month: 'short', day: 'numeric' }),
    ...(date.getFullYear() !== now.getFullYear() && { year: 'numeric' }),
    hour: 'numeric', minute: '2-digit',
  });
  return <time className="people-reading-time" dateTime={date.toISOString()} title={date.toLocaleString()}>
    Last {label}
  </time>;
}

function Readings({ name, hasPulseOx, reading, href, onNavigate }) {
  const spo2 = reading?.spo2;
  const bpm = reading?.bpm;
  const offline = spo2 === -1 || bpm === -1;
  const hasOxygen = Number.isFinite(spo2) && spo2 !== -1;
  const hasPulse = Number.isFinite(bpm) && bpm !== -1;
  const hasSample = hasOxygen || hasPulse || offline;

  return <div className="people-vitals">
    {hasSample || hasPulseOx ? (
      <Link className="people-readings" to={href} onClick={onNavigate} title={`Open live view for ${name}`}>
        {hasOxygen && <span className="people-measure" data-alert={reading.spo2_alarm === true}>
          <small>SpO₂</small> <strong>{spo2}%</strong>
        </span>}
        {hasPulse && <span className="people-measure" data-alert={reading.bpm_alarm === true}>
          <strong>{bpm}</strong> <small>BPM</small>
        </span>}
        {offline && <span className="people-vitals-empty">Sensor offline</span>}
        {!hasSample && <span className="people-vitals-empty">Waiting for readings</span>}
      </Link>
    ) : <span className="people-vitals-empty">No vitals displayed</span>}
    {hasSample && <ReadingTime timestamp={reading.ts} />}
  </div>;
}

function ProfileAlerts({ reading, count, canOpen, href, onNavigate }) {
  const labels = [];
  if (reading?.spo2_alarm === true) labels.push('SpO₂ alert');
  if (reading?.bpm_alarm === true) labels.push('Heart rate alert');
  if (!labels.length && (reading?.alarm === true || reading?.alarm1 === true || reading?.alarm2 === true)) {
    labels.push('Monitor alert');
  }
  if (count > 0) labels.push(`${count} ${count === 1 ? 'alert' : 'alerts'} to review`);
  if (!labels.length) return null;
  const content = <><AlertIcon size={15} /><span>{labels.join(' · ')}</span></>;
  return canOpen
    ? <Link className="people-alert" to={href} onClick={onNavigate}>{content}</Link>
    : <div className="people-alert">{content}</div>;
}

export default function PersonCard({ patient, reading, hasReadAccess, user, onCamera }) {
  const { setPatientId, selectedPatient } = useAdminPatient();
  const [menuOpen, setMenuOpen] = useState(false);
  const triggerRef = useRef(null);
  const name = displayName(patient) || 'Care profile';
  const dob = patient.date_of_birth?.slice(0, 10);
  const age = dob ? ageFrom(`${dob}T00:00:00`) : null;
  const active = patient.status ? patient.status === 'active' : patient.is_active;
  const profileQuery = `?patient=${encodeURIComponent(patient.id)}`;
  const canRead = permission => hasReadAccess && (user?.is_system_admin || user?.permissions?.includes(permission));

  function openMenu(event) {
    triggerRef.current = event.currentTarget;
    setMenuOpen(true);
  }

  // Keep ordinary navigation in sync with the profile picker. New-tab and
  // modified clicks use the profile in the URL and leave this tab alone.
  function selectForLink(event) {
    if (event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey
        && selectedPatient?.id !== patient.id) {
      setPatientId(patient.id);
    }
  }

  return <article className="people-card" aria-label={name}>
    <div className="people-card-head">
      <PersonAvatar kind="patient" id={patient.id} seed={patient.avatar_seed}
        photo={patient.avatar_photo} name={name} size={32} decorative />
      <div className="people-identity">
        <h2 className="people-name">
          <button type="button" onClick={openMenu} aria-haspopup="dialog" aria-expanded={menuOpen}>{name}</button>
        </h2>
        <p className="people-meta">
          <span>{age == null ? 'Age unknown' : `Age ${age}`}</span>
          <span className="people-status" data-active={Boolean(active)}>{active ? 'Active' : 'Inactive'}</span>
          {patient.care_area && <span>{patient.care_area}</span>}
        </p>
      </div>
      {hasReadAccess && patient.has_camera && <button type="button" className="people-camera"
        onClick={() => onCamera(patient)} aria-label={`Open camera for ${name}`} title={patient.camera_name || 'Live camera'}>
        <CameraIcon size={18} />
      </button>}
      <button type="button" className="people-more" aria-label={`Open sections for ${name}`}
        aria-haspopup="dialog" aria-expanded={menuOpen} onClick={openMenu}><MoreHorizontalIcon size={19} /></button>
    </div>
    {hasReadAccess
      ? <Readings name={name} hasPulseOx={patient.has_pulse_ox} reading={reading} href={`/live${profileQuery}`} onNavigate={selectForLink} />
      : <div className="people-vitals"><span className="people-vitals-empty">No vitals displayed</span></div>}
    {hasReadAccess && <ProfileAlerts reading={reading} count={patient.unreviewed_alerts}
      canOpen={canRead('monitoring.read')} href={`/care/monitoring${profileQuery}`} onNavigate={selectForLink} />}
    <div className="people-counts">
      {DASHBOARD_CATEGORIES.map(({ key, label, path }) => {
        const count = hasReadAccess ? patient.due_counts?.[key] : null;
        const overdue = hasReadAccess && patient.overdue_counts?.[key] > 0;
        return <Link key={key} to={path + profileQuery} onClick={selectForLink}
          className="people-count" data-state={overdue ? 'overdue' : count > 0 ? 'due' : 'idle'}
          title={overdue ? `${patient.overdue_counts[key]} overdue` : undefined}>
          <strong>{count ?? '—'}</strong><span>{label}</span>
        </Link>;
      })}
    </div>
    <Dialog.Root open={menuOpen} onOpenChange={setMenuOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="em-overlay" />
        <Dialog.Content className="em-panel people-sheet" onCloseAutoFocus={event => {
          event.preventDefault();
          triggerRef.current?.focus({ preventScroll: true });
        }}>
          <div className="em-head">
            <Dialog.Title className="em-title">{name}</Dialog.Title>
            <Dialog.Close className="em-close" aria-label="Close"><XIcon size={18} /></Dialog.Close>
          </div>
          <Dialog.Description className="people-sheet-prompt">Open a section</Dialog.Description>
          <div className="people-menu-grid">
            {sections.filter(({ permission }) => !permission || canRead(permission)).map(({ name: label, path, Icon }) => (
              <Link key={path} className="people-menu-link" to={path + profileQuery} onClick={selectForLink}>
                <Icon size={18} />{label}
              </Link>
            ))}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  </article>;
}
