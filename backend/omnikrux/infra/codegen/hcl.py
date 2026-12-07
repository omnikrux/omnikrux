"""Writes `.tf` text from plain values. A list of dicts is a repeated nested block, a dict is a
map, `Ref` is an expression; every other string is quoted so user text can never become code."""

import json


class Ref(str):
    """An OpenTofu expression, written as it is."""


def quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("${", "$${").replace("%{", "%%{")


def value(item) -> str:
    if isinstance(item, Ref):
        return str(item)
    if isinstance(item, bool):
        return "true" if item else "false"
    if item is None:
        return "null"
    if isinstance(item, int | float):
        return str(item)
    if isinstance(item, str):
        return quote(item)
    if isinstance(item, dict):
        if not item:
            return "{}"
        return "{ " + ", ".join(f"{quote(str(k))} = {value(v)}" for k, v in item.items()) + " }"
    return "[" + ", ".join(value(v) for v in item) + "]"


def _is_blocks(item) -> bool:
    return isinstance(item, list) and bool(item) and all(isinstance(i, dict) for i in item)


def body(data: dict, indent: str = "  ") -> list[str]:
    attrs = {k: v for k, v in data.items() if v is not None and not _is_blocks(v)}
    width = max((len(k) for k in attrs), default=0)
    lines = [f"{indent}{k.ljust(width)} = {value(v)}" for k, v in attrs.items()]
    for name, blocks in data.items():
        if not _is_blocks(blocks):
            continue
        for one in blocks:
            if lines:
                lines.append("")
            inner = body(one, indent + "  ")
            lines += (
                [f"{indent}{name} {{", *inner, f"{indent}}}"] if inner else [f"{indent}{name} {{}}"]
            )
    return lines


def block(head: str, data: dict) -> str:
    return "\n".join([f"{head} {{", *body(data), "}"]) + "\n"
