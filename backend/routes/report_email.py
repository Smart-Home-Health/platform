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
"""Administrative SMTP settings, kept out of the generic settings API."""
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator
from sqlalchemy.orm import Session

from crud.users import create_audit_log
from db import get_db
from dependencies import require_report_admin
from models.reporting import ReportMailSettings
from models.users import User
from report_mail import deliver, mailbox, password_cipher, require_mail_settings

router = APIRouter(prefix='/api/report-email', tags=['report email'])


class MailInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    host: str = Field(max_length=253, pattern=r'^[a-zA-Z0-9][a-zA-Z0-9.-]*$')
    port: int = Field(strict=True, ge=1, le=65535)
    security: Literal['starttls', 'tls']
    sender: str
    username: str = Field(default='', max_length=254, pattern=r'^[ -~]*$')
    password: SecretStr = Field(default=SecretStr(''), max_length=1024)

    @field_validator('sender')
    @classmethod
    def single_address(cls, value):
        return mailbox(value)


def _public(row):
    if row is None:
        return {'configured': False}
    return dict(configured=True, host=row.host, port=row.port, security=row.security,
                sender=row.sender, username=row.username, has_password=bool(row.password_ciphertext))


@router.get('')
def read_mail(user: User = Depends(require_report_admin), db: Session = Depends(get_db)):
    return _public(db.get(ReportMailSettings, user.account_id))


@router.put('')
def save_mail(body: Any = Body(...), user: User = Depends(require_report_admin), db: Session = Depends(get_db)):
    # The default 422 handler echoes rejected input, including a malformed password.
    try:
        config = MailInput.model_validate(body)
    except ValidationError:
        raise HTTPException(422, 'Check the SMTP host, port, encryption, sender and credentials.') from None
    row = db.get(ReportMailSettings, user.account_id, with_for_update=True)
    destination = (config.host.lower(), config.port, config.security, config.username.strip())
    password = config.password.get_secret_value()
    if password and not config.username.strip():
        raise HTTPException(422, 'Enter the SMTP username with the password.')
    if config.username.strip() and not password and (
        not row or not row.password_ciphertext or
        destination != (row.host, row.port, row.security, row.username)
    ):
        raise HTTPException(422, 'Enter the password for this SMTP server and username.')

    if row is None:
        row = ReportMailSettings(account_id=user.account_id)
        db.add(row)
    row.host, row.port, row.security, row.username = destination
    row.sender = config.sender
    if not row.username:
        row.password_ciphertext = None
    elif password:
        row.password_ciphertext = password_cipher(row).encrypt(password.encode()).decode()
    create_audit_log(db, user.id, 'report_email.configured')
    return _public(row)


@router.delete('', status_code=204)
def remove_mail(user: User = Depends(require_report_admin), db: Session = Depends(get_db)):
    row = db.get(ReportMailSettings, user.account_id)
    if row is not None:
        db.delete(row)
        create_audit_log(db, user.id, 'report_email.removed')


@router.post('/test')
def test_mail(user: User = Depends(require_report_admin), db: Session = Depends(get_db)):
    settings = require_mail_settings(db, user.account_id)
    deliver(settings, settings.sender)
    return {'sent': True}
