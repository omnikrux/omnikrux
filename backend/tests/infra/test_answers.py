"""Answer many questions at once, change an answer, and add a secret by hand."""

import json
import logging

from sqlalchemy import select, update

from omnikrux.infra.environments import label
from omnikrux.infra.models import Environment, Question, Secret, SplitMember, SplitState
from tests.infra.conftest import NOW
from tests.infra.test_codify import accepted, call, code_of, codify, fake, stored, written  # noqa: F401

TYPED = "hand-typed-VALUE-8c1f"


async def secret_questions(infra):
    return [q for q in await call(infra, "GET", "/questions") if q["kind"] == "returned_secret"]


async def test_many_at_once_reports_each_and_keeps_failures_open(infra, fake):  # noqa: F811
    fake.until["aws_lambda_function"] = {"environment"}
    await codify(infra, (await accepted(infra)).values())
    ids = [q["id"] for q in await secret_questions(infra)]
    assert len(ids) == 2
    body = {"question_ids": [*ids, "nope"], "answer": {"choice": "ignore"}}
    refused = await call(infra, "POST", "/questions-many", body)
    assert refused["answered"] == [] and len(refused["failed"]) == 3  # a reason is needed
    assert {f["code"] for f in refused["failed"]} == {"invalid", "not_found"}
    body["answer"]["reason"] = "Rotated by the app team"
    done = await call(infra, "POST", "/questions-many", body)
    assert sorted(done["answered"]) == sorted(ids)
    assert [f["id"] for f in done["failed"]] == ["nope"]
    await written(infra)
    assert await secret_questions(infra) == []


async def test_a_typed_secret_is_stored_used_and_never_shown(infra, fake, tmp_path, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    fake.until["aws_lambda_function"] = {"environment"}
    await codify(infra, (await accepted(infra)).values())
    ids = [q["id"] for q in await secret_questions(infra)]
    new = {"name": "db_pass", "value": TYPED}
    for bad in (
        {"name": "Bad Name", "value": TYPED},
        {"name": "ok", "value": ""},
        {"name": "a__b", "value": TYPED},
        {"name": "ok", "value": "short"},
    ):
        refused = await call(
            infra,
            "POST",
            "/questions-many",
            {"question_ids": ids, "answer": {"choice": "secret", "new_secret": bad}},
            422,
        )
        assert TYPED not in json.dumps(refused)
    done = await call(
        infra,
        "POST",
        "/questions-many",
        {"question_ids": ids, "answer": {"choice": "secret", "new_secret": new}},
    )
    assert sorted(done["answered"]) == sorted(ids) and done["failed"] == []
    await written(infra)
    again = await call(
        infra,
        "POST",
        "/questions-many",  # the name is taken now
        {"question_ids": ids[:1], "answer": {"choice": "secret", "new_secret": new}},
        409,
    )
    answered = await call(infra, "GET", "/questions-answered")
    listed = [a["answer"]["secret_name"] for a in answered if a["kind"] == "returned_secret"]
    assert all(n and n.endswith("manual_db_pass") for n in listed), listed
    async with infra.app.state.sessionmaker() as session:
        [row] = (
            await session.scalars(select(Secret).where(Secret.variable == "manual_db_pass"))
        ).all()
        assert TYPED.encode() not in row.value  # encrypted
    everything = json.dumps([done, again, answered, infra.hub.audit, await code_of(infra)])
    assert TYPED not in everything and TYPED not in caplog.text
    assert TYPED.encode() not in stored(tmp_path)
    assert any(TYPED in v for env in fake.envs for v in env.values())  # lent to OpenTofu only


async def test_change_an_answer_writes_the_resource_again(infra, fake):  # noqa: F811
    fake.until["aws_lambda_function"] = {"environment"}
    await codify(infra, (await accepted(infra)).values())
    [first, *_] = await secret_questions(infra)
    await call(
        infra, "POST", f"/questions/{first['id']}", {"choice": "ignore", "reason": "Rotated"}
    )
    await written(infra)
    [item] = [a for a in await call(infra, "GET", "/questions-answered") if a["id"] == first["id"]]
    assert item["answer"]["choice"] == "ignore" and item["changeable"] and not item["write_again"]
    changed = await call(infra, "POST", f"/questions/{first['id']}/change", {"choice": "keep"})
    await written(infra)
    assert changed["answered"] == first["id"]
    [item] = [a for a in await call(infra, "GET", "/questions-answered") if a["id"] == first["id"]]
    assert item["answer"]["choice"] == "keep" and not item["write_again"]
    await call(infra, "POST", f"/questions/{first['id']}/change", {"choice": "nope"}, 422)
    open_ = await call(infra, "POST", f"/questions/{first['id']}", {"choice": "keep"}, 404)
    assert open_["detail"]["code"] == "not_found"


def test_a_dropped_resource_leaves_its_id_where_others_named_it():
    import json
    from types import SimpleNamespace

    import pytest
    from fastapi import HTTPException

    from omnikrux.infra.codify_routes import _drop_written

    box = SimpleNamespace(encrypt=lambda x: x, decrypt=lambda x: x)
    vpc = {"mode": "managed", "type": "aws_vpc", "name": "v"}
    state = json.dumps({"resources": [vpc | {"instances": [{"attributes": {"id": "vpc-1"}}]}]})
    code = 'resource "aws_vpc" "v" {\n}\nresource "aws_subnet" "s" {\n  vpc_id = aws_vpc.v.id\n}\n'  # fmt: skip
    env = SimpleNamespace(code={"main.tf": code}, state=state.encode())
    _drop_written(env, "aws_vpc.v", box)
    assert 'vpc_id = "vpc-1"' in env.code["main.tf"]
    used = code.replace("vpc_id = aws_vpc.v.id", "depends_on = [aws_vpc.v]")
    env = SimpleNamespace(code={"main.tf": used}, state=state.encode())
    with pytest.raises(HTTPException) as refused:
        _drop_written(env, "aws_vpc.v", box)
    assert refused.value.status_code == 409 and env.code["main.tf"] == used


def test_dropping_a_block_stops_at_its_own_brace_not_a_heredoc_one():
    from types import SimpleNamespace

    import pytest
    from fastapi import HTTPException

    from omnikrux.infra.codify_routes import _drop_written

    text = "\n".join([  # noqa: FLY002
        'resource "aws_iam_role" "r" {', "  policy = <<EOT", "{", '  "a": 1', "}", "EOT",
        '  name = "x"', "}", "", 'resource "aws_iam_role" "keep" {', '  name = "k"', "}", "",
    ])  # fmt: skip
    env = SimpleNamespace(code={"main.tf": text}, state=None)
    _drop_written(env, "aws_iam_role.r", None)
    assert env.code["main.tf"].count("resource ") == 1
    assert '"keep"' in env.code["main.tf"] and "EOT" not in env.code["main.tf"]
    with pytest.raises(HTTPException):
        _drop_written(env, "aws_iam_role.r", None)


async def typed_secret(infra) -> tuple[Secret, dict]:
    """The lambdas answered with one typed secret; that secret and the states by name."""
    states = await accepted(infra)
    await codify(infra, states.values())
    ids = [q["id"] for q in await secret_questions(infra)]
    new = {"name": "db_pass", "value": TYPED}
    body = {"question_ids": ids, "answer": {"choice": "secret", "new_secret": new}}
    await call(infra, "POST", "/questions-many", body)
    await written(infra)
    async with infra.app.state.sessionmaker() as session:
        typed = select(Secret).where(Secret.variable.endswith("manual_db_pass"))
        return (await session.scalars(typed)).one(), states


async def test_a_secret_another_environment_uses_holds_back_removal(infra, fake):  # noqa: F811
    fake.until["aws_lambda_function"] = {"environment"}
    secret, _ = await typed_secret(infra)
    async with infra.app.state.sessionmaker() as session:
        other = (await session.scalars(select(SplitState).where(
            SplitState.environment_id.is_not(None),
            SplitState.environment_id != secret.environment_id,
        ))).first()  # fmt: skip
        name = label(await session.get(Environment, other.environment_id))
        session.add(Question(id="borrowed", state_id=other.id, resource_id="r", kind="returned_secret",
                             label="password", message="", choices=[], suggested="secret", created_at=NOW,
                             answer={"choice": "secret", "secret_id": secret.id}))  # fmt: skip
        await session.commit()
    url = f"/environments/{secret.environment_id}"
    refused = await call(infra, "DELETE", url, status=409)
    assert refused["detail"] == {
        "code": "secret_used",
        "message": f"{name} uses a secret of this environment. Change their answers first.",
    }
    async with infra.app.state.sessionmaker() as session:  # its environment went: a proposal again
        await session.execute(
            update(SplitState).where(SplitState.id == other.id).values(environment_id=None)
        )
        await session.commit()
    assert (await infra.client.delete(f"/api/infra{url}")).status_code == 204
    async with (
        infra.app.state.sessionmaker() as session
    ):  # asked again, never left pointing nowhere
        assert await session.get(Question, "borrowed") is None


async def test_an_answer_whose_secret_is_gone_is_asked_again(infra, fake):  # noqa: F811
    fake.until["aws_lambda_function"] = {"environment"}
    secret, states = await typed_secret(infra)
    async with infra.app.state.sessionmaker() as session:
        await session.delete(await session.get(Secret, secret.id))
        await session.execute(  # written again, as after its environment was removed
            update(SplitMember)
            .where(SplitMember.state_id == states["payments-prod"]["id"])
            .values(status="not_yet")
        )
        await session.commit()
    run = await codify(infra, [states["payments-prod"]])
    assert "failed" not in json.dumps(run), run
    assert len(await secret_questions(infra)) == 2  # asked again, nothing raised
