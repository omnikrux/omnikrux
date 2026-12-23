"""The OmniKrux user guides, as two read tools (`docs_search`, `docs_read`): the assistant looks
things up instead of being trained on them, so a small local model can answer too and the answer is
as fresh as the release. The guides are public text copied into `guides/` by
`scripts/sync-assistant-docs.py`; nothing is fetched at run time. Plain word scoring over sections:
380 KB needs no index server, no FTS and no embeddings."""

import math
import re
from collections import Counter
from functools import cache
from pathlib import Path
from typing import NamedTuple

GUIDES = Path(__file__).parent / "guides"
SITE = "https://omnikrux.com/docs/user/"
FULL, SMALL = (5, 6000, 400), (3, 2000, 200)  # results, read characters, snippet characters
STOP = frozenset(
    ["a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from", "how", "i", "in", "is", "it", "my", "of", "on", "or", "the", "to", "what", "where", "which", "with", "you", "your", "this", "that", "me", "we", "should", "would", "there", "when", "why", "who", "not", "no"]
)  # fmt: skip
HEADING = re.compile(r"^(#{1,3}) +(.+?)\s*$", re.MULTILINE)

SEARCH_TOOL = {
    "name": "docs_search",
    "description": "Search the OmniKrux user guides. Use it first for any question about OmniKrux "
    "itself: how to do something, where something is, what a word means, how to set it up.",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["query"],
                   "properties": {"query": {"type": "string", "maxLength": 200}}},
}  # fmt: skip
READ_TOOL = {
    "name": "docs_read",
    "description": "Read one section of the OmniKrux user guides, by the id docs_search gave.",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["id"],
                   "properties": {"id": {"type": "string", "maxLength": 200}}},
}  # fmt: skip


class Section(NamedTuple):
    id: str  # "monitoring/alerts#where-a-rule-runs"
    page: str
    title: str  # the page's name
    heading: str
    text: str
    words: Counter
    heading_words: frozenset

    @property
    def url(self) -> str:
        return SITE + self.id.replace("/index", "")


def stem(word: str) -> str:
    for end in ("ing", "ed", "s"):
        if word.endswith(end) and not word.endswith("ss") and len(word) - len(end) >= 3:
            word = word[: -len(end)]
            break
    return word.removesuffix("e")


def words(text: str) -> list[str]:
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP]


def slug(heading: str) -> str:
    """The anchor VitePress gives a heading: apostrophes vanish, other marks become dashes."""
    plain = re.sub(r"[`*_]|\[([^\]]*)\]\([^)]*\)", lambda m: m.group(1) or "", heading)
    return re.sub(r"[^a-z0-9]+", "-", re.sub(r"['\u2019]", "", plain.lower())).strip("-")


def fenced(body: str) -> str:
    """The body with code blocks blanked out (same length), so a `# comment` in one is no heading."""
    return re.sub(
        r"^```.*?^```",
        lambda m: re.sub(r"[^\n]", " ", m.group()),
        body,
        flags=re.MULTILINE | re.DOTALL,
    )


@cache
def sections() -> tuple[Section, ...]:
    out: list[Section] = []
    used: Counter = Counter()
    for path in sorted(GUIDES.rglob("*.md")):
        page = path.relative_to(GUIDES).with_suffix("").as_posix()
        raw = path.read_text(encoding="utf-8")
        title = (re.search(r'^title: "(.*)"', raw, re.MULTILINE) or [None, page])[1]
        body = raw.split("\n---\n", 1)[-1]
        marks = [*HEADING.finditer(fenced(body))]
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
            text = body[m.end() : end].strip()
            if not text:
                continue
            heading = m.group(2)
            anchor = "" if m.group(1) == "#" else "#" + slug(heading)
            seen = used[page + anchor]
            used[page + anchor] += 1
            if seen:  # VitePress numbers a repeated heading: x, x-1, x-2
                anchor += f"-{seen}"
            label = title if m.group(1) == "#" else heading
            hw = frozenset(words(f"{title} {label}"))
            out.append(Section(page + anchor, page, title, label, text,
                               Counter(words(f"{label} {text}")), hw))  # fmt: skip
    return tuple(out)


def search(query: str, small: bool = False) -> list[dict]:
    count, _, chars = SMALL if small else FULL
    terms = set(words(query))
    if not terms:
        return []
    every = sections()
    scored = []
    for sec in every:
        score, hit = 0.0, 0
        for t in terms:
            seen = sum(1 for s in every if t in s.words)
            if not seen:
                continue
            idf = math.log(1 + len(every) / seen)
            tf = sec.words.get(t, 0)
            hit += bool(tf or t in sec.heading_words)
            score += idf * idf * (2 * tf / (tf + 1) + (3 if t in sec.heading_words else 0))
        if (
            score
        ):  # a section that has every word of the question beats one that repeats a single word
            score *= (hit / len(terms)) ** 2
            scored.append((score / (1 + sum(sec.words.values()) / 150) ** 0.5, sec))
    scored.sort(key=lambda p: -p[0])
    return [{"id": s.id, "page": s.title, "section": s.heading, "link": s.url,
             "text": s.text[:chars].rsplit(" ", 1)[0] if len(s.text) > chars else s.text}
            for _, s in scored[:count]]  # fmt: skip


def read(id: str, small: bool = False) -> dict | None:
    limit = SMALL[1] if small else FULL[1]
    for s in sections():
        if s.id == id.strip():
            cut = len(s.text) > limit
            text = s.text[:limit] if cut else s.text
            return {"page": s.title, "section": s.heading, "link": s.url, "text": text,
                    **({"cut": "The section goes on; open the link for the rest."} if cut else {})}  # fmt: skip
    return None
