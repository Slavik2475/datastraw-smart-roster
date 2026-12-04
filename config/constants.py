"""Shared constants (kept out of app models to avoid import cycles)."""

# ISO weekday numbering: Monday = 0 ... Sunday = 6. This matches
# ``datetime.date.weekday()`` and ISO calendar weeks used by the scheduler.
WEEKDAY_NAMES = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]
WEEKDAY_CHOICES = [(index, name) for index, name in enumerate(WEEKDAY_NAMES)]

SATURDAY = 5
SUNDAY = 6
