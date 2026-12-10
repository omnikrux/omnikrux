"""The graph inside a state: nodes, lines, columns, folding and drift marks, from a stored state."""

import json

from omnikrux.infra.graph import mark_drift
from omnikrux.infra.models import Drift, Environment
from tests.infra.conftest import NOW, found
from tests.infra.test_environments import new_env


def res(type_, name, *deps, mode="managed", **attributes):
    return {
        "mode": mode,
        "type": type_,
        "name": name,
        "instances": [{"attributes": attributes, "dependencies": list(deps)}],
    }


STATE = [
    res("aws_vpc", "main", mode="data"),
    res("aws_subnet", "app", "data.aws_vpc.main"),
    res("aws_ebs_volume", "data"),
    # the state lists every ancestor, and one that is not in it
    res(
        "aws_instance",
        "web",
        "aws_subnet.app",
        "data.aws_vpc.main",
        "aws_ebs_volume.data",
        "aws_key_pair.gone",
        id="/vm/web",
    ),
    res("aws_lb", "front", "aws_instance.web"),
    res("aws_route53_record", "www", "aws_lb.front", "aws_instance.web"),
]


async def stored(infra, resources, drift=None) -> str:
    made = await new_env(infra.client)
    state = infra.app.state
    async with state.sessionmaker() as session:
        environment = await session.get(Environment, made["id"])
        environment.state = state.box.encrypt(json.dumps({"resources": resources}).encode())
        if drift:
            environment.drift = {"status": "drifted"}
            session.add(
                Drift(
                    id="d1",
                    environment_id=made["id"],
                    key=drift,
                    resource_type="vm",
                    provider="azure",
                    field="size",
                    found_at=NOW,
                    seen_at=NOW,
                    outcome="pending",
                )
            )
        await session.commit()
    return f"/api/infra/environments/{made['id']}/graph"


async def test_every_resource_is_a_node_with_its_lines_column_and_marks(infra):
    infra.readers["azure"].resources = [found("/vm/web")]
    await infra.synced()
    got = (await infra.client.get(await stored(infra, STATE, drift="web"))).json()
    nodes = {n["id"]: n for n in got["nodes"]}
    assert {i: n["column"] for i, n in nodes.items()} == {
        "data.aws_vpc.main": "outside",
        "aws_subnet.app": "network",
        "aws_ebs_volume.data": "blocks",
        "aws_instance.web": "running",
        "aws_lb.front": "users",
        "aws_route53_record.www": "users",
    }
    assert {(e["from"], e["to"]) for e in got["edges"]} == {
        ("aws_subnet.app", "data.aws_vpc.main"),
        ("aws_instance.web", "aws_subnet.app"),
        ("aws_instance.web", "aws_ebs_volume.data"),
        ("aws_lb.front", "aws_instance.web"),
        ("aws_route53_record.www", "aws_lb.front"),
    }
    web = nodes["aws_instance.web"]
    assert web["resource_id"] and web["drift"] == 1 and web["count"] == 1
    assert nodes["data.aws_vpc.main"]["external"] and not got["folded"]
    assert got["notes"] and "not in this state" in got["notes"][0]


async def test_a_name_that_ends_another_resources_id_does_not_match_it(infra):
    arn = "arn:aws:lambda:eu-west-1:1:function:api"
    infra.readers["azure"].resources = [found("/log-group:/aws/lambda/api"), found(arn)]
    await infra.synced()
    lambda_ = res("aws_lambda_function", "api", id="api", arn=arn)
    role = res("aws_iam_role", "api", id="api", arn="arn:aws:iam::1:role/api")
    got = (await infra.client.get(await stored(infra, [lambda_, role]))).json()
    ids = {n["type"]: n["resource_id"] for n in got["nodes"]}
    assert ids["aws_lambda_function"] and ids["aws_iam_role"] is None


def test_drift_goes_to_the_block_of_the_drifted_kind():
    nodes = {
        id_: {"id": id_, "name": "web", "external": False, "column": column,
              "resource_id": None, "drift": 0}
        for id_, column in (("aws_security_group.web", "network"), ("aws_instance.web", "running"))
    }  # fmt: skip
    mark_drift(nodes, [Drift(key="web", resource_type="vm", field="size")])
    assert [n["drift"] for n in nodes.values()] == [0, 1]


async def test_a_big_state_opens_folded_and_unfolds(infra):
    big = [res("aws_subnet", "app")]
    big += [res("aws_instance", f"w{i}", "aws_subnet.app") for i in range(301)]
    await infra.synced()
    url = await stored(infra, big)
    got = (await infra.client.get(url)).json()
    assert got["folded"] and [n["count"] for n in got["nodes"]] == [1, 301]
    assert got["edges"] == [{"from": "aws_instance.* (running)", "to": "aws_subnet.app"}]
    assert len((await infra.client.get(url + "?fold=off")).json()["nodes"]) == 302


async def test_no_state_and_no_environment(infra):
    await infra.synced()
    made = await new_env(infra.client)
    got = await infra.client.get(f"/api/infra/environments/{made['id']}/graph")
    assert (got.status_code, got.json()["detail"]["code"]) == (409, "no_state")
    assert (await infra.client.get("/api/infra/environments/none/graph")).status_code == 404
