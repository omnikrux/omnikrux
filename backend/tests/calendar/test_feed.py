"""C21: the phone feed. Read back with `icalendar`: only the person's own open tasks, shifts and
days off plus the Team calendar; titles that break a naive file stay text; times are UTC, so a
shift across a clock change shows the right hours on the phone."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from icalendar import Calendar

from omnikrux.calendar import feed
from omnikrux.calendar.models import Person, Pto, Shift, Task

BERLIN = ZoneInfo("Europe/Berlin")
NASTY = 'Fix <script>alert("x")</script>, then\r\nBEGIN:VEVENT; done'


async def add(cal, *rows) -> None:
    async with cal.app.state.sessionmaker() as session:
        session.add_all(rows)
        await session.commit()


def task(id, title, owner="u-ada", lane="todo", due=date(2026, 12, 9), **more) -> Task:
    return Task(id=id, title=title, lane=lane, position=0, due_date=due, owner_id=owner, **more)


async def read(cal, parts, person="u-ada") -> list:
    text = await feed.build(cal.app.state, person, parts)
    parsed = Calendar.from_ical(text)
    assert parsed["X-WR-CALNAME"] == "OmniKrux"
    return list(parsed.walk("VEVENT"))


async def test_only_my_open_tasks_with_a_date_and_titles_stay_text(cal):
    await add(
        cal,
        task("t1", NASTY, notes="the note", label="certs"),
        task("t2", "Someone else's", owner="u-bo"),
        task("t3", "Finished", lane="done"),
        task("t4", "No date", due=None),
        task("t5", "Long ago", due=date(2026, 10, 1)),
    )
    events = await read(cal, ["tasks"])
    assert [str(e["SUMMARY"]) for e in events] == [NASTY.replace("\r\n", "\n")]  # iCal has no CR
    (e,) = events
    assert e.decoded("DTSTART") == date(2026, 12, 9) and e.decoded("DTEND") == date(2026, 12, 10)
    text = await feed.build(cal.app.state, "u-ada", ["tasks"])
    assert "the note" not in text and "certs" not in text and "t1" not in text
    assert text.split("\r\n").count("BEGIN:VEVENT") == 1  # the title never starts a line
    assert "\r\nX-PUBLISHED-TTL:PT1H\r\n" in text and "REFRESH-INTERVAL;VALUE=DURATION:PT1H" in text
    again = await read(cal, ["tasks"])
    assert again[0]["UID"] == e["UID"]  # the same each time, so the phone moves it


async def test_a_shift_across_the_clock_change_keeps_its_local_hours(cal):
    me = Person(id="p_me", name="Ada", account_id="u-ada")
    bo = Person(id="p_bo", name="Bo", account_id="u-bo")
    start = datetime(2027, 3, 27, 9, tzinfo=BERLIN).astimezone(UTC)  # 08:00Z, winter time
    end = datetime(2027, 3, 29, 9, tzinfo=BERLIN).astimezone(UTC)  # 07:00Z, summer time
    naive = {"tzinfo": None}
    await add(
        cal,
        me,
        bo,
        Shift(
            id="s1",
            name="Ada",
            person_id="p_me",
            starts_at=start.replace(**naive),
            ends_at=end.replace(**naive),
        ),
        Shift(
            id="s2",
            name="Bo",
            person_id="p_bo",
            starts_at=datetime(2027, 4, 1, 8),
            ends_at=datetime(2027, 4, 2, 8),
        ),
    )
    (e,) = await read(cal, ["oncall"])
    assert str(e["SUMMARY"]) == "On call (primary)"
    assert e.decoded("DTSTART").astimezone(BERLIN).hour == 9
    assert e.decoded("DTEND").astimezone(BERLIN).hour == 9
    assert e.decoded("DTEND") - e.decoded("DTSTART") == end - start  # 47 hours, not 48
    assert "Bo" not in await feed.build(cal.app.state, "u-ada", ["oncall"])
    assert await read(cal, ["oncall"], person="u-nobody") == []


async def test_my_approved_days_off_only_and_parts_choose_what_shows(cal):
    await add(
        cal,
        Person(id="p_me", name="Ada", account_id="u-ada"),
        Person(id="p_bo", name="Bo", account_id="u-bo"),
        Pto(
            id="d1",
            person_id="p_me",
            kind="vacation",
            start_date=date(2026, 12, 21),
            end_date=date(2026, 12, 23),
            note="beach",
        ),
        Pto(
            id="d2",
            person_id="p_me",
            kind="sick",
            start_date=date(2027, 1, 5),
            end_date=date(2027, 1, 5),
            state="requested",
        ),
        Pto(
            id="d3",
            person_id="p_bo",
            kind="vacation",
            start_date=date(2026, 12, 21),
            end_date=date(2026, 12, 21),
        ),
        task("t1", "Mine"),
    )
    (e,) = await read(cal, ["daysoff"])
    assert str(e["SUMMARY"]) == "Vacation"
    assert (e.decoded("DTSTART"), e.decoded("DTEND")) == (date(2026, 12, 21), date(2026, 12, 24))
    assert "beach" not in await feed.build(cal.app.state, "u-ada", ["daysoff"])
    assert len(await read(cal, ["daysoff", "tasks"])) == 2


async def test_team_events_show_title_and_time_only(cal):
    answer = await cal.client.post(
        "/api/calendar/events",
        json={
            "account_id": "team",
            "calendar_id": "team",
            "event": {
                "title": "Planning",
                "start": "2026-12-03T10:00:00Z",
                "end": "2026-12-03T11:00:00Z",
                "all_day": False,
                "description": "dial in 1234",
                "location": "Room 9",
            },
        },
    )
    assert answer.status_code == 200, answer.text
    await cal.app.state.events.settled()
    (e,) = await read(cal, ["team"])
    assert str(e["SUMMARY"]) == "Planning"
    assert e.decoded("DTSTART") == datetime(2026, 12, 3, 10, tzinfo=UTC)
    text = await feed.build(cal.app.state, "u-ada", ["team"])
    assert "1234" not in text and "Room 9" not in text


async def test_the_feed_has_no_on_call_on_approved_days_off(cal):
    await add(
        cal,
        Person(id="p_me", name="Ada", account_id="u-ada"),
        Shift(
            id="s1",
            name="Ada",
            person_id="p_me",
            starts_at=datetime(2026, 12, 1),
            ends_at=datetime(2026, 12, 8),
        ),
        Pto(
            id="d1",
            person_id="p_me",
            kind="vacation",
            start_date=date(2026, 12, 4),
            end_date=date(2026, 12, 4),
        ),
    )
    spans = [(e.decoded("DTSTART"), e.decoded("DTEND")) for e in await read(cal, ["oncall"])]
    noon = datetime(2026, 12, 4, 12, tzinfo=UTC)
    assert spans and not any(a <= noon < b for a, b in spans)
    assert any(a <= datetime(2026, 12, 3, 12, tzinfo=UTC) < b for a, b in spans)
    assert any(a <= datetime(2026, 12, 6, 12, tzinfo=UTC) < b for a, b in spans)
