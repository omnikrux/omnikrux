"""Reading a PromQL text without its literals: what sits inside strings, `{…}` and `#` comments
is blanked out, so the names and operators left are the query's own (a metric name inside a
string, a label inside a selector, a `<` in a regex never count)."""

import re

# Label lists after these words name labels, not metrics.
_LABEL_LIST = re.compile(
    r"\b(by|without|on|ignoring|group_left|group_right)(\s*)\(([^()]*)\)", re.IGNORECASE
)
# A name that touches a `$…` variable, a digit or a `.` is no metric name (`$__interval`, `5m`).
_NAME = re.compile(r"(?<![\w:$.])([A-Za-z_:][\w:]*)(?![\w:$])")
# A call, also after the (already blanked) `by (...)` or `without (...)` of an aggregation.
_CALL = re.compile(r"\s*(?:(?:by|without)\s*\(\s*\)\s*)?\(", re.IGNORECASE)
_COMPARISON = re.compile(r"==|!=|>=|<=|[<>]")
_KEYWORDS = frozenset(
    {"and", "or", "unless", "offset", "bool", "by", "without", "on", "ignoring"}
    | {"group_left", "group_right", "atan2", "inf", "nan"}
)


def outside_literals(expr: str) -> str:
    """`expr` with every string literal, every `{…}` (braces included) and every `#` comment
    replaced by spaces, so positions keep their place. An unclosed string or brace blanks the
    rest."""
    out = list(expr)
    depth = 0
    i, n = 0, len(expr)
    while i < n:
        c = expr[i]
        if c in "\"'`":
            j = i + 1
            while j < n and expr[j] != c:
                j += 2 if c != "`" and expr[j] == "\\" else 1
            end = min(j + 1, n)
            out[i:end] = " " * (end - i)
            i = end
            continue
        if c == "#":
            end = expr.find("\n", i)
            end = n if end < 0 else end
            out[i:end] = " " * (end - i)
            i = end
            continue
        if c == "{":
            depth += 1
        if depth > 0:
            out[i] = " "
        if c == "}" and depth > 0:
            depth -= 1
        i += 1
    return "".join(out)


def metric_names(expr: str) -> list[str]:
    """The metric names `expr` reads, in order (each once): names outside strings, `{…}` and
    label lists, that aren't functions, keywords' label lists or `$…` variables."""
    text = _LABEL_LIST.sub(lambda m: f"{m[1]}{m[2]}({' ' * len(m[3])})", outside_literals(expr))
    names: list[str] = []
    for match in _NAME.finditer(text):
        if _CALL.match(text, match.end()) or match[1].lower() in _KEYWORDS:  # a function, a keyword
            continue
        if match[1] not in names:
            names.append(match[1])
    return names


def has_comparison(expr: str) -> bool:
    """Whether `expr` compares (`>`, `<`, `==`, `!=`, `>=`, `<=`) outside strings and `{…}`."""
    return _COMPARISON.search(outside_literals(expr)) is not None


def has_or(expr: str) -> bool:
    """Whether `expr` has an `or` operator outside strings and `{…}`."""
    return re.search(r"(?<![\w:])or(?![\w:])", outside_literals(expr), re.IGNORECASE) is not None
