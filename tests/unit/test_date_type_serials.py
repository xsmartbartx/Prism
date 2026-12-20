"""Excel serial numbers are dates only inside Excel's own date range."""

from __future__ import annotations

from datetime import date

import pytest

from core.errors import ParseError
from core.types import DateType


def test_serial_inside_excels_range_is_a_date() -> None:
    assert DateType().parse("45000") == date(2023, 3, 15)
    assert DateType().parse("2958465") == date(9999, 12, 31)


@pytest.mark.parametrize("value", ["2958466", "99999999", "12345678901", "10" * 40])
def test_integers_past_excels_last_date_are_not_dates(value: str) -> None:
    with pytest.raises(ParseError):
        DateType().parse(value)


def test_compact_yyyymmdd_is_reachable() -> None:
    """Before the range check, the serial branch overflowed and hid this format."""
    assert DateType().parse("20260908") == date(2026, 9, 8)
