"""Small date helpers shared by the scheduling engine."""
import calendar
from datetime import date


def month_bounds(year, month):
    """First and last date of the given month."""
    first = date(year, month, 1)
    last = date(year, month, calendar.monthrange(year, month)[1])
    return first, last


def month_dates(year, month):
    first, last = month_bounds(year, month)
    current = first
    while current <= last:
        yield current
        current = date.fromordinal(current.toordinal() + 1)


def iso_week_key(day):
    iso = day.isocalendar()
    return (iso[0], iso[1])
