"""The answer shape of X168's plan steps: `assistant_plan._answer` plus `warnings`, `blocked` and
`confirm_text` (the contract's extra fields). Stage 2 of X168 swaps this for `appkit_plan.answer`."""

from omnikrux.monitoring.assistant_plan import _answer


def answer(
    *args,
    warnings: list[str] | None = None,
    blocked: str | None = None,
    confirm_text: str | None = None,
    **kwargs,
) -> dict:
    out = _answer(*args, **kwargs)
    for key, value in (
        ("warnings", warnings),
        ("blocked", blocked),
        ("confirm_text", confirm_text),
    ):
        if value:
            out[key] = value
    return out
