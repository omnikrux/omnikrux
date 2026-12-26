"""The ChatGPT sign-in's way back (X164): the hub hands OpenAI's values to the Settings page in the
fragment, only ever to this computer, and keeps nothing."""

import logging

from omnikrux.serve import HIDE_CALLBACK
from tests.hub.conftest import HubClient


def test_the_callback_sends_the_values_to_this_computer_in_the_fragment(hub: HubClient):
    for letter, host in (("i", "127.0.0.1"), ("l", "localhost")):
        back = hub.get(
            f"/auth/callback?code=c0de&state={letter}abc&client_id=oaiapp_x&extra=1",
            follow_redirects=False,
        )
        assert back.status_code == 303
        where = back.headers["location"]
        assert where.startswith(f"http://{host}") and "/#/settings/assistant?" in where
        assert "code=c0de" in where and "state=" + letter + "abc" in where and "extra" not in where
        assert back.headers["cache-control"] == "no-store"
        assert back.headers["referrer-policy"] == "no-referrer"


def test_the_callback_never_sends_anyone_to_another_host(hub: HubClient):
    for state in ("xabc", "", "evil.example"):
        back = hub.get(f"/auth/callback?code=c&state={state}", follow_redirects=False)
        assert back.status_code == 400 and "location" not in back.headers
    assert hub.get("/auth/callback?code=c", follow_redirects=False).status_code == 400


def test_the_access_log_does_not_keep_the_code():
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1:1", "GET", "/auth/callback?code=SECRET&state=i1", "1.1", 303), None)  # fmt: skip
    HIDE_CALLBACK.filter(record)
    assert "SECRET" not in record.getMessage() and "/auth/callback " in record.getMessage()
    other = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                              ("127.0.0.1:1", "GET", "/api/x?y=1", "1.1", 200), None)  # fmt: skip
    HIDE_CALLBACK.filter(other)
    assert "y=1" in other.getMessage()


def test_the_access_log_does_not_keep_sign_in_codes():
    for path in ("/api/hub/signin/callback", "/api/hub/oauth/callback"):
        record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                                   ("127.0.0.1:1", "GET", f"{path}?code=SECRET&state=s", "1.1", 302), None)  # fmt: skip
        HIDE_CALLBACK.filter(record)
        assert "SECRET" not in record.getMessage()
