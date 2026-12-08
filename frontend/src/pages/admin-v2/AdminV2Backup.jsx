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
import { useState } from 'react';
import AdminV2Layout from './AdminV2Layout';
import { useAuth } from '../../contexts/AuthContext';
import { useAdminPatient } from '../../contexts/AdminPatientContext';
import { apiFetch } from '../../config';
import config from '../../config';
import { DatabaseIcon, UndoIcon, ChevronDownIcon } from '../../components/Icons';
import { EmField, EmSelect } from '../../components/vc/EntityModal';
import { CfgSection, CfgGroup } from './settings/CfgSection';
import '../../components/vc/entity-card.css';
import './AdminV2.css';
import './settings/settings-page.css';

// Keep an explicit sentinel so "no patient chosen" is a real row rather than
// a blank first option.
const NONE = '__none__';

// These keys are part of the portable backup format.
const BACKUP_LABELS = {
  patient: 'Care profile',
  patient_vital_ranges: 'Vital sign ranges',
  patient_env_ranges: 'Room condition ranges',
  patient_vent_pins: 'Pinned ventilator readings',
  patient_vent_pin_state: 'Ventilator pin settings',
};

const AdminV2Backup = () => {
  const { user } = useAuth();
  const { patients, loadingPatients, refreshPatients } = useAdminPatient();

  const [exportPatientId, setExportPatientId] = useState('');
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState('');
  const [exportSuccess, setExportSuccess] = useState('');

  const [restoreFile, setRestoreFile] = useState(null);
  const [restoring, setRestoring] = useState(false);
  const [restoreError, setRestoreError] = useState('');
  const [restoreResult, setRestoreResult] = useState(null);

  if (user && !user.is_system_admin) {
    return (
      <AdminV2Layout>
        <div className="admin-v2-page">
          <div className="cfg">
            <CfgSection icon={<DatabaseIcon size={16} />} title="Access Denied">
              <CfgGroup>
                <p className="cfg-empty">
                  Backup &amp; Restore is only available to system administrators.
                </p>
              </CfgGroup>
            </CfgSection>
          </div>
        </div>
      </AdminV2Layout>
    );
  }

  const activePatients = (patients || []).filter(p => p.is_active);

  const handleExport = async () => {
    setExportError('');
    setExportSuccess('');
    if (!exportPatientId) {
      setExportError('Choose a care profile to back up.');
      return;
    }
    setExporting(true);
    try {
      const res = await apiFetch(`${config.apiUrl}/api/backup/export/${exportPatientId}`);
      if (!res.ok) {
        const text = await res.text();
        let detail = text;
        try { detail = JSON.parse(text).detail || text; } catch { /* not JSON */ }
        throw new Error(detail || `Export failed (HTTP ${res.status})`);
      }
      // Pull suggested filename from Content-Disposition if present
      const disposition = res.headers.get('content-disposition') || '';
      const match = disposition.match(/filename="?([^"]+)"?/i);
      const filename = match ? match[1] : `shh-backup-${exportPatientId}.tar.gz`;

      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
      setExportSuccess(`Backup downloaded: ${filename}`);
    } catch (err) {
      setExportError(err.message || 'Export failed');
    } finally {
      setExporting(false);
    }
  };

  const handleRestore = async () => {
    setRestoreError('');
    setRestoreResult(null);
    if (!restoreFile) {
      setRestoreError('Choose a backup file (.tar.gz) to restore.');
      return;
    }
    setRestoring(true);
    let rejected = false;
    try {
      const formData = new FormData();
      formData.append('file', restoreFile);
      const res = await apiFetch(`${config.apiUrl}/api/backup/import`, {
        method: 'POST',
        body: formData,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        rejected = res.status >= 400 && res.status < 500 && res.status !== 408;
        throw new Error(data.detail || `Restore failed (HTTP ${res.status})`);
      }
      if (!Number.isInteger(data.new_patient_id) || data.new_patient_id <= 0) {
        throw new Error('The server returned an incomplete restore result.');
      }
      setRestoreResult(data);
      setRestoreFile(null);
      const fileInput = document.getElementById('restore-file-input');
      if (fileInput) fileInput.value = '';
      // A refresh failure must not turn a committed restore into a retry prompt.
      try { await refreshPatients?.(); } catch { /* The patient list can be reloaded. */ }
    } catch (err) {
      setRestoreError(rejected
        ? (err.message || 'Restore rejected')
        : `We couldn’t confirm that the restore finished. Check the care profiles before trying again to avoid creating a duplicate. ${err.message || ''}`);
    } finally {
      setRestoring(false);
    }
  };

  const totalRestored = restoreResult
    ? Object.values(restoreResult.inserted || {}).reduce((sum, n) => sum + (n || 0), 0)
    : 0;

  return (
    <AdminV2Layout>
      <div className="admin-v2-page">
        <div className="cfg cfg-cols">
          <CfgSection
            icon={<DatabaseIcon size={16} />}
            title="Export care profile"
            actions={
              <button type="button" className="em-submit" onClick={handleExport}
                      disabled={exporting || !exportPatientId}>
                {exporting ? 'Exporting…' : 'Download Backup'}
              </button>
            }
          >
            <CfgGroup>
              {exportError && <p className="em-error" role="alert">{exportError}</p>}
              {exportSuccess && <p className="em-success" role="status">{exportSuccess}</p>}

              <EmField
                label="Care profile"
                htmlFor="export-patient"
                hint="Includes the care records and attachments saved in this profile. Accounts, sign-in credentials, device pairing, and integration settings are configured separately."
              >
                <EmSelect
                  id="export-patient"
                  value={exportPatientId ? String(exportPatientId) : NONE}
                  onChange={(e) => setExportPatientId(e.target.value === NONE ? '' : e.target.value)}
                  disabled={loadingPatients || exporting}
                >
                  <option value={NONE}>Choose a care profile</option>
                  {activePatients.map(p => (
                    <option key={p.id} value={String(p.id)}>
                      {p.first_name} {p.last_name}{p.medical_record_number ? ` (MRN ${p.medical_record_number})` : ''}
                    </option>
                  ))}
                </EmSelect>
              </EmField>
            </CfgGroup>
          </CfgSection>

          <CfgSection
            icon={<UndoIcon size={16} />}
            title="Restore care profile"
            actions={
              <button type="button" className="em-submit" onClick={handleRestore}
                      disabled={restoring || !restoreFile}>
                {restoring ? 'Restoring…' : 'Restore From Backup'}
              </button>
            }
          >
            <CfgGroup>
              {restoreError && <p className="em-error" role="alert">{restoreError}</p>}
              {restoreResult && (
                <div className="em-success" role="status">
                  Restored as care profile #<strong>{restoreResult.new_patient_id}</strong>.
                  Inserted {totalRestored} rows across {Object.keys(restoreResult.inserted || {}).length} tables.
                  <details className="cfg-details">
                    <summary><ChevronDownIcon size={12} />Per-table breakdown</summary>
                    <ul className="cfg-kv">
                      {Object.entries(restoreResult.inserted || {}).map(([table, count]) => (
                        <li key={table}>{BACKUP_LABELS[table] || table.replaceAll('_', ' ')}<b>{count}</b></li>
                      ))}
                    </ul>
                  </details>
                </div>
              )}
              {restoreResult?.warnings?.length > 0 && (
                <div role="note">
                  <p>Review before using the restored profile:</p>
                  <ul>
                    {restoreResult.warnings.map((warning, index) => <li key={index}>{warning}</li>)}
                  </ul>
                </div>
              )}

              <EmField
                label="Backup file (.tar.gz)"
                htmlFor="restore-file-input"
                hint="Restoring creates a new care profile. Existing profiles are kept. Historical caregivers are matched by username, and unmatched entries are marked as imported. Grant caregiver access and reconnect devices after restoring."
              >
                <input
                  id="restore-file-input"
                  className="em-input"
                  type="file"
                  accept=".gz,.tar.gz,application/gzip,application/x-tar"
                  onChange={(e) => setRestoreFile(e.target.files?.[0] || null)}
                  disabled={restoring}
                />
              </EmField>
            </CfgGroup>
          </CfgSection>
        </div>
      </div>
    </AdminV2Layout>
  );
};

export default AdminV2Backup;
