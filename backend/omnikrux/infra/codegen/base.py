"""What the cloud writers share: names, tags, links between definitions and the output."""

import hashlib
import re

from omnikrux.infra.codegen.hcl import Ref, block


class Broken(Exception):
    """A definition that cannot be written as it stands."""


def ident(text: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_]", "_", str(text))
    return safe if safe and not safe[0].isdigit() else f"_{safe}"


def slug(text: str, limit: int = 63, sep: str = "-") -> str:
    """A cloud name: lower case letters, digits and `sep`; too long ends in a short hash."""
    safe = re.sub(r"[^a-z0-9]+", sep, str(text).lower()).strip("-") or "x"
    if len(safe) <= limit:
        return safe
    tail = hashlib.sha256(safe.encode()).hexdigest()[:6]
    return safe[: limit - 6].rstrip("-") + tail


class Doc:
    def __init__(self, environment: dict) -> None:
        self.endpoints = environment.get("endpoints")  # a CloudEndpoints, for a local fake
        self.service = environment.get("service") or "service"
        self.env = environment.get("name") or "env"
        self.defs = {d.get("key"): d for d in environment.get("definitions") or []}
        self.main: dict[str, str] = {}  # head -> block, in order, written once
        self.variables: dict[str, str] = {}
        self.imports: list[str] = []

    def add(self, head: str, data: dict) -> None:
        text = block(head, data)
        if self.main.setdefault(head, text) != text:
            raise Broken(f"two things would be written as {head}: rename one of the keys")

    def variable(self, name: str, description: str, sensitive: bool = False) -> Ref:
        self.variables[name] = block(
            f'variable "{name}"',
            {"description": description, "type": Ref("string"), "sensitive": sensitive or None},
        )
        return Ref(f"var.{name}")


class One:
    """One definition being written, with its provider alias."""

    def __init__(self, doc: Doc, definition: dict, alias: str) -> None:
        self.doc = doc
        self.d = definition
        self.alias = alias
        self.key = definition["key"]
        self.n = ident(self.key)
        self.core = definition.get("core") or {}
        self.extras = {
            k: v for k, v in (definition.get("extras") or {}).items() if not k.startswith("_")
        }
        self.adopted = bool(definition.get("adopted_from"))
        self.region = definition.get("region") or ""
        self.main = ""  # the address of the resource that stands for the definition
        self._records: dict[tuple[str, str], str] = {}

    def name(self, limit: int = 63, suffix: str = "") -> str:
        full = "-".join(filter(None, (self.doc.service, self.doc.env, self.key, suffix)))
        return slug(full, limit)

    def tags(self, **more) -> dict | None:
        """Only on what OmniKrux creates: an adopted resource keeps the tags it has (extras)."""
        if self.adopted:
            return None
        return {
            **more,
            "service": slug(self.doc.service),
            "environment": slug(self.doc.env),
            "managed-by": "omnikrux",
        }

    def new(self, value):
        """A value only a newly created resource gets."""
        return None if self.adopted else value

    def password(self) -> Ref:
        return self.doc.variable(f"{self.n}__password", f"password:{self.key}", sensitive=True)

    def record_suffix(self, typed: str, kind: str = "") -> str:
        """The name part of a DNS record's address. "@" and "*" read the same, so the later one
        of the two is spelled out; a record that is alone keeps the address it has."""
        # shortcut: the order of the records decides which keeps the plain name, so deleting or
        # adding the other one can plan a replace; remember the name per record if that bites
        safe = typed.replace("*", "wildcard").replace(".", "_dot_")
        for suffix in (typed, safe, f"{safe}_{hashlib.sha256(typed.encode()).hexdigest()[:6]}"):
            label = re.sub(r"[^A-Za-z0-9_]", "_", suffix)
            if self._records.setdefault((kind, label), typed) == typed:
                return suffix
        return typed

    def resource(
        self,
        kind: str,
        data: dict,
        suffix: str = "",
        extras: bool = False,
        keep: tuple = (),
        ignore: tuple = (),
    ) -> str:
        """Writes one resource; the main one takes the extras, which win over what is written.
        An adopted one keeps what the cloud has for each name in `keep` that is not written;
        `ignore` is never changed after creation, written or not."""
        # the engine reads the key back from a name: `<key>` or `<key>__<suffix>`
        name = f"{self.n}__{re.sub(r'[^A-Za-z0-9_]', '_', str(suffix))}" if suffix else self.n
        provider = kind.split("_", 1)[0]
        if extras:
            self.main = f"{kind}.{name}"
            data = data | self.extras
            # an adopted resource must not lose what was not read, tags above all
            if provider in ("aws", "azurerm"):
                keep = (*keep, "tags")
            elif provider == "hcloud":
                keep = (*keep, "labels")
            ignored = [*ignore, *(n for n in keep if self.adopted and data.get(n) is None)]
            if ignored:
                data["lifecycle"] = [{"ignore_changes": Ref(f"[{', '.join(ignored)}]")}]
        self.doc.add(
            f'resource "{kind}" "{name}"',
            {"provider": Ref(f"{provider}.{self.alias}"), **data},
        )
        return f"{kind}.{name}"

    def data(self, kind: str, data: dict, suffix: str = "") -> str:
        provider = kind.split("_", 1)[0]
        name = f"_shared_{self.alias}{suffix}"
        self.doc.add(
            f'data "{kind}" "{name}"', {"provider": Ref(f"{provider}.{self.alias}"), **data}
        )
        return f"data.{kind}.{name}"

    def linked(self, kind: str, type_: str) -> list[dict]:
        found = []
        for link in self.d.get("links") or []:
            if link.get("kind") != kind:
                continue
            target = self.doc.defs.get(link.get("to"))
            if target is None or target.get("type") != type_:
                raise Broken(f"{self.key}: its link to {link.get('to')} needs a {type_}")
            found.append(target)
        return found

    def one(self, kind: str, type_: str) -> dict | None:
        found = self.linked(kind, type_)
        return found[0] if found else None

    def network(self) -> dict | None:
        return self.one("network", "network")

    def subnets(self, network: dict | None, public: bool | None = None) -> list[str]:
        """The tf names of the network's subnets, those matching `public` first."""
        if network is None:
            return []
        listed = (network.get("core") or {}).get("subnets") or []
        if public is not None:
            listed = sorted(listed, key=lambda s: bool(s.get("public")) != public)
        return [ident(f"{network['key']}__{s.get('name')}") for s in listed]

    def peer(self, peer: str) -> tuple[str, dict] | None:
        """A rule's peer when it names another definition. Never guessed: unknown breaks."""
        target = self.doc.defs.get(peer)
        if target is None:
            return None
        return target.get("type", ""), target


def span(ports: str) -> tuple[int, int] | None:
    if not ports:
        return None
    low, _, high = str(ports).partition("-")
    return int(low), int(high or low)


def is_cidr(text: str) -> bool:
    return "/" in text or ":" in text
