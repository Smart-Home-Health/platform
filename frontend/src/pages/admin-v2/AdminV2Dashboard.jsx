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
import { useCallback, useEffect, useRef, useState } from 'react';
import AdminV2Layout from './AdminV2Layout';
import CreateCareProfileDialog from './directory/CreateCareProfileDialog';
import PersonCard from './dashboard/PersonCard';
import { DASHBOARD_CATEGORIES } from './dashboard/dashboardCategories';
import { useAdminPatient } from '../../contexts/AdminPatientContext';
import { useAuth } from '../../contexts/AuthContext';
import { PatientsIcon, PlusIcon } from '../../components/Icons';
import CameraLiveModal from '../../components/CameraLiveModal';
import config, { apiFetch } from '../../config';
import '../../components/vc/entity-card.css';
import './AdminV2.css';
import './vc-dashboard.css';

function PeopleDashboard({ user, hasReadAccess }) {
  const { refreshPatients } = useAdminPatient();
  const canUseHubStream = Boolean(user?.is_system_admin);
  const canCreateProfile = hasReadAccess && (user?.is_system_admin || user?.permissions?.includes('patients.create'));
  const [creatingProfile, setCreatingProfile] = useState(false);
  const [dashboard, setDashboard] = useState(null);
  const [error, setError] = useState('');
  const [readings, setReadings] = useState({});
  const [cameraProfile, setCameraProfile] = useState(null);
  const summaryRequest = useRef(null);

  const refreshSummary = useCallback(async () => {
    summaryRequest.current?.abort();
    const controller = new AbortController();
    summaryRequest.current = controller;
    try {
      const path = hasReadAccess ? '/api/dashboard/summary' : '/api/patients?active_only=true';
      const response = await apiFetch(config.apiUrl + path, { signal: controller.signal });
      if (!response.ok) throw new Error('Could not load the dashboard.');
      const result = await response.json();
      if (controller.signal.aborted) return;

      const next = hasReadAccess ? result : { patients: result };
      if (next?.error || !Array.isArray(next?.patients)) throw new Error('Dashboard data unavailable');
      setDashboard(next);
      setError('');
    } catch {
      if (!controller.signal.aborted) setError('Could not refresh the dashboard.');
    }
  }, [hasReadAccess]);

  useEffect(() => {
    refreshSummary();
    const timer = hasReadAccess ? setInterval(refreshSummary, 60000) : null;
    return () => {
      clearInterval(timer);
      summaryRequest.current?.abort();
    };
  }, [refreshSummary, hasReadAccess]);

  useEffect(() => {
    if (!hasReadAccess) return;
    const controller = new AbortController();
    let pushVersion = 0;
    let lastPush = 0;
    let polling = false;
    async function fetchReadings() {
      if (polling) return;
      polling = true;
      const version = pushVersion;
      try {
        const response = await apiFetch(config.apiUrl + '/api/dashboard/patient-readings', { signal: controller.signal });
        if (response.ok) {
          const snapshot = await response.json();
          // A sensor update can arrive while this older snapshot is in flight.
          if (!controller.signal.aborted && version === pushVersion) setReadings(snapshot);
        }
      } catch {
        // Keep the last reading and its original timestamp until the next update.
      } finally {
        polling = false;
      }
    }
    fetchReadings();
    const timer = setInterval(() => {
      if (Date.now() - lastPush >= 8000) fetchReadings();
    }, 8000);
    // The hub stream carries every reader. Caregivers with profile grants use
    // the scoped readings endpoint for every update.
    const socket = canUseHubStream ? new WebSocket(config.wsUrl) : null;
    function handleMessage(event) {
      let message;
      try { message = JSON.parse(event.data); } catch { return; }
      if (message?.type === 'sensor_update' && message.state?.patient_readings) {
        pushVersion++;
        lastPush = Date.now();
        setReadings(message.state.patient_readings);
      } else if (message?.type === 'alarm_update') {
        // This notification has no profile ID. Read each person's own alarm state.
        fetchReadings();
      } else if (message?.type === 'due_counts_changed' || message?.type === 'alert_acknowledged') {
        refreshSummary();
      }
    }
    if (socket) socket.onmessage = handleMessage;
    return () => {
      controller.abort();
      clearInterval(timer);
      if (socket) {
        socket.onmessage = null;
        socket.close();
      }
    };
  }, [hasReadAccess, canUseHubStream, refreshSummary]);

  const profiles = dashboard?.patients || [];
  const title = dashboard ? `People (${profiles.length})` : 'People';
  return (
    <AdminV2Layout dashboardTitle={title}>
      <div className="admin-v2-dashboard">
        {hasReadAccess && (
          <dl className="people-totals" aria-label="Total due">
            {DASHBOARD_CATEGORIES.map(({ key, label }) => (
              <div key={key}>
                <dt>{label}</dt>
                <dd>{dashboard?.summary?.[`${key}_due`] ?? '—'}</dd>
              </div>
            ))}
          </dl>
        )}

        {error && (
          <div className="em-error ec-page-alert em-alert-row" role="alert">
            <span>{error}</span>
            <button type="button" className="em-submit" onClick={refreshSummary}>Retry</button>
          </div>
        )}
        {!dashboard && !error && <p className="admin-v2-loading" role="status">Loading care profiles…</p>}
        {dashboard && profiles.length === 0 && (
          <div className="admin-v2-empty-state">
            <PatientsIcon size={48} />
            <h2>{canCreateProfile ? 'No care profiles yet' : 'No care profiles available'}</h2>
            {canCreateProfile && (
              <>
                <p>Add a care profile for yourself or someone you support.</p>
                <button type="button" className="em-submit" onClick={() => setCreatingProfile(true)}>
                  <PlusIcon size={16} /> Add care profile
                </button>
              </>
            )}
          </div>
        )}
        {profiles.length > 0 && (
          <div className="people-grid">
            {profiles.map(patient => (
              <PersonCard key={patient.id} patient={patient} reading={readings[patient.id]}
                hasReadAccess={hasReadAccess} user={user} onCamera={setCameraProfile} />
            ))}
          </div>
        )}
        {creatingProfile && canCreateProfile && (
          <CreateCareProfileDialog open onOpenChange={setCreatingProfile} onCreated={() => {
            refreshPatients();
            refreshSummary();
          }} />
        )}
        {cameraProfile && (
          <CameraLiveModal patientId={cameraProfile.id} patientName={cameraProfile.name}
            onClose={() => setCameraProfile(null)} />
        )}
      </div>
    </AdminV2Layout>
  );
}

export default function AdminV2Dashboard() {
  const { user, hasReadAccess } = useAuth();
  return <PeopleDashboard key={`${user?.id}-${hasReadAccess}`} user={user} hasReadAccess={hasReadAccess} />;
}
