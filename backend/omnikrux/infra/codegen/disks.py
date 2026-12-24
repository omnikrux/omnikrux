"""Where each data disk sits inside its machine: Proxmox's scsiN, VMware's diskN, AWS's /dev/sdX
and Azure's lun, counted from 1. The place is kept in the definition (`extras._slot`) so a disk
never moves when another is added or removed. Only the server writes it."""

from itertools import count

SLOT = "_slot"
_NUMBERED = ("proxmox", "vsphere")  # before places were kept: numbered by key
_FIRST = ("aws", "azure")  # before places were kept: always the first place


def _attached(definitions) -> list[tuple[str, dict]]:
    """(machine, definition) of each data disk that has a place, by key."""
    found = []
    for d in definitions or []:
        if d.get("type") != "disk" or d.get("provider") not in _NUMBERED + _FIRST:
            continue
        links = d.get("links") or []
        machine = next((x.get("to") for x in links if x.get("kind") == "attach"), None)
        if machine:
            found.append((machine, d))
    return sorted(found, key=lambda x: str(x[1].get("key")))


def slots(definitions) -> dict[tuple[str, str], int]:
    """(machine, disk key) to its place. One stored without has the place the code gave it then."""
    found, number = {}, {}
    for machine, d in _attached(definitions):
        number[machine] = number.get(machine, 0) + 1
        then = number[machine] if d["provider"] in _NUMBERED else 1
        found[machine, d["key"]] = (d.get("extras") or {}).get(SLOT) or then
    return found


def unplaced(definitions) -> bool:
    """A plan made before places were kept: its code may number the disks anew."""
    return any(SLOT not in (d.get("extras") or {}) for _, d in _attached(definitions))


def without(definitions) -> list[dict]:
    """The definitions with no places: what a client sends and sees, and what saves compare."""
    return [
        d | {"extras": {k: v for k, v in d["extras"].items() if k != SLOT}}
        if SLOT in (d.get("extras") or {})
        else d
        for d in definitions or []
    ]


def place(definitions, applied, before=None, failed=(), attached=None) -> list[dict]:
    """The definitions with each data disk's place. A disk keeps the one it has in the cloud, else
    the one in `before`; a new one takes the lowest that is free. A place held in the cloud is not
    given away until an apply without its disk succeeds.

    The cloud is `applied`, then what each apply that `failed` since (definitions, keys it
    finished), then `attached` (key to place, read from the state of AWS and Azure). A failed
    plan made before places were kept counts only for the machines its apply finished."""
    existing, drafted, attached = slots(applied), slots(before), attached or {}
    for planned, done in failed:
        old = unplaced(planned)
        existing |= {at: n for at, n in slots(planned).items() if not old or at[0] in done}
    for machine, d in _attached(definitions):
        if d["key"] in attached:
            existing[machine, d["key"]] = attached[d["key"]]
    held = {(machine, slot) for (machine, _), slot in existing.items()}

    def rank(item):
        machine, d = item
        known = 0 if (machine, d["key"]) in existing else 1 if (machine, d["key"]) in drafted else 2
        return known, d["key"] not in attached

    used, given = set(), {}
    for machine, d in sorted(_attached(definitions), key=rank):
        at = machine, d["key"]
        slot = existing.get(at) or drafted.get(at)
        if not slot or (machine, slot) in used or (at not in existing and (machine, slot) in held):
            slot = next(n for n in count(1) if (machine, n) not in used | held)
        used.add((machine, slot))
        given[d["key"]] = slot
    return [
        d | {"extras": {**(d.get("extras") or {}), SLOT: given[d["key"]]}}
        if d.get("type") == "disk" and d.get("key") in given
        else d
        for d in without(definitions)
    ]
