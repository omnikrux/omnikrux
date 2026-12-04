"""A tool's parse and limit errors in plain words. Only recognised shapes are rewritten; any
other text passes through unchanged (it has already been scrubbed where it was read)."""

import re
from typing import Literal

Language = Literal["promql", "logql"]

UNREADABLE = "The query doesn't read: {plain}."
UNREADABLE_AT = "The query doesn't read at line {line}, column {col}: {plain}."
RANGE_LIMIT = "This Loki answers at most {limit} per query. Pick a shorter time range."
# A rewritten Loki parser message keeps the tool's own text after the plain words.
TOOL_SAID = "{plain} Loki said: {raw}."

_PROMQL = re.compile(r"(\d+):(\d+): parse error: (.+)", re.DOTALL)
_LOGQL = re.compile(r"parse error at line (\d+), col (\d+): syntax error: (.+)", re.DOTALL)
_UNKNOWN_FUNCTION = re.compile(r'unknown function with name "([^"]*)"')
_NEEDS_RANGE = re.compile(r'expected type range vector in call to function "([^"]*)"')
_UNEXPECTED = re.compile(r'unexpected identifier "([^"]*)"', re.IGNORECASE)
_RANGE = re.compile(
    r"the query time range exceeds the limit \(query length: [^,]*, limit: ([^)]+)\)"
)
_LOGQL_EXPECT = re.compile(r"unexpected (\S+?)(?:, expecting (.+))?")
# Loki's parser token names, as a reader would call them.
_TOKENS = {
    "$end": "the end of the query",
    "STRING": "a quoted string",
    "IDENTIFIER": "a label name",
    "NUMBER": "a number",
    "DURATION": "a duration like 5m",
    "RANGE": "a range like [5m]",
    "BYTES": "a size like 10MB",
    "ip": 'ip("...")',
    "OPEN_PARENTHESIS": "(",
    "CLOSE_PARENTHESIS": ")",
    "OPEN_BRACE": "{",
    "CLOSE_BRACE": "}",
    "COMMA": ",",
    "PIPE": "|",
    "EQ": "=",
    "NEQ": "!=",
    "RE": "=~",
    "NRE": "!~",
    "PIPE_EXACT": "|=",
    "PIPE_MATCH": "|~",
}
_PART = re.compile(r"(\d+)(ms|[smhdwy])")
_SECONDS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 7 * 86400, "y": 365 * 86400}


def _plain(what: str) -> str:
    what = what.strip().rstrip(".")
    if what.startswith("unclosed left parenthesis"):
        return "a bracket is never closed"
    if (m := _UNKNOWN_FUNCTION.search(what)) is not None:
        return f"there is no function named {m.group(1)}"
    if (m := _UNEXPECTED.fullmatch(what)) is not None:
        return f'"{m.group(1)}" isn\'t expected there'
    if (m := _NEEDS_RANGE.search(what)) is not None:
        fn = m.group(1)
        return f"{fn} needs a range, like {fn}(up[5m])"
    if what.startswith("unexpected $end, expecting }"):
        return "the selector isn't closed with }"
    return what


def _token(name: str) -> str:
    """A token in words; a symbol (or a name not known) in quotes."""
    word = _TOKENS.get(name, name)
    return word if name in _TOKENS and word[0].isalpha() else f'"{word}"'


def _logql_plain(what: str) -> str | None:
    """A Loki parser "unexpected X, expecting Y or Z" in plain words; None for other text."""
    m = _LOGQL_EXPECT.fullmatch(what.strip().rstrip("."))
    if m is None:
        return None
    got, want = m.group(1), m.group(2)
    needs = " or ".join(_token(t.strip()) for t in want.split(" or ")) if want else None
    if got == "$end":
        return f"it ends too early, {needs} should come next" if needs else "it ends too early"
    said = f"{_token(got)} isn't expected there"
    return f"{said}, {needs} should come there" if needs else said


def _span_words(text: str) -> str | None:
    text = text.strip()
    parts = _PART.findall(text)
    if not parts or "".join(n + u for n, u in parts) != text:
        return None
    seconds = sum(int(n) * _SECONDS[u] for n, u in parts)
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        count = int(seconds // size)
        if count >= 1:
            return f"{count} {unit}{'' if count == 1 else 's'}"
    return None


def plain_query_error(language: Language, text: str, positioned: bool = True) -> str:
    """The words for a tool's parse or range-limit error; the text itself when not recognised.
    `positioned` is False when the project's filter was added to the text first: the tool's line
    and column then belong to text the user never wrote, so they are left out."""
    pattern = _PROMQL if language == "promql" else _LOGQL
    if (m := pattern.search(text)) is not None:
        what = m.group(3)
        plain = _plain(what)
        loki = language == "logql" and plain == what.strip().rstrip(".")
        general = _logql_plain(what) if loki else None
        if general is not None:
            plain = general
        if not positioned:
            words = UNREADABLE.format(plain=plain)
        else:
            words = UNREADABLE_AT.format(line=m.group(1), col=m.group(2), plain=plain)
        return TOOL_SAID.format(plain=words, raw=what.strip().rstrip(".")) if general else words
    if language == "logql" and (m := _RANGE.search(text)) is not None:
        words = _span_words(m.group(1))
        if words is not None:
            return RANGE_LIMIT.format(limit=words)
    return text
