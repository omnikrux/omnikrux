"""YAML from a repository, bounded: aliases and merge keys let a tiny file grow without end."""

from __future__ import annotations

import yaml

MAX_EXPANDED = 3_000_000  # nodes plus letters with every alias written out; a 1 MB file has half
MAX_DEPTH = 100
MAX_NUMBER = 100  # letters: a longer number is slow to build, or overflows
MAX_MERGES = 1000  # merge keys of one mapping: each one is removed from the list in turn


class TooMuch(yaml.YAMLError):
    """Too deep, or too much once its aliases are written out."""


def _children(node: yaml.Node) -> list[yaml.Node]:
    if isinstance(node, yaml.MappingNode):
        return [x for pair in node.value for x in pair]
    return node.value if isinstance(node, yaml.SequenceNode) else []


def _measure(root: yaml.Node, seen: dict) -> int:
    """The expanded size of a node graph, each node looked at once and without recursion."""
    stack, waiting = [root], set()
    while stack:
        node = stack[-1]
        if node in seen:
            stack.pop()
            continue
        kids = _children(node)
        todo = [k for k in kids if k not in seen]
        if todo:
            if node in waiting:
                raise TooMuch("an alias inside itself")
            waiting.add(node)
            stack += todo
            continue
        own = len(node.value) if isinstance(node, yaml.ScalarNode) else 0
        if own > MAX_NUMBER and node.tag.endswith((":int", ":float")):
            raise TooMuch("a number too long")
        merges = node.value if isinstance(node, yaml.MappingNode) else []
        if sum(k.tag.endswith(":merge") for k, _ in merges) > MAX_MERGES:
            raise TooMuch("too many merge keys")
        size = 1 + own + sum(seen[k][0] for k in kids)
        depth = 1 + max((seen[k][1] for k in kids), default=0)
        if size > MAX_EXPANDED or depth > MAX_DEPTH:
            raise TooMuch("too much")
        seen[node] = size, depth
        stack.pop()
    return seen[root][0]


class Loader(yaml.SafeLoader):
    """SafeLoader that refuses a document before anything is built from it."""

    spent = 0  # all documents of one file share the limit

    def construct_object(self, node, deep=False):
        try:
            return super().construct_object(node, deep)
        except (AttributeError, KeyError, IndexError, OverflowError) as exc:  # `!!bool x`
            raise yaml.constructor.ConstructorError(
                None, None, "a value that cannot be read", node.start_mark
            ) from exc

    def compose_document(self):
        try:
            node = super().compose_document()
        except RecursionError as exc:
            raise TooMuch("too deep") from exc
        self.spent += _measure(node, {})
        if self.spent > MAX_EXPANDED:
            raise TooMuch("too much")
        return node


def too_much(text: str) -> bool:
    try:
        for _ in yaml.compose_all(text, Loader=Loader):
            pass
    except TooMuch:
        return True
    except (yaml.YAMLError, ValueError):
        return False  # not YAML at all: the checks leave it out themselves
    return False


def load(text: str):
    return yaml.load(text, Loader=Loader)
