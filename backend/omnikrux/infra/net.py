"""The path check and the network side of access, over one neutral model that each cloud's
debug reader maps its own rules into. No I/O: readers fill `End`s, this decides.

Every check answers allow, deny or unsure and says why in plain words. Unsure is never rounded
up to allow: a wrong "reachable" misleads the user in the middle of an incident.
"""

import ipaddress
from dataclasses import dataclass, field
from itertools import product

from omnikrux.infra.providers.base import rule_row

ALLOW, DENY, UNSURE = "allow", "deny", "unsure"
EPHEMERAL = (1024, 65535)  # where replies go back to; what stateless rules must let out again
INTERNET = "internet"  # a group name: the rule names the whole internet (Azure's Internet tag)
_FULL, _PART, _NONE = 2, 1, 0


@dataclass
class Rule:
    name: str  # plain words: "rule 100", "allow-https"
    action: str  # ALLOW or DENY
    protocol: str  # tcp, udp, icmp, all (or the protocol number as text)
    ports: tuple[int, int] | None  # None: every port
    # CIDRs; "*" for anything; a name an End carries in `groups` ("sg:sg-1", "tag:web");
    # "?<why>" when the reader cannot resolve it (a prefix list, a service tag).
    peers: list[str]
    priority: int = 0  # in a `first` layer the lowest decides
    stateless: bool = False  # replies need their own rule (AWS network ACLs, some OCI rules)


@dataclass
class Layer:
    """One place where traffic is checked: a security group, an NSG, a network ACL, ..."""

    name: str  # "security group web-sg", "network ACL acl-1"
    native_id: str | None
    first: bool  # True: rules by priority, the first that matches decides; False: any allow wins
    ingress: list[Rule] = field(default_factory=list)
    egress: list[Rule] = field(default_factory=list)
    # Nothing matched: deny. Readers add a cloud's implied rules (GCP's allow-all egress) as rules.
    edge: bool = False  # checked only where traffic crosses a subnet edge (AWS network ACLs)
    unread: str = ""  # why this place could not be checked; its step is then "not sure"


@dataclass
class Route:
    cidr: str
    target: str  # the target's id or name, as shown
    kind: str  # local, internet, nat, peering, appliance, gateway, blackhole, other


@dataclass
class End:
    """One side of a path, as seen from one subnet (a load balancer in three subnets is three)."""

    name: str
    kind: str  # vm, database, lb, internet
    cloud: str | None = None  # the account it lives in; None for the internet
    native_id: str | None = None
    network: str | None = None  # its VPC, VNet, network or VCN
    addrs: list[str] = field(default_factory=list)  # private CIDRs it sends from and is reached at
    groups: set[str] = field(default_factory=set)  # names rules can point at
    egress: list[Layer] = field(default_factory=list)  # checked when it sends, in order
    ingress: list[Layer] = field(default_factory=list)  # checked when it receives, in order
    routes: list[Route] | None = None  # its subnet's routes; None: not read
    # Can the internet reach its address at all (public address and route), and why not.
    internet: str = UNSURE
    internet_why: str = ""
    unsure: list[str] = field(default_factory=list)  # what the reader knows it cannot check
    subnet: str | None = None  # its subnet's id, where the cloud has edge-only layers
    ipv6_only: bool = False  # public over IPv6 alone, which no rule here is read for


THE_INTERNET = End("the internet", "internet", addrs=["0.0.0.0/0"])


@dataclass
class Hop:
    side: str  # from, route, to
    name: str
    native_id: str | None
    verdict: str
    text: str


@dataclass
class Answer:
    verdict: str  # reachable, blocked, unsure
    sentence: str
    reasons: list[str]
    hops: list[Hop]


# ---------------------------------------------------------------- matching


def _net(text: str):
    try:
        return ipaddress.ip_network(text, strict=False)
    except ValueError:
        return None


def _peer(peer: str, addr: str, groups: set[str], internet: bool) -> int:
    if peer == "*" or peer in groups:
        return _FULL
    if internet and peer == INTERNET:
        return _FULL
    net, mine = _net(peer), _net(addr)
    if net is None or mine is None or net.version != mine.version:
        return _NONE
    if internet:  # the whole internet: only a /0 covers it; private ranges never come from it
        if net.prefixlen == 0:
            return _FULL
        return _NONE if net.is_private else _PART
    if mine.subnet_of(net):
        return _FULL
    return _PART if mine.overlaps(net) else _NONE


def _ports(rule: tuple[int, int] | None, want: tuple[int, int]) -> int:
    if rule is None or (rule[0] <= want[0] and want[1] <= rule[1]):
        return _FULL
    return _PART if rule[0] <= want[1] and want[0] <= rule[1] else _NONE


def _match(
    rule: Rule, proto: str, ports: tuple[int, int], addr, groups, internet
) -> tuple[int, str]:
    """How fully `rule` covers this traffic, and why when it covers only part of it."""
    if rule.protocol not in ("all", proto):
        return _NONE, ""
    on_ports = _ports(rule.ports, ports)
    if on_ports == _NONE:
        return _NONE, ""
    unknown = [p[1:] for p in rule.peers if p.startswith("?")]
    best = max((_peer(p, addr, groups, internet) for p in rule.peers if not p.startswith("?")),
               default=_NONE)  # fmt: skip
    if best == _NONE and unknown:
        return _PART, f"{rule.name} names {unknown[0]}"
    if best == _NONE:
        return _NONE, ""
    if best == _PART:
        return _PART, f"{rule.name} covers only part of {_who(addr, internet)}"
    if on_ports == _PART:
        return _PART, f"{rule.name} covers only some of ports {ports[0]}-{ports[1]}"
    return _FULL, ""


def _who(addr: str, internet: bool) -> str:
    return "the internet" if internet else addr


def describe(rule: Rule, out: bool) -> str:
    """ "rule 100: Allow TCP 443 from 10.0.0.0/16"."""
    ports = None if rule.ports is None else (
        str(rule.ports[0]) if rule.ports[0] == rule.ports[1] else f"{rule.ports[0]}-{rule.ports[1]}"
    )  # fmt: skip
    peers = [p[1:] if p.startswith("?") else p.split(":", 1)[-1] if ":" in p and _net(p) is None
             else p for p in rule.peers]  # fmt: skip
    shown = rule_row(out, rule.action == ALLOW, rule.protocol, ports, peers)[1]
    return f"{rule.name}: {shown}"


def evaluate(layer: Layer, out: bool, proto: str, ports: tuple[int, int], addr: str,
             groups: set[str], internet: bool = False) -> tuple[str, str]:  # fmt: skip
    """What `layer` does to traffic leaving (out) or entering its owner, and the words why."""
    if layer.unread:
        return UNSURE, layer.unread
    rules = layer.egress if out else layer.ingress
    way = "to" if out else "from"
    if layer.first:
        for rule in sorted(rules, key=lambda r: r.priority):
            got, why = _match(rule, proto, ports, addr, groups, internet)
            if got == _FULL:
                verb = "Allowed" if rule.action == ALLOW else "Blocked"
                return rule.action, f"{verb} by {describe(rule, out)}"
            if got == _PART:
                return UNSURE, f"Not sure: {why}"
        return (
            DENY,
            f"Blocked: no rule in {layer.name} matches {proto.upper()} {way} {_who(addr, internet)}",
        )
    partial = ""
    for rule in rules:
        if rule.action != ALLOW:
            continue
        got, why = _match(rule, proto, ports, addr, groups, internet)
        if got == _FULL:
            return ALLOW, f"Allowed by {describe(rule, out)}"
        if got == _PART and not partial:
            partial = why
    if partial:
        return UNSURE, f"Not sure: {partial}"
    return (
        DENY,
        f"Blocked: no rule in {layer.name} allows {proto.upper()} {_span(ports)} {way} {_who(addr, internet)}",
    )


def _span(ports: tuple[int, int]) -> str:
    return str(ports[0]) if ports[0] == ports[1] else f"{ports[0]}-{ports[1]}"


def _stateless(layer: Layer, out: bool, proto, ports, addr, groups, internet) -> bool:
    """Did a stateless rule decide (so the replies need a rule of their own)?"""
    rules = layer.egress if out else layer.ingress
    ordered = sorted(rules, key=lambda r: r.priority) if layer.first else rules
    for rule in ordered:
        if _match(rule, proto, ports, addr, groups, internet)[0] == _FULL and rule.action == ALLOW:
            return rule.stateless
    return False


# ---------------------------------------------------------------- the path


def _longest(routes: list[Route], addr: str) -> Route | None:
    mine, best = _net(addr), None
    for route in routes:
        net = _net(route.cidr)
        if mine is None or net is None or net.version != mine.version or not mine.subnet_of(net):
            continue
        if best is None or net.prefixlen > _net(best.cidr).prefixlen:
            best = route
    return best


_THROUGH = {"appliance": "a network appliance", "gateway": "a VPN or transit gateway",
            "nat": "a NAT gateway", "other": "a hop", "internet": "an internet gateway"}  # fmt: skip


def public_ipv6(end: End, addresses: list) -> None:
    """For a network card with no public IPv4 address: a public IPv6 one makes the answer unsure."""
    if any(a and ipaddress.ip_address(a.split("/")[0]).is_global for a in addresses):
        public_over_ipv6_only(end)


def public_over_ipv6_only(end: End) -> None:
    end.internet, end.ipv6_only = UNSURE, True
    end.internet_why = f"{end.name} has a public IPv6 address, which this check does not read."


def _route(a: End, b: End, addr: str, src: str) -> tuple[Hop, str]:
    """The route hop, and the kind of route it matched ("" when none did)."""
    if a.kind == "internet":
        return Hop("route", "From the internet", None, b.internet, b.internet_why or (
            "It has a public address and a route from the internet." if b.internet == ALLOW
            else "OmniKrux can't tell whether the internet can reach it.")), ""  # fmt: skip
    if a.cloud != b.cloud:
        return Hop("route", "Between accounts", None, UNSURE,
                   "The two ends are in different cloud accounts; OmniKrux checks paths inside one."), ""  # fmt: skip
    route = _longest(a.routes, addr) if a.routes is not None else None
    same = a.network is not None and a.network == b.network
    if a.routes is None:
        verdict = ALLOW if same else UNSURE
        text = "Inside the same network." if same else "The routes of the first end were not read."
        return Hop("route", "Route", None, verdict, text), ""
    if route is None:
        if same:
            return Hop("route", "Route", None, ALLOW, "Inside the same network."), ""
        unread = next((r for r in a.routes if r.cidr.startswith("?")), None)
        if unread:  # a route the reader could not read may be the one that applies
            return Hop("route", "Route", None, UNSURE,
                       f"{a.name}'s subnet has {unread.cidr[1:]}, which OmniKrux can't read."), ""  # fmt: skip
        return Hop("route", "Route", None, DENY, f"No route from {a.name}'s subnet to {addr}."), ""
    name = f"Route {route.cidr} to {route.target}"
    if route.kind == "local":
        return Hop("route", name, None, ALLOW, "Inside the same network."), route.kind
    if route.kind == "peering":
        if b.routes is not None:  # the replies need a route back to the sender
            back = _longest(b.routes, src)
            if back is not None and back.kind == "blackhole":
                return Hop("route", name, route.target, DENY,
                           f"The route back to {src} is a blackhole: its target is gone."), route.kind  # fmt: skip
            if back is None or back.kind not in ("local", "peering"):
                return Hop("route", name, route.target, UNSURE,
                           f"{b.name}'s subnet has no route back to {src}."), route.kind  # fmt: skip
        return Hop("route", name, route.target, ALLOW,
                   f"Through the peering {route.target}."), route.kind  # fmt: skip
    if route.kind == "blackhole":
        return Hop("route", name, None, DENY,
                   f"The route to {route.cidr} is a blackhole: its target is gone."), route.kind  # fmt: skip
    what = _THROUGH.get(route.kind, "a hop")
    return Hop("route", name, route.target, UNSURE,
               f"Traffic to {addr} goes through {what} ({route.target}), which OmniKrux can't see into."), route.kind  # fmt: skip


def _pair(a: End, b: End, proto: str, port: int, src: str, dst: str) -> list[Hop]:
    ports = (port, port)
    net_in = a.kind == "internet"
    if net_in and b.ipv6_only:  # IPv4 rules say nothing about who reaches it
        return [_route(a, b, dst, src)[0]]
    hops: list[Hop] = []
    inside = a.subnet is not None and a.subnet == b.subnet  # edge layers never see this traffic
    for layer in a.egress:
        if layer.edge and inside:
            continue
        verdict, text = evaluate(layer, True, proto, ports, dst, b.groups)
        if verdict == ALLOW and _stateless(layer, True, proto, ports, dst, b.groups, False):
            verdict, text = _replies(layer, False, proto, dst, b.groups, False, text)
        hops.append(Hop("from", layer.name, layer.native_id, verdict, text))
    route, kind = _route(a, b, dst, src)
    hops.append(route)
    for layer in b.ingress:
        if layer.edge and inside:
            continue
        verdict, text = evaluate(layer, False, proto, ports, src, a.groups, net_in)
        if verdict == ALLOW and _stateless(layer, False, proto, ports, src, a.groups, net_in):
            verdict, text = _replies(layer, True, proto, src, a.groups, net_in, text)
        if verdict == DENY and kind in ("nat", "internet"):  # B sees the gateway's address, not src
            verdict = UNSURE
            text = f"Not sure: the traffic leaves through {route.native_id}, so {b.name} sees a different source address."
        hops.append(Hop("to", layer.name, layer.native_id, verdict, text))
    return hops


def _replies(layer, out, proto, addr, groups, internet, text) -> tuple[str, str]:
    """A stateless rule let the traffic through; its replies need a rule of their own."""
    verdict, why = evaluate(layer, out, proto, EPHEMERAL, addr, groups, internet)
    if verdict == ALLOW:
        return ALLOW, f"{text}; replies allowed by {why.removeprefix('Allowed by ')}"
    if verdict == DENY:
        return (
            DENY,
            f"{text}, but the replies (ports 1024-65535) are blocked: {why.removeprefix('Blocked: ')}",
        )
    return UNSURE, f"{text}; replies: {why}"


def _verdict(hops: list[Hop]) -> str:
    if any(h.verdict == DENY for h in hops):
        return DENY
    return UNSURE if any(h.verdict == UNSURE for h in hops) else ALLOW


def _only_route(hops: list[Hop], what: str, source: str) -> list[str]:
    """Says when the rules would let the path through, so that one other change opens it."""
    rules = [h for h in hops if h.side != "route"]
    into = [h for h in rules if h.side == "to"]
    if not into or any(h.verdict != ALLOW for h in rules):
        return []
    # the last inbound layer is the one closest to the target: the security group, not the ACL
    allows = f"The {into[-1].name} allows {what} from {source}."
    # a missing public address blocks too, but then the route is not what to name
    route = any(h.verdict == DENY and "route" in h.text for h in hops if h.side == "route")
    return [f"Only the route blocks this. {allows}" if route else allows]


def check(froms: list[End], tos: list[End], proto: str, port: int) -> Answer:
    """Can every address of `froms` reach every address of `tos` on proto/port?"""
    if not froms or not tos:
        raise ValueError("both ends need at least one view")
    a_name, b_name = froms[0].name, tos[0].name
    what = f"{proto.upper()} {port}"
    results = []
    for a, b in product(froms, tos):
        for src, dst in product(a.addrs or ["?"], b.addrs or ["?"]):
            hops = _pair(a, b, proto, port, src, dst) if "?" not in (src, dst) or (a.kind == "internet" and b.ipv6_only) else [
                Hop("route", "Addresses", None, UNSURE, "OmniKrux doesn't know this end's address.")
            ]  # fmt: skip
            results.append((src, dst, hops, _verdict(hops)))
    caveats = list(dict.fromkeys(c for e in (*froms, *tos) for c in e.unsure))
    verdicts = {r[3] for r in results}
    first = next((r for r in results if r[3] != ALLOW), results[0])
    hops = first[2]
    reasons = [h.text for h in hops if h.verdict == UNSURE] + caveats
    if verdicts == {DENY} and not caveats:
        block = next(h for h in hops if h.verdict == DENY)
        open_after = _only_route(hops, what, "anywhere" if froms[0].kind == "internet" else a_name)
        sentence = f"{a_name} can't reach {b_name} on {what}. {block.text.rstrip('.')}."
        if froms[0].kind == "internet":  # "the internet" starts it; a resource's name stays
            sentence = sentence[0].upper() + sentence[1:]
        return Answer("blocked", sentence, open_after, hops)
    if verdicts == {ALLOW} and not caveats:
        return Answer("reachable", f"{a_name} can reach {b_name} on {what}.", [], hops)
    if len(verdicts) > 1:
        reasons.insert(0, f"It depends on the address: from {first[0]} to {first[1]} the answer is "
                          f"{'blocked' if first[3] == DENY else 'not sure'}, elsewhere it differs.")  # fmt: skip
    if verdicts == {DENY}:
        block = next(h for h in hops if h.verdict == DENY)
        reasons.insert(0, f"{block.text}, but OmniKrux can't check everything on this path.")
    return Answer("unsure", f"OmniKrux isn't sure {a_name} can reach {b_name} on {what}.",
                  list(dict.fromkeys(reasons)), hops)  # fmt: skip


def reach(end: End) -> list[dict]:
    """Who can reach `end`, from the rules of its inbound layers, as sentences:
    {text, tone: allow|deny|unsure|info, native_id}. Rules are listed as the cloud orders them."""
    out = []
    if end.internet == ALLOW:
        out.append({"text": "It has a public address and a route from the internet, so the "
                            "internet reaches it where the rules below allow.",
                    "tone": "info", "native_id": None})  # fmt: skip
    elif end.internet_why:
        text = end.internet_why
        if end.internet == DENY:
            text = (f"Not reachable from the internet: {text} The rules below apply to traffic "
                    "that can get to it.")  # fmt: skip
        out.append({"text": text, "tone": "info", "native_id": None})
    for layer in end.ingress:
        rules = sorted(layer.ingress, key=lambda r: r.priority) if layer.first else layer.ingress
        for rule in rules:
            tone = UNSURE if any(p.startswith("?") for p in rule.peers) else rule.action
            where = "" if rule.name == layer.name else f" ({layer.name})"
            out.append({"text": f"{describe(rule, False)}{where}", "tone": tone,
                        "native_id": layer.native_id})  # fmt: skip
    if len(end.ingress) > 1:
        out.append({"text": "Traffic must pass every one of these: " + ", then ".join(
            layer.name for layer in end.ingress) + ".", "tone": "info", "native_id": None})  # fmt: skip
    out += [{"text": c, "tone": UNSURE, "native_id": None} for c in end.unsure]
    return out
