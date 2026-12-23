"""X168's answer helper: `appkit_plan.answer`, except that a `blocked` sentence answers the
contract's `{"blocked": [sentence]}` alone (nothing is prepared)."""

from omnikrux.appkit_plan import answer as _answer


def answer(*args, blocked: str | None = None, **kwargs) -> dict:
    if blocked:
        return {"blocked": [blocked]}
    return _answer(*args, **kwargs)
