"""Mail HTML made safe to show: no script, no remote loads until the user allows images."""

import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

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
BAD_CSS = re.compile(
    r"url\s*\(|image-set|image\s*\(|cross-fade|element\s*\(|expression|@import|javascript"
    r"|behaviou?r|\\|/\*",
    re.IGNORECASE,
)


@dataclass
class SafeBody:
    html: str
    blocked_images: int


LOCAL_NAMES = (".localhost", ".local", ".internal", ".home.arpa", ".lan")


def is_local(url: str) -> bool:
    """A loopback, private, link-local or LAN host: a shown image must never reach it."""
    if "\\" in url:  # a browser reads it as "/", Python as part of the user name
        return True
    try:  # IDNA as a browser does: fullwidth digits and dots become plain ones
        host = unquote(urlsplit(url).hostname or "")  # a browser decodes %31%32%37 to 127
        if re.search(r"[%\s/@]", host):  # still odd after decoding: not a host worth fetching from
            return True
        host = host.encode("idna").decode().rstrip(".")
    except ValueError:
        return True
    # shortcut: a public name that resolves to a LAN address (such as a nip.io name) still
    # passes, as no lookup is made; upgrade with a resolving image proxy if that matters.
    if "." not in host and ":" not in host:
        return not host.isdigit() or is_local_ip(host)  # "router", "localhost", or 2130706433
    if f".{host}".endswith(LOCAL_NAMES):
        return True
    return is_local_ip(host)


def is_local_ip(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        try:  # the short and numeric forms a browser also reads, such as 127.1 or 0x7f.1
            ip = ipaddress.ip_address(socket.inet_aton(host))
        except OSError:
            return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return not (mapped or ip).is_global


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
                    return None if is_local(wanted) else wanted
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
