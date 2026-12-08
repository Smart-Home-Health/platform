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
import AdminV2Layout from './AdminV2Layout';
import PatientGate from './components/PatientGate';
import { useAdminPatient } from '../../contexts/AdminPatientContext';
import AdminV2ReportsDayOverDay from './AdminV2ReportsDayOverDay';
import './AdminV2.css';
import './settings/settings-page.css';

const AdminV2Reports = () => {
  const { selectedPatient } = useAdminPatient();

  const renderContent = () => {
    if (!selectedPatient) {
      return <PatientGate message="Whose reports would you like to see?" />;
    }

    return <AdminV2ReportsDayOverDay patientId={selectedPatient.id} />;
  };

  return (
    <AdminV2Layout>
      <div className="admin-v2-page">
        <div className="cfg">
          {renderContent()}
        </div>
      </div>
    </AdminV2Layout>
  );
};

export default AdminV2Reports;
