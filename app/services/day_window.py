"""
Module: day_window.py

Description:
    Groups timestamps into calendar days for the admin charts, in the admin's
    own time zone (sent as a UTC offset, like the browser reports it).

Author: ChamathDilshanC
Created: 2026-12-28
Last Modified: 2026-12-28
"""

import datetime as dt


class DayWindow:
    """The last `days` calendar days, today included.

    Args:
        days: How many days.
        utc_offset_minutes: The viewer's offset from UTC, e.g. 330 for Colombo.
        now: The current time (timezone-aware).
    """

    def __init__(self, days: int, utc_offset_minutes: int, now: dt.datetime) -> None:
        self._zone = dt.timezone(dt.timedelta(minutes=utc_offset_minutes))
        today = now.astimezone(self._zone).date()
        first = today - dt.timedelta(days=days - 1)
        self.dates = [first + dt.timedelta(days=index) for index in range(days)]
        self.start = dt.datetime.combine(first, dt.time.min, self._zone).astimezone(dt.UTC)

    def date_of(self, moment: dt.datetime) -> dt.date:
        """Return the viewer's calendar date of a moment."""
        return moment.astimezone(self._zone).date()
