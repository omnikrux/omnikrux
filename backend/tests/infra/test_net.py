"""The path check engine over the neutral model: the rule matrix that decides reachable,
blocked and not sure."""

from omnikrux.infra.net import (
    ALLOW,
    DENY,
    INTERNET,
    THE_INTERNET,
    UNSURE,
    End,
    Layer,
    Route,
    Rule,
    check,
    evaluate,
    reach,
)

ALL_OUT = Rule("egress all", ALLOW, "all", None, ["0.0.0.0/0"])
LOCAL = [Route("10.0.0.0/16", "local", "local")]


def sg(name, *ingress, egress=(ALL_OUT,)):
    return Layer(f"security group {name}", f"sg/{name}", False, list(ingress), list(egress))


def vm(name, addr, *layers, groups=(), routes=LOCAL, **kw):
    return End(name, "vm", "acct", f"id/{name}", "vpc-1", [addr], set(groups),
               list(layers), list(layers), routes, **kw)  # fmt: skip


def lb_and_web(web_rule: Rule):
    lb = vm("lb", "10.0.1.0/24", sg("lb-sg"), groups={"sg:lb-sg"})
    web = vm("web", "10.0.2.5/32", sg("web-sg", web_rule), groups={"sg:web-sg"})
    return lb, web


def test_security_group_naming_the_lb_group_is_reachable_with_hops():
    lb, web = lb_and_web(Rule("rule 1", ALLOW, "tcp", (443, 443), ["sg:lb-sg"]))
    got = check([lb], [web], "tcp", 443)
    assert got.verdict == "reachable" and got.sentence == "lb can reach web on TCP 443."
    assert [h.side for h in got.hops] == ["from", "route", "to"]
    assert got.hops[-1].text == "Allowed by rule 1: Allow TCP 443 from lb-sg"


def test_no_matching_rule_is_blocked_and_names_the_layer():
    lb, web = lb_and_web(Rule("rule 1", ALLOW, "tcp", (22, 22), ["sg:lb-sg"]))
    got = check([lb], [web], "tcp", 443)
    assert got.verdict == "blocked"
    assert "no rule in security group web-sg allows TCP 443 from 10.0.1.0/24" in got.sentence
    assert got.hops[-1].verdict == DENY and got.hops[-1].native_id == "sg/web-sg"


def test_ordered_layer_first_match_decides_and_deny_wins():
    acl = Layer("network ACL a", "acl/a", True, [
        Rule("rule 100", DENY, "tcp", (443, 443), ["10.0.1.0/24"], 100),
        Rule("rule 200", ALLOW, "all", None, ["0.0.0.0/0"], 200),
    ])  # fmt: skip
    verdict, text = evaluate(acl, False, "tcp", (443, 443), "10.0.1.0/24", set())
    assert verdict == DENY and text == "Blocked by rule 100: Deny TCP 443 from 10.0.1.0/24"
    assert evaluate(acl, False, "tcp", (80, 80), "10.0.1.0/24", set())[0] == ALLOW


def test_partial_cidr_and_unreadable_peer_are_unsure_never_allowed():
    rule = Rule("r", ALLOW, "tcp", None, ["10.0.1.0/25"])
    layer = sg("x", rule)
    assert evaluate(layer, False, "tcp", (443, 443), "10.0.1.0/24", set())[0] == UNSURE
    unread = sg("y", Rule("r", ALLOW, "tcp", None, ["?a prefix list (pl-1)"]))
    verdict, text = evaluate(unread, False, "tcp", (443, 443), "10.0.1.5/32", set())
    assert verdict == UNSURE and "prefix list" in text


def test_stateless_rule_needs_its_replies_let_out():
    acl = Layer("network ACL a", "acl/a", True,
                [Rule("rule 100", ALLOW, "tcp", (443, 443), ["0.0.0.0/0"], 100, stateless=True)],
                [Rule("rule 100", ALLOW, "tcp", (80, 80), ["0.0.0.0/0"], 100, stateless=True)])  # fmt: skip
    lb = vm("lb", "10.0.1.0/24", sg("lb-sg"))
    web = vm("web", "10.0.2.5/32", acl, sg("w", Rule("r", ALLOW, "all", None, ["*"])))
    got = check([lb], [web], "tcp", 443)
    assert got.verdict == "blocked" and "replies (ports 1024-65535) are blocked" in got.sentence
    acl.egress.append(Rule("rule 110", ALLOW, "tcp", (1024, 65535), ["0.0.0.0/0"], 110, True))
    assert check([lb], [web], "tcp", 443).verdict == "reachable"


def test_internet_needs_a_public_address_and_whole_internet_rule():
    rule = Rule("r", ALLOW, "tcp", (443, 443), ["0.0.0.0/0"])
    web = vm("web", "10.0.2.5/32", sg("w", rule), internet=DENY,
             internet_why="web has no public address.")  # fmt: skip
    got = check([THE_INTERNET], [web], "tcp", 443)
    assert got.verdict == "blocked" and "no public address" in got.sentence
    assert got.reasons == ["The security group w allows TCP 443 from anywhere."]
    assert check([THE_INTERNET], [web], "tcp", 22).reasons == []  # the rules block it too
    web.internet_why = "web's subnet has no route to an internet gateway."
    web.ingress.insert(0, sg("subnet-filter", rule))  # the outer layer is not the one to name
    assert check([THE_INTERNET], [web], "tcp", 443).reasons == [
        "Only the route blocks this. The security group w allows TCP 443 from anywhere."
    ]
    web.internet = ALLOW
    assert check([THE_INTERNET], [web], "tcp", 443).verdict == "reachable"
    web.ingress = [sg("w", Rule("r", ALLOW, "tcp", None, ["8.8.8.0/24"]))]
    assert check([THE_INTERNET], [web], "tcp", 443).verdict == "unsure"
    web.ingress = [sg("w", Rule("r", ALLOW, "tcp", None, ["10.0.0.0/8"]))]
    assert check([THE_INTERNET], [web], "tcp", 443).verdict == "blocked"  # private never matches
    web.ingress = [sg("w", Rule("r", ALLOW, "tcp", None, [INTERNET]))]
    assert check([THE_INTERNET], [web], "tcp", 443).verdict == "reachable"


def test_routes_appliance_blackhole_and_peering():
    a = vm(
        "a", "10.0.1.5/32", sg("a"), routes=[*LOCAL, Route("10.0.9.0/24", "eni-fw", "appliance")]
    )
    b = vm("b", "10.0.9.5/32", sg("b", Rule("r", ALLOW, "all", None, ["*"])))
    got = check([a], [b], "tcp", 443)
    assert got.verdict == "unsure" and any("network appliance" in r for r in got.reasons)
    a.routes = [*LOCAL, Route("10.0.9.0/24", "pcx-1", "blackhole")]
    assert check([a], [b], "tcp", 443).verdict == "blocked"
    b.network, b.addrs = "vpc-2", ["10.1.9.5/32"]
    a.routes = LOCAL
    assert check([a], [b], "tcp", 443).verdict == "blocked"  # no route to the other network
    a.routes = [*LOCAL, Route("10.1.0.0/16", "pcx-1", "peering")]
    b.routes = [Route("10.1.0.0/16", "local", "local")]  # no route back to a
    got = check([a], [b], "tcp", 443)
    assert got.verdict == "unsure" and any("no route back to 10.0.1.5/32" in r for r in got.reasons)
    b.routes = [*b.routes, Route("10.0.0.0/16", "pcx-1", "peering")]
    assert check([a], [b], "tcp", 443).verdict == "reachable"


def test_a_nat_or_internet_route_turns_a_block_into_unsure():
    a = vm("a", "10.0.1.5/32", sg("a"), routes=[*LOCAL, Route("0.0.0.0/0", "nat-1", "nat")])
    b = vm("b", "203.0.113.5/32", sg("b", Rule("r", ALLOW, "tcp", (443, 443), ["10.9.0.0/16"])))
    got = check([a], [b], "tcp", 443)
    assert got.verdict == "unsure" and any("different source address" in r for r in got.reasons)


def test_an_unread_route_makes_a_missing_route_unsure():
    a = vm(
        "a", "10.0.1.5/32", sg("a"), routes=[*LOCAL, Route("?a prefix list (pl-1)", "nat-1", "nat")]
    )
    b = vm("b", "10.1.9.5/32", sg("b", Rule("r", ALLOW, "all", None, ["*"])))
    b.network = "vpc-2"
    got = check([a], [b], "tcp", 443)
    assert got.verdict == "unsure" and any("a prefix list (pl-1)" in r for r in got.reasons)
    a.routes = LOCAL
    assert check([a], [b], "tcp", 443).verdict == "blocked"


def test_edge_layers_are_skipped_inside_one_subnet():
    acl = Layer(
        "network ACL acl-1",
        "acl-1",
        True,
        [Rule("rule 100", ALLOW, "tcp", (443, 443), ["*"], 100)],
        [Rule("rule 100", ALLOW, "all", None, ["*"], 100)],
        edge=True,
    )
    web = Rule("r", ALLOW, "tcp", (5432, 5432), ["*"])
    a = vm("a", "10.0.1.5/32", sg("a"), acl, subnet="sn-1")
    b = vm("b", "10.0.1.6/32", sg("b", web), acl, subnet="sn-1")
    assert check([a], [b], "tcp", 5432).verdict == "reachable"
    b.subnet = "sn-2"
    assert check([a], [b], "tcp", 5432).verdict == "blocked"


def test_caveat_or_mixed_addresses_make_it_unsure():
    lb, web = lb_and_web(Rule("rule 1", ALLOW, "tcp", (443, 443), ["10.0.1.0/24"]))
    other = vm("lb", "10.0.3.0/24", sg("lb-sg"))
    got = check([lb, other], [web], "tcp", 443)
    assert got.verdict == "unsure" and got.reasons[0].startswith("It depends on the address")
    lb.unsure = ["This load balancer keeps the client's address."]
    got = check([lb], [web], "tcp", 443)
    assert got.verdict == "unsure" and "keeps the client's address" in got.reasons[-1]


def test_reach_lists_rules_in_cloud_order_with_tones():
    web = vm("web", "10.0.2.5/32", Layer("NSG n", "nsg/n", True, [
        Rule("deny-ssh", DENY, "tcp", (22, 22), ["*"], 100),
        Rule("allow-web", ALLOW, "tcp", (443, 443), ["?the service tag Storage"], 200),
    ]), internet=DENY, internet_why="It has no public address.")  # fmt: skip
    got = reach(web)
    assert [r["tone"] for r in got] == ["info", DENY, UNSURE]
    assert got[1]["text"] == "deny-ssh: Deny TCP 22 from * (NSG n)"
