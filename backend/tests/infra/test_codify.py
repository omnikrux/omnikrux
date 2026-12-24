"""Write the code end to end through the API, with OpenTofu scripted from the recording in
`tests/infra/codify/` (hashicorp/aws 6.73.0 against the fake estate): what a resource reads as is
what the provider wrote for it there; plans change nothing unless a test says so."""

import asyncio
import json
import re
import shutil
import tempfile
from pathlib import Path
from unittest import mock

import pytest
from sqlalchemy import select

from omnikrux.infra import rules
from omnikrux.infra.engine.tofu import TofuFailed
from omnikrux.infra.models import CodifyRun, Environment, SplitMember
from omnikrux.infra.providers.base import Found
from tests.infra.estate import SECRET

HERE = Path(__file__).parent / "codify"
TEXT = (HERE / "generated.tf").read_text()
RECORDED = {
    f"{tf}.{name}": body
    for tf, name, body in re.findall(r'(?ms)^resource "(\w+)" "(\w+)" \{\n(.*?)^\}\n', TEXT)
}
SCHEMA = json.loads((HERE / "schema.json").read_text())
ACCOUNT = "111122223333"
VPC = "vpc-6a8195675ea0737c2"  # the recording's default VPC, which its subnets name
PAY = {"service": "payments", "env": "prod"}


def ec2(kind: str, rid: str, tags=None, uses=()) -> Found:
    return Found(f"arn:aws:ec2:us-east-1:{ACCOUNT}:{kind}/{rid}", rid, f"ec2:{kind}", "other",
                 ACCOUNT, "us-east-1", None, tags or {}, props={"uses": list(uses)})  # fmt: skip


def estate() -> list[Found]:
    return [
        ec2("vpc", VPC),
        ec2("subnet", "subnet-0000000000000082de", uses=[VPC]),
        Found(
            f"arn:aws:rds:us-east-1:{ACCOUNT}:db:acme-orders",
            "acme-orders",
            "rds:db",
            "db",
            ACCOUNT,
            "us-east-1",
            None,
            PAY,
        ),
        Found(
            f"arn:aws:lambda:us-east-1:{ACCOUNT}:function:acme-payments-webhook",
            "acme-payments-webhook",
            "lambda:function",
            "fn",
            ACCOUNT,
            "us-east-1",
            None,
            PAY,
        ),
        ec2("key-pair", "key-0aaaaaaaaaaaaaaaa", PAY),  # no code for this type yet
    ]


CLOUD = {  # import id to what the provider reads for it
    VPC: "aws_vpc.vpc_37c2",
    "subnet-0000000000000082de": "aws_subnet.subnet_82de",
    "acme-orders": "aws_db_instance.db_acme_orders",
    "acme-payments-webhook": "aws_lambda_function.f_acme_payments_webhook",
}


class FakeTofu:
    """Stands in for `Run`. `until[tf]` are arguments a plan changes until the code holds them;
    `extra` entries join every plan; `refuse` fails the first command. `cloud`, `recorded` and
    `schema` are the provider recording it answers from."""

    def __init__(self, cloud=None, recorded=None, schema=None) -> None:
        self.cloud, self.recorded = cloud or CLOUD, recorded or RECORDED
        self.schema = schema or SCHEMA
        self.until: dict[str, set[str]] = {}
        self.extra: list[dict] = []
        self.refuse: str | None = None
        self.fail_apply: str | None = None
        self.applied: list[str] = []
        self.envs: list[dict] = []
        self.gate: asyncio.Event | None = None

    def __call__(self, **kw) -> "FakeRun":
        self.on_line = kw.get("on_line")
        return FakeRun(self, kw["files"], kw.get("lock_file"), kw.get("state"))


class FakeRun:
    def __init__(self, fake: FakeTofu, files: dict, lock_file: str | None, state) -> None:
        self.fake, self.files, self.lock_file = fake, files, lock_file or "# lock"
        self.state = state
        self.on_state = None
        self.errors: list[dict] = []

    def __enter__(self):
        self.folder = Path(tempfile.mkdtemp(prefix="omnikrux-test-"))
        self.env: dict[str, str] = {}
        for name, text in self.files.items():
            self.write(name, text.encode())
        return self

    def __exit__(self, *_exc) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)

    def write(self, name: str, data: bytes) -> None:
        (self.folder / name).write_bytes(data)

    def read(self, name: str) -> bytes | None:
        path = self.folder / name
        return path.read_bytes() if path.exists() else None

    async def init(self) -> None:
        if self.fake.refuse:
            raise TofuFailed(self.fake.refuse)
        if self.fake.gate is not None:
            await self.fake.gate.wait()

    async def schema(self) -> dict:
        return self.fake.schema

    async def fmt(self) -> None:
        pass

    def _text(self) -> str:
        return "\n".join(p.read_text() for p in sorted(self.folder.glob("*.tf")))

    async def plan(self, *more: str) -> tuple[dict, bytes]:
        self.errors = []
        self.fake.envs.append(dict(self.env))
        imports = dict(re.findall(r'to = (\S+)\n  id = "([^"]+)"', self._text()))
        if more:  # -generate-config-out: what the provider read, under the names asked for
            out = []
            for address, wanted in imports.items():
                recorded = self.fake.cloud.get(wanted)
                if recorded is None:
                    self.errors.append({"message": "Cannot import non-existent remote object",
                                        "address": address, "file": None, "line": None})  # fmt: skip
                    continue
                out.append(f'resource "{address.replace(".", chr(34) + " " + chr(34))}" {{\n'
                           f"{self.fake.recorded[recorded]}}}\n")  # fmt: skip
            self.write("generated.tf", "\n".join(out).encode())
            raise TofuFailed("Conflicting configuration arguments")
        changes = []
        for tf, name, body in re.findall(
            r'(?ms)^resource "(\w+)" "(\w+)" \{\n(.*?)^\}', self._text()
        ):
            names = {n for n in self.fake.until.get(tf, ()) if not re.search(rf"(?m)^  {n} ", body)}
            change = {"actions": ["update"] if names else ["no-op"],
                      "before": dict.fromkeys(names, "a"), "after": dict.fromkeys(names, "b")}  # fmt: skip
            if f"{tf}.{name}" in imports:
                change["importing"] = {"id": imports[f"{tf}.{name}"]}
            changes.append({"address": f"{tf}.{name}", "type": tf, "mode": "managed",
                            "change": change})  # fmt: skip
        return {"resource_changes": changes + self.fake.extra}, b"planfile"

    async def apply(self, planfile: bytes) -> None:
        self.fake.applied.append(self._text())
        self.state = b'{"version": 4}'  # what OpenTofu imported, even when it then fails
        if self.fake.fail_apply:  # quoting the values it was given, as provider errors can
            given = [v for k, v in self.env.items() if k.startswith("TF_VAR_")]
            raise TofuFailed(" ".join([self.fake.fail_apply, *given]))


@pytest.fixture
def fake(infra) -> FakeTofu:
    tofu = FakeTofu()
    infra.app.state.codify.make_run = tofu
    infra.hub.accounts = [{"id": "aws1", "provider": "aws", "name": "Acme", "scope": "1"}]
    infra.hub.lend["aws1"] = {"access_key_id": "AK", "secret_access_key": "SK"}
    return tofu


async def call(infra, method, path, body=None, status=200):
    answer = await infra.client.request(method, f"/api/infra{path}", json=body)
    assert answer.status_code == status, answer.text
    return answer.json()


async def accepted(infra) -> dict[str, dict]:
    infra.readers["aws"].resources = estate()
    await infra.synced()
    await call(infra, "POST", "/split", status=202)
    await asyncio.wait_for(infra.app.state.splitter.task, 20)
    split = await call(infra, "POST", "/split/accept", {"all": True})
    return {s["name"]: s for s in split["states"]}


async def written(infra) -> None:
    """Until no run is going, the ones answers start included."""
    for _ in range(2000):
        if not infra.app.state.codify.tasks:
            await asyncio.sleep(0.02)
            if not infra.app.state.codify.tasks:
                return
        await asyncio.sleep(0.01)
    raise AssertionError("the run never ended")


async def codify(infra, states) -> dict:
    run = await call(infra, "POST", "/codify", {"state_ids": [s["id"] for s in states]}, 202)
    await written(infra)
    return await call(infra, "GET", f"/codify/{run['id']}")


async def status(infra) -> dict[str, dict]:
    """Each resource's answer, by its name."""
    out = {}
    for found in estate():
        rid = rules.resource_id("aws1", found.native_id)
        out[found.name] = (await call(infra, "GET", f"/resources/{rid}"))["resource"]
    return out


async def code_of(infra) -> str:
    async with infra.app.state.sessionmaker() as session:
        rows = await session.scalars(select(Environment))
        return "\n".join(t for e in rows for t in (e.code or {}).values())


async def files_of(infra) -> set[str]:
    async with infra.app.state.sessionmaker() as session:
        return {n for e in await session.scalars(select(Environment)) for n in e.code or {}}


def stored(tmp_path) -> bytes:
    return b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())


async def test_write_the_code_imports_and_asks_about_secrets(infra, fake, tmp_path):
    fake.until["aws_vpc"] = {"instance_tenancy"}  # least code leaves it out: put back
    fake.until["aws_lambda_function"] = {"environment"}  # without it the plan drops them
    states = await accepted(infra)
    run = await codify(infra, states.values())
    assert run["status"] == "done", run
    steps = {s["name"]: s for s in run["states"]}
    assert steps["foundation-network"]["step"] == "done", steps
    assert steps["payments-prod"]["step"] == "needs_you", steps

    code = await code_of(infra)
    assert re.search(r'resource "aws_subnet" "\w+" \{[^}]*vpc_id\s*=\s*aws_vpc\.\w+\.id', code)
    assert "instance_tenancy" in code  # put back after the first plan changed it
    assert {"main.tf", "networking.tf"} <= await files_of(infra)
    assert fake.applied and all("import {" in text for text in fake.applied)
    assert fake.envs[0]["AWS_ACCESS_KEY_ID"] == "AK"  # the read login lent by the hub
    applies = [r for r in infra.hub.audit if r["action"] == "infra_import"]
    assert applies and all(r["outcome"] == "succeeded" for r in applies)

    questions = await call(infra, "GET", "/questions")
    kinds = sorted((q["kind"], q["label"]) for q in questions)
    assert ("never_returned", "password") in kinds
    assert [k for k, _ in kinds].count("returned_secret") == 2
    assert ("failed", "Type") in kinds
    secret = next(q for q in questions if q["kind"] == "returned_secret")
    keep, use = secret["choices"][:2]
    assert keep == {"id": "keep", "label": "Keep the cloud's value as an OmniKrux secret",
                    "needs": None}  # fmt: skip
    assert use["needs"] == "secret" and secret["secrets"] == []  # none made yet

    # the seeded secret is nowhere: not in the code, the database or any answer
    overview = await call(infra, "GET", "/overview")
    members = await call(infra, "GET", f"/split/states/{states['payments-prod']['id']}/members")
    answers = json.dumps([run, questions, overview, members, await status(infra)])
    assert SECRET not in code and SECRET not in answers
    assert SECRET.encode() not in stored(tmp_path)
    assert overview["code"]["needs_you"] == 3 and overview["code"]["in_code"] == 2


async def test_answers_write_the_state_again(infra, fake, tmp_path):
    fake.until["aws_lambda_function"] = {"environment"}
    states = await accepted(infra)
    await codify(infra, states.values())
    questions = {(q["kind"], q["label"]): q for q in await call(infra, "GET", "/questions")}
    by_label = {label: q for (kind, label), q in questions.items() if kind == "returned_secret"}
    password = by_label[next(lb for lb in by_label if "db_password" in lb.lower())]
    url = by_label[next(lb for lb in by_label if "db_url" in lb.lower())]

    refused = await call(infra, "POST", f"/questions/{url['id']}", {"choice": "ignore"}, 422)
    assert refused["detail"]["code"] == "invalid"
    await call(infra, "POST", f"/questions/{url['id']}",
               {"choice": "ignore", "reason": "Rotated by the app team"})  # fmt: skip
    await call(infra, "POST", f"/questions/{password['id']}", {"choice": "keep"})
    never = questions[("never_returned", "password")]
    await call(infra, "POST", f"/questions/{never['id']}", {"choice": "generate"})
    key = questions[("failed", "Type")]
    await call(infra, "POST", f"/questions/{key['id']}", {"choice": "leave_out"})
    await written(infra)

    assert await call(infra, "GET", "/questions") == []
    code = await code_of(infra)
    assert SECRET not in code and SECRET.encode() not in stored(tmp_path)
    assert re.search(r"DB_PASSWORD\s*=\s*var\.\w+", code)
    assert not re.search(r"DB_URL\s*=", code) and 'environment[0].variables["DB_URL"]' in code
    assert re.search(r"password\s*=\s*var\.\w+", code)
    looked = await status(infra)
    assert looked["acme-payments-webhook"]["status"] == "exceptions"
    assert "Rotated by the app team" in looked["acme-payments-webhook"]["exception_reason"]
    assert looked["acme-orders"]["status"] == "exceptions"
    # the kept value went in as a TF_VAR, never into a file
    assert any(SECRET in v for env in fake.envs for v in env.values())
    overview = await call(infra, "GET", "/overview")
    assert overview["code"]["needs_you"] == 0 and overview["code"]["planned_at"]


async def test_a_change_that_stays_is_needs_you_and_a_real_change_refuses(infra, fake):
    fake.until["aws_subnet"] = {"not_an_argument"}  # put back can't settle it
    states = await accepted(infra)
    network = states["foundation-network"]
    run = await codify(infra, [network])
    assert run["states"][0]["step"] == "needs_you"
    [question] = await call(infra, "GET", f"/questions?state_id={network['id']}")
    assert question["kind"] == "failed" and "not_an_argument" in question["message"]
    assert "aws_subnet" not in fake.applied[-1] and "aws_vpc" in fake.applied[-1]

    fake.until.clear()
    fake.extra = [{"address": "aws_vpc.old", "type": "aws_vpc", "mode": "managed",
                   "change": {"actions": ["delete"], "before": {}, "after": None}}]  # fmt: skip
    applied = len(fake.applied)
    answered = await call(infra, "POST", f"/questions/{question['id']}", {"choice": "retry"})
    await written(infra)
    [again] = (await call(infra, "GET", f"/codify/{answered['run']['id']}"))["states"]
    assert again["step"] == "failed"
    assert again["message"] == "The plan would delete aws_vpc.old, so nothing was imported."
    assert len(fake.applied) == applied


async def test_refused_read_cancel_busy_and_resume(infra, fake):
    states = await accepted(infra)
    fake.refuse = "AccessDenied: not authorized to perform ec2:DescribeVpcs"
    run = await codify(infra, [states["foundation-network"]])
    assert run["states"][0]["step"] == "needs_you" and "DescribeVpcs" in run["states"][0]["message"]

    fake.refuse, fake.gate = None, asyncio.Event()
    started = await call(
        infra, "POST", "/codify", {"state_ids": [states["payments-prod"]["id"]]}, 202
    )
    busy = await call(infra, "POST", "/codify", {"state_ids": [states["payments-prod"]["id"]]}, 409)
    assert busy["detail"]["code"] == "run_going"
    await call(infra, "POST", f"/codify/{started['id']}/cancel")
    fake.gate.set()
    await written(infra)
    done = await call(infra, "GET", f"/codify/{started['id']}")
    assert done["status"] == "cancelled" and done["states"][0]["step"] == "cancelled"

    # a restart starts the states a run left unfinished
    async with infra.app.state.sessionmaker() as session:
        row = await session.get(CodifyRun, run["id"])
        row.status = "running"
        row.states = [row.states[0] | {"step": "planning"}]
        await session.commit()
    await infra.app.state.codify.recover()
    await written(infra)
    assert (await call(infra, "GET", f"/codify/{run['id']}"))["states"][0]["step"] == "done"


async def test_codify_refuses_states_not_accepted_and_build_stops_offering_them(infra, fake):
    infra.readers["aws"].resources = estate()
    await infra.synced()
    await call(infra, "POST", "/split", status=202)
    await asyncio.wait_for(infra.app.state.splitter.task, 20)
    split = await call(infra, "GET", "/split")
    refused = await call(infra, "POST", "/codify", {"state_ids": [split["states"][0]["id"]]}, 409)
    assert refused["detail"]["code"] == "not_accepted"

    suggested = (await call(infra, "GET", "/environments"))["suggested"]
    assert {"payments", "prod"} <= {v for g in suggested for v in (g["service"], g["environment"])}
    pay = next(s for s in split["states"] if s["name"] == "payments-prod")
    network = next(s for s in split["states"] if s["name"] == "foundation-network")
    # merged into the network state, the group keeps no state of its own and stays suggested
    await call(infra, "POST", "/split/merge", {"state_ids": [network["id"], pay["id"]],
                                               "name": "everything"})  # fmt: skip
    await call(infra, "POST", "/split/accept", {"all": True})
    assert (await call(infra, "GET", "/environments"))["suggested"] == []
    adopt = {"service": "payments", "environment": "prod"}
    refused = await call(infra, "POST", "/environments/adopt", adopt, 409)
    assert refused["detail"]["code"] == "in_state"


async def test_a_failed_import_saves_no_state_and_no_secret(infra, fake):
    fake.until["aws_lambda_function"] = {"environment"}
    fake.fail_apply = "importing: connection reset"
    states = await accepted(infra)
    network = states["foundation-network"]
    run = await codify(infra, [network])
    assert run["states"][0]["step"] == "failed"
    async with infra.app.state.sessionmaker() as session:
        environment = await session.get(Environment, network["environment_id"])
        assert environment.state is None and environment.code is None  # Build deletes nothing

    fake.fail_apply = "importing: unexpected value"
    await codify(infra, [states["payments-prod"]])
    for q in await call(infra, "GET", "/questions"):  # answered so the import runs and fails
        ids = [c["id"] for c in q["choices"]]
        choice = next(c for c in ("keep", "generate", "leave_out") if c in ids)
        await call(infra, "POST", f"/questions/{q['id']}", {"choice": choice})
    await written(infra)
    async with infra.app.state.sessionmaker() as session:
        runs = [r.states for r in await session.scalars(select(CodifyRun))]
    messages = [one["message"] or "" for states_ in runs for one in states_]
    assert any("(secret)" in m for m in messages), messages
    assert SECRET not in json.dumps(messages) and SECRET not in json.dumps(infra.hub.audit)


async def homeless(infra, whys: dict[int, str]) -> list[str]:
    """Puts estate resources (by index) in No clear home with these reasons."""
    keys = [rules.resource_id("aws1", estate()[i].native_id) for i in whys]
    async with infra.app.state.sessionmaker() as session:
        for key, why in zip(keys, whys.values(), strict=True):
            member = await session.get(SplitMember, key)
            member.state_id, member.why = "no_clear_home", why
        await session.commit()
    return keys


async def test_only_a_resource_the_split_found_two_states_for_asks_which(infra, fake):
    states = await accepted(infra)
    pay, network = states["payments-prod"], states["foundation-network"]
    likely = "Fits payments-prod and foundation-network; most links go to payments-prod"
    two, alone, linked, unknown, unwritable = await homeless(infra, {
        3: likely,
        1: "No tag, and nothing links it to a service",
        2: "Linked to payments-prod, which is already an environment",
        0: "Fits shop-prod and shop-dev",  # neither is accepted
        -1: likely,  # OmniKrux can't write this type: its home doesn't matter
    })  # fmt: skip
    await codify(infra, [network])
    [question] = await call(infra, "GET", "/questions?state_id=no_clear_home")
    assert question["resource_id"] == two and question["kind"] == "two_states"
    assert (
        question["suggested"] == pay["id"]
        and "links to payments-prod and foundation-network." in question["message"]
    )
    assert [(c["id"], c["label"]) for c in question["choices"]] == [
        (pay["id"], "payments-prod"), (network["id"], "foundation-network"),
        ("leave_out", "Leave this resource out of the code"),
    ]  # fmt: skip
    await codify(infra, [network])  # asked once, not again on the next run
    assert len(await call(infra, "GET", "/questions?state_id=no_clear_home")) == 1
    answered = await call(infra, "POST", f"/questions/{question['id']}", {"choice": pay["id"]})
    assert answered["run"]["states"][0]["state_id"] == pay["id"]
    await written(infra)
    async with infra.app.state.sessionmaker() as session:
        assert (await session.get(SplitMember, two)).state_id == pay["id"]
        for key in (alone, linked, unknown, unwritable):  # resolved or left out in Split review
            assert (await session.get(SplitMember, key)).state_id == "no_clear_home"


async def test_needs_you_counts_the_resources_open_questions_hold_back(infra, fake):
    states = await accepted(infra)
    network = states["foundation-network"]
    [two] = await homeless(infra, {3: "Fits payments-prod and foundation-network"})
    await codify(infra, [network])

    async def agree() -> int:
        held = {q["resource_id"] for q in await call(infra, "GET", "/questions")}
        overview = await call(infra, "GET", "/overview")
        assert overview["code"]["needs_you"] == len(held), (overview["code"], held)
        return len(held)

    assert await agree() >= 1
    # moving it in Split review picks its home, so its question goes
    split = await call(infra, "POST", "/split/move", {"resource_ids": [two], "to": "left_out"})
    assert split
    assert two not in {q["resource_id"] for q in await call(infra, "GET", "/questions")}
    await agree()


async def test_a_run_holds_the_answers_given_while_it_goes(infra, fake):
    states = await accepted(infra)
    await codify(infra, states.values())
    asked = await call(infra, "GET", "/questions")
    never = next(q for q in asked if q["kind"] == "never_returned")
    async with infra.app.state.sessionmaker() as session:
        for member in await session.scalars(select(SplitMember)):
            if member.state_id == states["foundation-network"]["id"]:
                member.status = "not_yet"  # so the network has something to write
        await session.commit()
        before = len((await session.scalars(select(CodifyRun))).all())

    fake.gate = asyncio.Event()
    network = {"state_ids": [states["foundation-network"]["id"]]}
    going = await call(infra, "POST", "/codify", network, 202)
    payments = {"state_ids": [states["payments-prod"]["id"]]}
    await call(infra, "POST", "/codify", payments, 409)  # never a second run
    answered = await call(infra, "POST", f"/questions/{never['id']}", {"choice": "generate"})
    assert answered["run"] is None
    shown = (await call(infra, "GET", "/codify"))["run"]
    assert shown["id"] == going["id"] and len(shown["states"]) == 2  # the whole picture
    queued = next(s for s in shown["states"] if s["name"] == "payments-prod")
    assert queued["step"] == "waiting"  # not "needs you" until the queue reaches it
    fake.gate.set()
    await written(infra)
    done = await call(infra, "GET", f"/codify/{going['id']}")
    assert [s["name"] for s in done["states"]] == ["foundation-network", "payments-prod"]
    async with infra.app.state.sessionmaker() as session:
        assert len((await session.scalars(select(CodifyRun))).all()) == before + 1

    shown = (await call(infra, "GET", "/codify"))["run"]
    pay = next(s for s in shown["states"] if s["name"] == "payments-prod")
    assert pay["exceptions"] == 2 and pay["gone"] == 0 and pay["needs_you"] >= 1
    actions = {r["action"] for r in infra.hub.audit}
    assert {"infra_codify", "infra_codify_answer", "infra_import"} <= actions


async def test_cancel_drops_the_queue_and_says_what_never_started(infra, fake):
    states = await accepted(infra)
    await codify(infra, states.values())
    never = next(q for q in await call(infra, "GET", "/questions") if q["kind"] == "never_returned")
    async with infra.app.state.sessionmaker() as session:
        for member in await session.scalars(select(SplitMember)):
            if member.state_id == states["foundation-network"]["id"]:
                member.status = "not_yet"
        await session.commit()
    fake.gate = asyncio.Event()
    applied = len(fake.applied)
    both = [states["foundation-network"]["id"], states["payments-prod"]["id"]]
    going = await call(infra, "POST", "/codify", {"state_ids": both}, 202)
    await asyncio.sleep(0.05)
    await call(infra, "POST", f"/codify/{going['id']}/cancel")
    fake.gate.set()
    await written(infra)
    done = await call(infra, "GET", f"/codify/{going['id']}")
    steps = {s["name"]: (s["step"], s["message"]) for s in done["states"]}
    assert steps["payments-prod"] == ("cancelled", "Not started.")
    assert steps["foundation-network"][0] == "cancelled" and len(fake.applied) == applied

    fake.gate = asyncio.Event()
    going = await call(infra, "POST", "/codify", {"state_ids": both[:1]}, 202)
    await call(infra, "POST", f"/questions/{never['id']}", {"choice": "generate"})
    assert infra.app.state.codify.again
    await call(infra, "POST", f"/codify/{going['id']}/cancel")
    assert not infra.app.state.codify.again
    fake.gate.set()
    await written(infra)
    steps = {s["name"]: (s["step"], s["message"])
             for s in (await call(infra, "GET", f"/codify/{going['id']}"))["states"]}  # fmt: skip
    assert steps["payments-prod"] == ("cancelled", "Not started.")


async def test_writing_again_plans_nothing_and_says_so_also_when_resources_are_gone(infra, fake):
    states = await accepted(infra)
    network = states["foundation-network"]
    await codify(infra, [network])
    [again] = (await codify(infra, [network]))["states"]
    assert again["changes_left"] is None and again["message"].startswith("Already written")

    infra.readers["aws"].resources = estate()[2:]  # the VPC and its subnet are deleted
    await infra.synced()
    [gone] = (await codify(infra, [network]))["states"]
    assert gone["changes_left"] is None
    assert gone["message"] == "Out of date: 2 resources no longer exist."
    [shown] = (await call(infra, "GET", "/codify"))["run"]["states"]
    assert shown["gone"] == 2


async def test_a_later_failure_never_logs_the_cloud_login(infra, fake):
    infra.hub.lend["aws1"] = {"access_key_id": "AK", "secret_access_key": "long-fake-secret"}
    states = await accepted(infra)

    async def plan(run, *_more):
        fake.on_line(f"refused {run.env['AWS_SECRET_ACCESS_KEY']}")
        raise TofuFailed(f"Refused {run.env['AWS_SECRET_ACCESS_KEY']}")

    with mock.patch.object(FakeRun, "plan", plan):
        got = await codify(infra, [states["foundation-network"]])
    state = got["states"][0]
    assert "long-fake-secret" not in json.dumps(state)
    assert "(secret)" in state["log"]


async def test_a_failure_without_a_reason_keeps_opentofus_last_lines(infra, fake):
    infra.hub.lend["aws1"] = {"access_key_id": "AK", "secret_access_key": "long-fake-secret"}
    states = await accepted(infra)

    async def init(run):
        for number in range(20):
            fake.on_line(f"line {number}")
        fake.on_line(f"refused {run.env['AWS_SECRET_ACCESS_KEY']}")
        raise TofuFailed("OpenTofu stopped with an error. The output says why.")

    with mock.patch.object(FakeRun, "init", init):
        got = await codify(infra, [states["foundation-network"]])
    state = got["states"][0]
    assert state["message"] == "OpenTofu stopped with an error. The log says why."
    assert state["started_at"]
    assert state["log"].splitlines()[-8:] == [f"line {number}" for number in range(13, 20)] + [
        "refused (secret)"
    ]
