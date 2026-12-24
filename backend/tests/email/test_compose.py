from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import getaddresses

import pytest

from omnikrux.email.compose import BadAddress, DraftIn, Upload, build_message
from omnikrux.email.mail import parse

ME = "ops@northwind.example.com"


def original(subject="Quote", **extra) -> EmailMessage:
    raw = (
        f"From: Ana <ana@example.com>\r\nTo: {ME}, Ben <ben@example.com>\r\n"
        f"Cc: cy@example.com\r\nSubject: {subject}\r\nMessage-ID: <m1@example.com>\r\n"
        "Date: Wed, 02 Dec 2026 09:00:00 +0000\r\n"
        "Content-Type: text/plain\r\n\r\nLine one\r\n\r\nLine two\r\n"
    ).encode()
    return BytesParser(policy=policy.default).parsebytes(raw)


def build(mode, orig=None, draft=None, signature=None, uploads=()):
    return build_message(
        draft or DraftIn(body="Thanks"),
        from_addr=ME,
        signature=signature,
        original=orig,
        mode=mode,
        uploads=list(uploads),
    )


def test_reply_headers_and_quote():
    message = build("reply", original("Re: Quote"))
    assert message["Subject"] == "Re: Quote"
    assert message["In-Reply-To"] == "<m1@example.com>"
    assert "<m1@example.com>" in message["References"]
    assert message["To"] == "Ana <ana@example.com>"
    body = message.get_content()
    assert "On Wed, 02 Dec 2026 09:00, Ana wrote:\n> Line one\n>\n> Line two" in body


def test_reply_all_excludes_self():
    message = build("reply_all", original())
    assert message["To"] == "Ana <ana@example.com>"
    assert ME not in message["Cc"] and "ben@example.com" in message["Cc"]
    assert "cy@example.com" in message["Cc"]


def test_forward_keeps_attachments():
    source = original()
    source.make_mixed()
    source.add_attachment(b"zip", maintype="application", subtype="zip", filename="a.zip")
    message = build("forward", source, DraftIn(to="dee@example.com", body="FYI"))
    assert message["Subject"] == "Fwd: Quote"
    assert [p.get_filename() for p in message.iter_attachments()] == ["a.zip"]
    assert "Forwarded message" in message.get_body(("plain",)).get_content()


def test_signature_appended_after_one_blank_line():
    message = build("new", signature="Ops team", draft=DraftIn(to="a@b.co", body="Hi"))
    assert message.get_content().startswith("Hi\n\n-- \nOps team")


def test_uploads_and_bad_address():
    message = build(
        "new", draft=DraftIn(to="a@b.co"), uploads=[Upload("n.txt", "text/plain", b"x")]
    )
    assert [p.get_filename() for p in message.iter_attachments()] == ["n.txt"]
    with pytest.raises(BadAddress):
        build("new", draft=DraftIn(to="not an address"))


def test_display_name_cannot_add_recipients():
    """SA-7: a display name holding commas and an address stays one quoted recipient."""
    raw = (
        f'From: Ana <ana@example.com>\r\nReply-To: "x, evil@attacker.com, y" <real@x.com>\r\n'
        f'To: {ME}, "b, evil2@attacker.com" <ben@example.com>\r\nSubject: Hi\r\n'
        "Content-Type: text/plain\r\n\r\nHello\r\n"
    ).encode()
    orig = BytesParser(policy=policy.default).parsebytes(raw)
    message = build("reply_all", orig)
    assert [a for _, a in getaddresses([str(message["To"])])] == ["real@x.com"]
    assert [a for _, a in getaddresses([str(message["Cc"])])] == ["ben@example.com"]
    typed = build("new", draft=DraftIn(to='"a, evil@attacker.com" <real@x.com>', body="x"))
    assert [a for _, a in getaddresses([str(typed["To"])])] == ["real@x.com"]


def test_plain_text_of_html_only_mail_keeps_line_breaks():
    raw = (
        f"From: Ana <ana@example.com>\r\nTo: {ME}\r\nSubject: Hi\r\n"
        "Date: Wed, 02 Dec 2026 09:00:00 +0000\r\nContent-Type: text/html\r\n\r\n"
        "<p>Hello</p><p>World</p><div>a</div><div>b</div>line<br>two\r\n"
    ).encode()
    from omnikrux.email.compose import plain

    assert (
        plain(BytesParser(policy=policy.default).parsebytes(raw)) == "Hello\nWorld\na\nb\nline\ntwo"
    )


def test_reply_to_a_mail_you_sent_goes_to_its_recipients():
    raw = (
        f"From: {ME}\r\nTo: Ana <ana@example.com>\r\nSubject: Sent\r\n"
        "Message-ID: <s1@example.com>\r\nDate: Wed, 02 Dec 2026 09:00:00 +0000\r\n"
        "Content-Type: text/plain\r\n\r\nHi\r\n"
    ).encode()
    message = build("reply", BytesParser(policy=policy.default).parsebytes(raw))
    assert [a for _, a in getaddresses([message["To"]])] == ["ana@example.com"]


def test_the_quote_uses_the_readers_time_zone():
    body = build_message(
        DraftIn(body="Thanks"),
        from_addr=ME,
        signature=None,
        original=original("Re: Quote"),
        mode="reply",
        uploads=[],
        tz="Europe/Berlin",
    ).get_content()
    assert "On Wed, 02 Dec 2026 10:00, Ana wrote:" in body  # the original says 09:00 UTC


def test_a_forward_uses_the_readers_time_zone():
    body = build_message(
        DraftIn(body="FYI"),
        from_addr=ME,
        signature=None,
        original=original("Fwd: Quote"),
        mode="forward",
        uploads=[],
        tz="Europe/Berlin",
    ).get_content()
    assert "Date: Wed, 02 Dec 2026 10:00" in body


@pytest.mark.parametrize("value", ['"', "a@[", "(" * 3000])
@pytest.mark.parametrize("mode", ["reply_all", "forward"])
def test_a_broken_mail_can_still_be_answered(mode, value):
    head = "".join(f"{n}: {value}\r\n" for n in ("From", "Reply-To", "To", "Cc", "Message-ID"))
    broken = parse((head + "Subject: broken\r\n\r\nBody\r\n").encode())
    draft = DraftIn(to="ana@example.com", body="hi")
    assert build(mode, broken, draft=draft)["To"] == "ana@example.com"
    assert build(mode, broken)["Subject"]  # with no readable address it is still built


def test_a_mail_attached_to_a_mail_is_an_attachment_and_is_forwarded():
    from email.message import EmailMessage as Msg

    from omnikrux.email import mail as mailmod

    inner = Msg()
    inner["Subject"] = "Phishing report"
    inner.set_content("inner text")
    outer = original()
    outer.make_mixed()
    outer.add_attachment(inner)
    parsed = mailmod.parse(outer.as_bytes())
    (part,) = [p for p in mailmod.parts_of(parsed) if mailmod.attachment_name(p)]
    assert mailmod.attachment_name(part) == "Phishing report.eml"
    assert b"inner text" in mailmod.data_of(part)
    message = build("forward", parsed, DraftIn(to="dee@example.com", body="FYI"))
    (kept,) = list(message.iter_attachments())
    assert kept.get_filename() == "Phishing report.eml" and b"inner text" in kept.get_payload(
        decode=True
    )
