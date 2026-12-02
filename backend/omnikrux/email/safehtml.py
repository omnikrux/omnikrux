"""Mail HTML made safe to show: no script, no remote loads until the user allows images."""

import re
from dataclasses import dataclass

import nh3

TAGS = {
    "a", "abbr", "b", "blockquote", "br", "caption", "center", "code", "col", "colgroup",
    "dd", "div", "dl", "dt", "em", "font", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i",
    "img", "li", "ol", "p", "pre", "s", "small", "span", "strike", "strong", "sub", "sup",
    "table", "tbody", "td", "tfoot", "th", "thead", "tr", "u", "ul",
}  # fmt: skip
CELL = {"align", "valign", "width", "height", "colspan", "rowspan", "bgcolor"}
ATTRIBUTES = {
    "*": {"style", "dir", "lang", "title"},
    "a": {"href"},
    "img": {"src", "alt", "width", "height"},
    "font": {"color", "size", "face"},
    "table": CELL | {"border", "cellpadding", "cellspacing"},
    "td": CELL,
    "th": CELL,
    "tr": CELL,
}
DROP_WITH_CONTENT = {"script", "style", "iframe", "object", "embed", "noscript", "title", "head"}
LINKS = ("http://", "https://", "mailto:")
BAD_CSS = re.compile(r"url\s*\(|expression|@import|javascript|behaviou?r|\\|/\*", re.IGNORECASE)


@dataclass
class SafeBody:
    html: str
    blocked_images: int


def clean_style(value: str) -> str | None:
    kept = [d for d in value.split(";") if d.strip() and not BAD_CSS.search(d)]
    return ";".join(kept) or None


def safe_html(
    html: str,
    *,
    message_path: str,
    allow_images: bool,
    cids: dict[str, int] | None = None,
) -> SafeBody:
    """`message_path` is where the message's parts are served; `cids` maps a Content-ID to the
    part number there."""
    blocked = 0

    def keep(tag: str, attribute: str, value: str) -> str | None:
        nonlocal blocked
        if attribute == "style":
            return clean_style(value)
        if tag == "img" and attribute == "src":
            wanted = value.strip()
            if wanted.lower().startswith("cid:"):
                part = (cids or {}).get(wanted[4:].strip("<>"))
                return None if part is None else f"{message_path}/parts/{part}"
            if wanted.lower().startswith(("http://", "https://")):
                if allow_images:
                    return wanted
                blocked += 1
            return None
        if tag == "a" and attribute == "href":
            return value if value.strip().lower().startswith(LINKS) else None
        return value

    cleaned = nh3.clean(
        html,
        tags=TAGS,
        attributes=ATTRIBUTES,
        url_schemes={"http", "https", "mailto", "cid"},  # cid is rewritten or dropped below
        url_relative="pass_through",  # only our own cid rewrite is relative; hrefs are filtered
        link_rel="noopener noreferrer",
        set_tag_attribute_values={"a": {"target": "_blank"}},
        clean_content_tags=DROP_WITH_CONTENT,
        attribute_filter=keep,
    )
    return SafeBody(cleaned, blocked)
