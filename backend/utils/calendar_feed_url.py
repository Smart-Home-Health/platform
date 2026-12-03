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
"""Calendar feed URL and access-log redaction for requests to retired bearer URLs."""
import logging
from urllib.parse import unquote

FEED_PREFIX = '/api/calendar-feed/'
FEED_PATH = FEED_PREFIX + 'care.ics'


class CalendarFeedLogFilter(logging.Filter):
    """Remove the bearer URL from Uvicorn's request-target argument."""
    def filter(self, record):
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            if FEED_PREFIX in unquote(args[2]):
                record.args = (*args[:2], FEED_PREFIX + '[private]', *args[3:])
        return True
