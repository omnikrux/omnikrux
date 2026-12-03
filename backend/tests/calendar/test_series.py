from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from omnikrux.calendar.providers import EventIn, ProviderError, shifted_series

BERLIN = ZoneInfo("Europe/Berlin")


def local(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=BERLIN)


def edit(start: datetime, end: datetime) -> EventIn:
    return EventIn(title="x", start=start, end=end, all_day=False)


def test_a_move_within_the_local_day_is_allowed_though_utc_is_the_day_before():
    occurrence = local(2026, 6, 10, 0, 30)
    assert occurrence.astimezone(UTC).day == 9
    master = local(2026, 6, 1, 0, 30)
    data = edit(local(2026, 6, 10, 1, 30), local(2026, 6, 10, 2, 30))
    start, end, shift = shifted_series(occurrence, master, data, BERLIN)
    assert (start, end, shift) == (
        local(2026, 6, 1, 1, 30),
        local(2026, 6, 1, 2, 30),
        timedelta(hours=1),
    )


def test_a_move_to_the_previous_local_day_is_refused():
    occurrence = local(2026, 6, 10, 0, 30)
    data = edit(local(2026, 6, 9, 23, 30), local(2026, 6, 10, 0, 30))
    with pytest.raises(ProviderError) as err:
        shifted_series(occurrence, local(2026, 6, 1, 0, 30), data, BERLIN)
    assert err.value.code == "series_move"


def test_the_end_keeps_its_local_length_across_a_clock_change():
    occurrence = local(2026, 10, 24, 23, 0)  # runs to 03:00 on the 25th, 5 hours of UTC
    data = edit(local(2026, 10, 24, 23, 30), local(2026, 10, 25, 3, 30))
    start, end, _ = shifted_series(occurrence, local(2026, 10, 3, 23, 0), data, BERLIN)
    assert start == local(2026, 10, 3, 23, 30)
    assert end == local(2026, 10, 4, 3, 30)
