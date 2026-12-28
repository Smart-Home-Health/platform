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
"""TLS-only outbound report mail. Never accept a message or attachment from HTTP."""
import base64
import json
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from email_validator import validate_email
from fastapi import HTTPException

from models.reporting import ReportMailSettings


def mailbox(address: str) -> str:
    # Directory addresses are free text. Never interpret them as a list of headers.
    return validate_email(address.strip(), allow_display_name=False, allow_smtputf8=False,
                          check_deliverability=False).ascii_email


def password_cipher(row: ReportMailSettings) -> Fernet:
    # Bind each secret to its account and destination, separate from session signing.
    context = json.dumps(['report-mail-v1', row.account_id, row.host, row.port,
                          row.security, row.username]).encode()
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=context).derive(
        os.environ['JWT_SECRET_KEY'].encode())
    return Fernet(base64.urlsafe_b64encode(key))


def require_mail_settings(db, account_id):
    settings = db.get(ReportMailSettings, account_id)
    if settings is None:
        raise HTTPException(409, 'Set up email in Configuration first.')
    return settings


def deliver(settings: ReportMailSettings, recipient: str, pdf: bytes | None = None):
    message = EmailMessage()
    message['From'] = mailbox(settings.sender)
    message['To'] = mailbox(recipient)
    message['Date'] = formatdate(localtime=False)
    message['Message-ID'] = make_msgid(domain=message['From'].addresses[0].domain)
    if pdf is None:
        message['Subject'] = 'Smart Home Health email test'
        message.set_content('Your email settings work. This test contains no care data.')
    else:
        message['Subject'] = 'Smart Home Health report'
        message.set_content('Your requested report is attached. Please keep it private.')
        message.add_attachment(pdf, maintype='application', subtype='pdf', filename='report.pdf')

    try:
        if settings.username:
            password = password_cipher(settings).decrypt(settings.password_ciphertext or '').decode()
        context = ssl.create_default_context()
        if settings.security == 'tls':
            connection = smtplib.SMTP_SSL(settings.host, settings.port, timeout=15, context=context)
        elif settings.security == 'starttls':
            connection = smtplib.SMTP(settings.host, settings.port, timeout=15)
        else:
            raise HTTPException(409, 'Select a secure SMTP connection.')
        with connection as smtp:
            if settings.security == 'starttls':
                smtp.starttls(context=context)
            if settings.username:
                smtp.login(settings.username, password)
            smtp.send_message(message)
    except InvalidToken:
        raise HTTPException(409, 'Please re-enter the SMTP password in Configuration.') from None
    except smtplib.SMTPAuthenticationError:
        raise HTTPException(502, 'SMTP sign-in failed. Check your username and app password.') from None
    except (OSError, ValueError, smtplib.SMTPException):
        # Server responses may contain recipient details or credentials.
        raise HTTPException(502, 'Could not confirm delivery. Check the SMTP server, TLS and addresses.') from None
