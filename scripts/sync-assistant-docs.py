"""Copy the public user guides into the assistant's package (it looks things up in them).

Usage: python scripts/sync-assistant-docs.py <path to the website's docs folder, e.g. .../docs>
Copies docs/user/**/*.md to backend/omnikrux/assistant/guides/, keeping only the `title` front
matter and dropping what is for the website alone (the `version` line, HTML comments, Vue tags).
Run it after a docs change and before a release, then commit the result."""

import posixpath
import re
import shutil
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "backend/omnikrux/assistant/guides"
FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
LINK = re.compile(r"\]\(((?!https?:|mailto:|#)[^)\s]+)\)")
SITE = "https://omnikrux.com/docs/"


def absolute(href: str, folder: str) -> str:
    """A relative guide link as the address on the site: no .md, and `/index` dropped."""
    path, hash_, anchor = href.partition("#")
    target = posixpath.normpath(posixpath.join("user", folder, path)) if path else ""
    target = re.sub(r"(\.md)$", "", target)
    target = re.sub(r"(^|/)index$", "", target)
    return SITE + target + hash_ + anchor


def stripped(text: str, folder: str = "") -> str:
    front = FRONT.match(text)
    title = re.search(r'^title:\s*"?(.*?)"?\s*$', front.group(1), re.M) if front else None
    body = text[front.end():] if front else text
    body = re.sub(r"<!--.*?-->", "", body, flags=re.DOTALL)
    body = re.sub(r"^:::.*\n?", "", body, flags=re.M)  # VitePress containers
    body = LINK.sub(lambda m: f"]({absolute(m.group(1), folder)})", body)  # a model repeats links as written
    return f'---\ntitle: "{title.group(1) if title else ""}"\n---\n{body.strip()}\n'


def main(docs: Path) -> int:
    pages = sorted((docs / "user").rglob("*.md"))
    if not pages:
        print(f"No guides under {docs / 'user'}")
        return 1
    shutil.rmtree(OUT, ignore_errors=True)
    for page in pages:
        target = OUT / page.relative_to(docs / "user")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(stripped(page.read_text(encoding="utf-8").replace("\r\n", "\n"), target.parent.relative_to(OUT).as_posix().removeprefix(".")), encoding="utf-8", newline="\n")
    print(f"Copied {len(pages)} guides to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])) if len(sys.argv) == 2 else print(__doc__) or 2)
