"""What of a chat reaches the model, and how much room is left (X201).

The model gets the summary if there is one, then the messages after it, the newest 40 at most;
when the model's context is known the oldest are left out until the rest fits with a quarter
free (at most 16,000 tokens). `percent` is the larger of tokens against what fits and messages
against 40, so 100 always means the oldest messages no longer reach the model."""

from dataclasses import dataclass, field

from omnikrux.assistant import files, usage
from omnikrux.assistant.wrapper import _block, _dump

WINDOW = 40
FREE_MAX = 16_000


@dataclass
class Item:
    role: str  # user or assistant
    text: str
    apps: list = field(default_factory=list)  # apps whose data an answer was built on
    atts: list[files.Att] = field(default_factory=list)
    id: int | None = None
    sources: list = field(default_factory=list)  # what an answer read, for a draft's gate


def cost(i: Item) -> int:
    return usage.estimate(i.text) + sum(files.tokens(a) for a in i.atts)


def budget(context: int | None) -> int | None:
    """Tokens of a request that may be used: the context less the room kept for the answer."""
    return None if not context else context - min(context // 4, FREE_MAX)


def fit(items: list[Item], room: int | None) -> list[Item]:
    """The newest `WINDOW` that fit in `room` tokens (None: no limit), the oldest left out."""
    items = items[-WINDOW:]
    while room is not None and items and sum(map(cost, items)) > room:
        items = items[1:]
    return items


def room_of(items: list[Item], summary: str | None, context: int | None, fixed: int = 0) -> dict:
    """The meter after these messages (every one since the summary, not only those sent).

    `fixed`: tokens of the rules and tools. shortcut: the meter at load leaves it out, as no
    answer has built the packs yet; the one after each answer includes it.
    """
    tokens = sum(map(cost, items)) + (usage.estimate(summary) if summary else 0) + fixed
    limit = budget(context)
    by_tokens = tokens * 100 / limit if limit else 0
    percent = min(100, int(max(by_tokens, len(items) * 100 / WINDOW) + 0.999))
    return {"percent": percent, "tokens": tokens, "context": context}


def summary_block(summary: str, at: str) -> str:
    return _block("summary of the earlier messages", at, _dump({"summary": summary}))
