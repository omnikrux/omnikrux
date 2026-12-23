"""How a tool's or change's args are checked against its pack schema, by the Assistant when the
model calls a tool and by the hub again before an agent's draft is applied (X172). Its own module:
the Assistant never loads the hub, and the hub's image has no Assistant."""

from typing import Any


def args_problem(schema: dict, args: Any, *, flat: bool) -> str | None:
    """Why `args` don't fit the tool's schema (the app checks them again), or None."""
    if not isinstance(args, dict):
        return "The arguments must be an object."
    if unknown := set(args) - set(schema["properties"]):
        return f"Unknown arguments: {', '.join(sorted(unknown))}."
    if missing := [r for r in schema["required"] if args.get(r) in (None, "")]:
        return f"Missing arguments: {', '.join(missing)}."
    fixed = {
        k: s["const"]
        for k, s in schema["properties"].items()
        if isinstance(s, dict) and "const" in s
    }
    if wrong := sorted(k for k, v in fixed.items() if k in args and args[k] != v):
        return f"These arguments must stay as the tool gives them: {', '.join(wrong)}."
    if flat and any(isinstance(v, (dict, list)) for v in args.values()):
        return "A read tool takes plain values only."
    return None
