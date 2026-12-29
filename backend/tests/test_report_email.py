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
from secrets import token_urlsafe

import pytest

URL = '/api/report-email'
SMTP = dict(host='mail.example.com', port=587, security='starttls',
            sender='hub@example.com', username='family', password=token_urlsafe(24))


def test_smtp_is_account_scoped_and_write_only(admin_client, account, db_session):
    assert admin_client.get(URL).json() == {'configured': False}
    result = admin_client.put(URL, json=SMTP)
    assert result.status_code == 200
    assert result.json() == admin_client.get(URL).json() == {
        **{k: v for k, v in SMTP.items() if k != 'password'},
        'configured': True, 'has_password': True,
    }
    from models import ReportMailSettings
    db_session.expire_all()
    row = db_session.get(ReportMailSettings, account.id)
    assert row.password_ciphertext and SMTP['password'] not in row.password_ciphertext
    old_ciphertext = row.password_ciphertext
    assert admin_client.put(URL, json={**SMTP, 'password': '', 'sender': 'new@example.com'}).is_success
    assert db_session.get(ReportMailSettings, account.id).password_ciphertext == old_ciphertext
    assert admin_client.put(URL, json={**SMTP, 'password': '', 'host': 'other.example.com'}).status_code == 422
    assert admin_client.get(URL).json()['host'] == SMTP['host']
    assert admin_client.delete(URL).status_code == 204
    assert admin_client.get(URL).json() == {'configured': False}


@pytest.mark.parametrize('client_name', ['limited_client', 'account_client'])
def test_admin_only(client_name, request):
    client = request.getfixturevalue(client_name)
    for response in (client.get(URL), client.put(URL, json=SMTP), client.delete(URL), client.post(URL+'/test')):
        assert response.status_code == 403


@pytest.mark.parametrize('bad', [dict(host='https://mail.example.com'), dict(security='none'),
                                 dict(port=0), dict(password='x' * 1030), dict(username=''),
                                 dict(sender='one@example.com,other@example.com')])
def test_invalid_settings_do_not_echo_secrets(admin_client, bad):
    payload = {**SMTP, **bad}
    result = admin_client.put(URL, json=payload)
    assert result.status_code == 422
    assert payload['password'] not in result.text


def test_test_message_uses_only_saved_sender(admin_client, monkeypatch):
    from unittest.mock import MagicMock
    smtp = MagicMock()
    monkeypatch.setattr('smtplib.SMTP', smtp)
    assert admin_client.post(URL+'/test').status_code == 409
    assert admin_client.put(URL, json=SMTP).is_success
    assert admin_client.post(URL+'/test').json() == {'sent': True}
    conn = smtp.return_value.__enter__.return_value
    assert [call[0] for call in conn.method_calls] == ['starttls', 'login', 'send_message']
    assert conn.starttls.call_args.kwargs['context'].check_hostname
    conn.login.assert_called_once_with(SMTP['username'], SMTP['password'])
    msg = conn.send_message.call_args.args[0]
    assert msg['To'] == SMTP['sender'] == msg['From'] and not list(msg.iter_attachments())
    conn.starttls.side_effect = OSError('private server response')
    error = admin_client.post(URL+'/test')
    assert error.status_code == 502 and 'private' not in error.text
    assert conn.send_message.call_count == 1
