"""Date type for Prism datasets.

Supports ISO 8601, US, and European date formats. The type stores
dates as Python date objects internally.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from core.errors import ParseError
from core.types.base import DataType

# Common date format patterns (month-first ordering, used by US locales)
_EXCEL_FIRST_SERIAL = 60
_EXCEL_LAST_SERIAL = 2958465  # 9999-12-31

DATE_FORMATS: list[str] = [
    "%Y-%m-%d",       # 2026-09-08 (ISO 8601)
    "%Y/%m/%d",       # 2026/09/08
    "%m/%d/%Y",       # 09/08/2026 (US)
    "%d/%m/%Y",       # 08/09/2026 (EU)
    "%m-%d-%Y",       # 09-08-2026
    "%d-%m-%Y",       # 08-09-2026
    "%d.%m.%Y",       # 08.09.2026 (DE/PL/RU)
    "%B %d, %Y",      # September 8, 2026
    "%b %d, %Y",      # Sep 8, 2026
    "%d %B %Y",       # 8 September 2026
    "%d %b %Y",       # 8 Sep 2026
    "%Y%m%d",         # 20260908
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
]

# Locales that write the month before the day.
MONTH_FIRST_LOCALES = frozenset({"en_US", "en_PH", "en_CA"})

_DAY_FIRST_FORMATS: list[str] = [
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d.%m.%Y",
    "%d-%m-%Y",
    "%Y/%m/%d",
    "%m/%d/%Y",
    "%m-%d-%Y",
] + [f for f in DATE_FORMATS if "/" not in f and "-" not in f[:6] and "." not in f] + [
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
]


class DateType(DataType):
    """A calendar date (year, month, day) without time component."""

    def __init__(self, locale: str = "en_US") -> None:
        self._locale = locale
        # Month-first only where that is the convention; everyone else day-first.
        if locale in MONTH_FIRST_LOCALES or locale == "en":
            self._preferred_formats = DATE_FORMATS
        else:
            self._preferred_formats = list(dict.fromkeys(_DAY_FIRST_FORMATS))

    @property
    def name(self) -> str:
        return "date"

    @property
    def locale(self) -> str:
        return self._locale

    def parse(self, value: str) -> date:
        if not isinstance(value, str):
            raise ParseError(f"Cannot parse non-string value: {value!r}")

        cleaned = value.strip()
        if not cleaned:
            raise ParseError("Cannot parse empty string as date")

        # Try Excel serial number (integer >= 60 is a date serial). Excel's last date,
        # 9999-12-31, is serial 2958465; a bigger integer (an account number, a
        # population) is not a date, and timedelta would overflow on it.
        try:
            serial = int(cleaned)
        except ValueError:
            serial = None
        if serial is not None and _EXCEL_FIRST_SERIAL <= serial <= _EXCEL_LAST_SERIAL:
            from datetime import timedelta

            # Excel epoch: 1899-12-30 (the -1 accounts for the leap year bug)
            excel_epoch = date(1899, 12, 30)
            return excel_epoch + timedelta(days=serial)

        # Try each format
        for fmt in self._preferred_formats:
            try:
                dt = datetime.strptime(cleaned, fmt)  # noqa: DTZ007 - date-only value
                return dt.date()
            except ValueError:
                continue

        raise ParseError(
            f"Cannot parse '{value}' as date (locale={self._locale})"
        )

    def format(self, value: date) -> str:
        """Format a date as ISO 8601 by default."""
        if isinstance(value, date) and not isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, datetime):
            return value.date().isoformat()
        return str(value)

    def validate(self, value: Any) -> bool:
        return isinstance(value, date) and not isinstance(value, datetime)

    def eq(self, a: date, b: date) -> bool:
        return a == b

    def lt(self, a: date, b: date) -> bool:
        return a < b

    def gt(self, a: date, b: date) -> bool:
        return a > b