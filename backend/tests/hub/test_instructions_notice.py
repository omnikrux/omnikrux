"""A notice title that ends with a rule's instructions link goes out through every channel."""

from datetime import UTC, datetime

import pytest

from omnikrux.hub.notify.senders import (
    Outgoing,
    chat_text,
    email_message,
    ntfy_request,
    slack_payload,
    teams_payload,
    teams_text,
    webhook_payload,
)
from omnikrux.monitoring.incidents.instructions import with_instructions

GUIDE = "https://wiki.example.org/run_books/api-latency_high"
NOW = datetime(2026, 12, 26, 10, 0, tzinfo=UTC)


def out(title: str) -> Outgoing:
    return Outgoing("monitoring", title, NOW, "https://omni.example/x", "warning", False, NOW)


@pytest.mark.parametrize("suffix", ["", " (late)"])
def test_the_link_comes_out_usable_in_every_channel(suffix):
    title = with_instructions("Incident: API latency high", GUIDE) + suffix
    assert "\n" not in title
    o = out(title)
    message = email_message("a@b.example", "c@d.example", o)
    assert message["Subject"] == title  # a linefeed would make Python refuse this
    assert message.as_bytes()
    assert GUIDE in slack_payload(o)["text"]
    assert GUIDE in teams_payload(o)["attachments"][0]["content"]["body"][0]["text"]
    assert GUIDE in teams_text(title)  # Teams, Discord and Mattermost
    assert GUIDE in chat_text(o) and GUIDE in webhook_payload(o)["title"]
    assert GUIDE in ntfy_request("https://ntfy.example", "t", None, o)[1]["Title"]


def test_other_text_stays_escaped_and_the_link_is_not_cut_in_half():
    assert teams_text("a_b *x* Instructions: not a link") == r"a\_b \*x\* Instructions: not a link"
    assert teams_text(f"@all Instructions: {GUIDE}").startswith(r"\@all Instructions: https://")
    title = with_instructions("x" * 300, GUIDE)
    assert len(title) == 200 and title.endswith(f" Instructions: {GUIDE}")
    assert (
        with_instructions("Incident: x", "https://wiki.example.org/" + "a" * 300) == "Incident: x"
    )


def test_a_link_with_markdown_in_it_is_escaped_like_any_text():
    for bad in (
        "https://w.example/x)[Reset](https://evil.example",
        "https://w.example/`x`",
        "https://w.example/<@&1>",
    ):
        assert "\\" in teams_text(f"Incident: x Instructions: {bad}")
