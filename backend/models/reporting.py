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
"""Delivery configuration is private to an account, not a portable care record."""
from sqlalchemy import JSON, Column, Date, ForeignKey, Integer, String, Text, Time, UniqueConstraint

from schemas import Base


class ReportMailSettings(Base):
    __tablename__ = 'report_mail_settings'

    account_id = Column(Integer, ForeignKey('accounts.id', ondelete='CASCADE'), primary_key=True)
    host = Column(String(253), nullable=False)
    port = Column(Integer, nullable=False)
    security = Column(String(10), nullable=False)
    sender = Column(String(254), nullable=False)
    username = Column(String(254), nullable=False)
    password_ciphertext = Column(Text)


class ReportSchedule(Base):
    __tablename__ = 'report_schedules'
    __table_args__ = (UniqueConstraint('patient_id', 'recipient_kind', 'recipient_id', 'send_time',
                                      name='uq_report_delivery_time'),)

    id = Column(Integer, primary_key=True)
    account_id = Column(Integer, ForeignKey('report_mail_settings.account_id', ondelete='CASCADE'), nullable=False)
    patient_id = Column(Integer, ForeignKey('patients.id', ondelete='CASCADE'), nullable=False)
    created_by = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    recipient_kind = Column(String(12), nullable=False)
    recipient_id = Column(Integer, nullable=False)
    # Pin the approved address without retaining a second copy after removal.
    address_digest = Column(String(64), nullable=False)
    sections = Column(JSON, nullable=False)
    presentation = Column(String(8), nullable=False)
    days_back = Column(Integer, nullable=False)
    start_time = Column(Time, nullable=False)
    end_time = Column(Time, nullable=False)
    send_time = Column(Time, nullable=False)
    first_date = Column(Date, nullable=False)
    last_date = Column(Date)
    last_status = Column(String(10))
