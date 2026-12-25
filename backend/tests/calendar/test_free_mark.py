"""C20: an event its owner marked "free" does not make them busy."""

from datetime import UTC, datetime

import icalendar

from omnikrux.calendar.providers.caldav import _event_of
from omnikrux.calendar.providers.google import parse_event as google_event
from omnikrux.calendar.providers.graph import parse_event as graph_event


def test_google_transparent_is_free():
    edge = {"dateTime": "2026-12-28T10:00:00Z"}
    raw = {"id": "a", "start": edge, "end": {"dateTime": "2026-12-28T11:00:00Z"}}
    assert google_event(raw).free is False
    assert google_event(raw | {"transparency": "opaque"}).free is False
    assert google_event(raw | {"transparency": "transparent"}).free is True


def test_graph_show_as_free_is_free():
    raw = {
        "id": "a",
        "start": {"dateTime": "2026-12-28T10:00:00", "timeZone": "UTC"},
        "end": {"dateTime": "2026-12-28T11:00:00", "timeZone": "UTC"},
    }
    assert graph_event(raw).free is False
    assert graph_event(raw | {"showAs": "busy"}).free is False
    assert graph_event(raw | {"showAs": "free"}).free is True


def test_caldav_transp_transparent_is_free():
    comp = icalendar.Event()
    comp.add("UID", "u")
    comp.add("DTSTART", datetime(2026, 12, 28, 10, tzinfo=UTC))
    comp.add("DTEND", datetime(2026, 12, 28, 11, tzinfo=UTC))
    assert _event_of("/u.ics", comp, set()).free is False
    comp.add("TRANSP", "OPAQUE")
    assert _event_of("/u.ics", comp, set()).free is False
    del comp["TRANSP"]
    comp.add("TRANSP", "TRANSPARENT")
    assert _event_of("/u.ics", comp, set()).free is True
