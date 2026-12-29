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
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useAuth } from '../../../contexts/AuthContext';
import config, { apiFetch } from '../../../config';
import { MailIcon } from '../../../components/Icons';
import { EmField, EmSelect } from '../../../components/vc/EntityModal';
import AdminV2Layout from '../AdminV2Layout';
import { CfgBadge, CfgFields, CfgGroup, CfgSection } from './CfgSection';

const defaults = { host: '', port: 587, security: 'starttls', sender: '', username: '', password: '' };

async function request(method, body) {
  const options = { method };
  if (body) {
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(body);
  }
  const response = await apiFetch(`${config.apiUrl}/api/report-email${method === 'POST' ? '/test' : ''}`, options);
  if (response.status === 204) return { configured: false };
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Check your email settings.');
  return data;
}

function EmailSettings() {
  const [saved, setSaved] = useState(null);
  const [form, setForm] = useState(defaults);
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [removing, setRemoving] = useState(false);

  const load = (data) => {
    setSaved(data);
    const { host, port, security, sender, username } = data;
    setForm(data.configured ? { host, port, security, sender, username, password: '' } : defaults);
  };

  useEffect(() => {
    let active = true;
    request('GET').then(data => { if (active) load(data); })
      .catch(() => { if (active) setError('Could not load email settings. Reload to try again.'); });
    return () => { active = false; };
  }, []);

  const change = ({ target: { name, value } }) => {
    setError('');
    setNotice('');
    setRemoving(false);
    setForm(current => {
      const next = { ...current, [name]: value };
      if (name === 'security' && [465, 587].includes(Number(current.port))) {
        next.port = value === 'tls' ? 465 : 587;
      }
      return next;
    });
  };

  const apply = async (method) => {
    setBusy(method);
    setNotice('');
    setError('');
    try {
      const result = await request(method, method === 'PUT' ? {
        ...form, host: form.host.trim(), username: form.username.trim(), port: Number(form.port),
      } : undefined);
      if (method !== 'POST') load(result);
      setNotice({
        PUT: 'Settings saved. Send a test email to check delivery.',
        POST: `Test email accepted by the server for ${saved.sender}. Check that inbox.`,
        DELETE: 'Email settings and daily deliveries removed.',
      }[method]);
    } catch (err) {
      setError(err.message || 'Could not reach the server.');
    } finally {
      setRemoving(false);
      setBusy('');
    }
  };

  if (!saved) return error ? <p className="em-error" role="alert">{error}</p> : <p className="cfg-loading">Loading email settings…</p>;
  const sameLogin = ['host', 'security', 'username', 'port'].every(key => String(form[key]) === String(saved[key]));
  const keepPassword = sameLogin && saved.has_password;
  const canTest = saved.configured && sameLogin && saved.sender === form.sender && !form.password;
  const input = (name, label, props = {}, hint) => (
    <EmField key={name} label={label} htmlFor={`mail-${name}`} hint={hint}>
      <input className="em-input" type="text" id={`mail-${name}`} name={name} value={form[name]}
        onChange={change} disabled={!!busy} autoCapitalize="none" spellCheck={false} {...props} />
    </EmField>
  );

  return (
    <form onSubmit={event => { event.preventDefault(); apply('PUT'); }}>
      <CfgSection title="Outgoing email" icon={<MailIcon size={16} />}
        subtitle="Use your email provider’s SMTP server to send PDF reports for this account."
        aside={<CfgBadge tone={saved.configured ? 'ok' : undefined}>{saved.configured ? 'Configured' : 'Not set up'}</CfgBadge>}
        actions={(
          <>
            {saved.configured && <button className="cfg-ghost danger" type="button" disabled={!!busy}
              onClick={() => setRemoving(!removing)}>Remove settings</button>}
            <button className="cfg-ghost" type="button" disabled={!canTest || !!busy} onClick={() => apply('POST')}>
              {busy === 'POST' ? 'Sending…' : 'Send test email'}
            </button>
            <button type="submit" className="em-submit" disabled={!!busy}>{busy === 'PUT' ? 'Saving…' : 'Save settings'}</button>
          </>
        )}>
        <CfgGroup title="Server" hint="Use STARTTLS on port 587 or TLS on port 465 unless your provider specifies another port.">
          <CfgFields>
            {input('host', 'SMTP host', { required: true, maxLength: 253, placeholder: 'smtp.example.com' })}
            <EmField label="Encryption" htmlFor="mail-security">
              <EmSelect id="mail-security" name="security" value={form.security} onChange={change} disabled={!!busy}>
                <option value="starttls">STARTTLS</option><option value="tls">TLS (SSL)</option>
              </EmSelect>
            </EmField>
            {input('port', 'Port', { type: 'number', required: true, min: 1, max: 65535 })}
          </CfgFields>
        </CfgGroup>
        <CfgGroup title="Sender" hint="The test goes to the sender address and contains no care data. Save changes before testing.">
          <CfgFields narrow>
            {input('sender', 'Sender email', { type: 'email', required: true, placeholder: 'name@example.com' })}
            {input('username', 'Username', { autoComplete: 'off', required: !!form.password, maxLength: 254 }, 'Leave both sign-in fields empty only for a relay without authentication.')}
            {input('password', 'Password', { type: 'password', autoComplete: 'new-password', maxLength: 1024,
              required: !!form.username.trim() && !keepPassword }, keepPassword
              ? 'Leave blank to keep the saved password.' : 'Use an app password if your provider requires one.')}
          </CfgFields>
        </CfgGroup>
        {error && <p className="em-error" role="alert">{error}</p>}
        {notice && <p className="cfg-note" role="status">{notice}</p>}
        {removing && <div className="cfg-actions">
          <p>Remove SMTP credentials and all daily report schedules for this account?</p>
          <button type="button" className="cfg-ghost" onClick={() => setRemoving(false)}>Cancel</button>
          <button type="button" className="cfg-ghost danger" disabled={!!busy} onClick={() => apply('DELETE')}>Confirm removal</button>
        </div>}
      </CfgSection>
      <p className="cfg-fine">Choose recipients and set up daily delivery in <Link className="cfg-link" to="/care/reports/builder">Report builder</Link>.</p>
    </form>
  );
}

export default function AdminV2Email() {
  const { user, hasReadAccess } = useAuth();
  return (
    <AdminV2Layout>
      <div className="admin-v2-page"><div className="cfg">
        {user?.is_system_admin && hasReadAccess ? <EmailSettings key={user.id} />
          : <p role="alert" className="em-error">Unlock a system administrator account to configure email.</p>}
      </div></div>
    </AdminV2Layout>
  );
}
