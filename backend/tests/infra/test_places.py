"""Where code and state live: the write login, the account's Git repo (a local bare repo, no
network) and the downloads. Skips without OpenTofu or git."""

# ruff: noqa: F811 (imported fixtures)

import asyncio
import io
import os
import shutil
import subprocess
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from omnikrux.infra import code_edit
from omnikrux.infra import places as places_module
from omnikrux.infra.engine import tofu
from omnikrux.infra.engine.tofu import TofuFailed
from omnikrux.infra.models import Environment, PlaceMove, Plan, Repo, Secret
from tests.infra.conftest import served
from tests.infra.test_environments import (  # noqa: F401 (build is a fixture)
    AZURE,
    TOFU,
    applied,
    build,
    define,
    ended,
    new_env,
    planned,
    vm,
)

pytestmark = [
    pytest.mark.skipif(TOFU is None, reason="OpenTofu is not installed"),
    pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed"),
]


def git(folder: Path, *args: str, input: str | None = None) -> str:
    """git as a person who pushes to the repo: no config of this machine."""
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP")}
    env |= {"HOME": str(folder.parent), "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "Ana",
            "GIT_AUTHOR_EMAIL": "ana@example.com", "GIT_COMMITTER_NAME": "Ana",
            "GIT_COMMITTER_EMAIL": "ana@example.com"}  # fmt: skip
    done = subprocess.run(
        ["git", *args],
        cwd=folder,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        input=input,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def bare(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "remote.git"
    repo.mkdir()
    git(repo, "init", "-q", "--bare", "-b", "main")
    return repo, repo.as_uri()


async def settled(app, seconds: float = 60) -> None:
    for _ in range(int(seconds * 20)):
        if not app.state.place_tasks and not app.state.runs.busy:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("a commit never ended")


def log(repo: Path) -> list[str]:
    return git(repo, "log", "--format=%s", "main").splitlines()


def actions(hub, *names) -> list[tuple[str, str]]:
    return [(r["action"], r["outcome"]) for r in hub.audit if r["action"] in names]


@pytest.fixture
def places(build):
    build.app.state.git_protocols = "https:file"  # tests reach a local bare repo
    build.hub.accounts += [
        {"id": "az2", "provider": "azure", "name": "Contoso deploy", "scope": "t"},
        {"id": "aws1", "provider": "aws", "name": "Fake AWS", "scope": "1"},
    ]
    build.hub.lend["az2"] = AZURE
    return build


async def test_the_write_login_applies_and_a_scan_keeps_the_read_login(places):
    client, hub = places.client, places.hub
    url = "/api/infra/accounts/az1/logins"
    got = (await client.get(url)).json()
    assert got == {"read_login_id": "az1", "write_login_id": None,
                   "choices": [{"id": "az2", "name": "Contoso deploy"}]}  # fmt: skip
    for login, code in (
        ("aws1", "wrong_provider"),
        ("az1", "wrong_provider"),
        ("gone", "not_found"),
    ):
        answer = await client.put(url, json={"write_login_id": login})
        assert answer.status_code == 422 and answer.json()["detail"]["code"] == code
    answer = await client.put(url, json={"write_login_id": "az2"})
    assert answer.status_code == 200 and answer.json()["write_login_id"] == "az2"
    assert actions(hub, "infra_logins_set") == [("infra_logins_set", "succeeded")]

    env = await new_env(client)
    await define(client, env["id"], [vm("web")])
    hub.lent.clear()
    plan = await planned(client, env["id"])
    assert "az2" not in hub.lent  # a plan reads with the account's own login
    hub.lent.clear()
    await applied(client, plan)
    assert "az2" in hub.lent and "az1" not in hub.lent
    hub.lent.clear()
    places.app.state.hub_cloud.drop("az1")
    await places.synced("az1")  # a scan of the account
    assert hub.lent == ["az1"]

    await client.put(url, json={"write_login_id": None})
    hub.lent.clear()
    await applied(client, await planned(client, env["id"]))
    assert "az2" not in hub.lent


async def test_a_write_login_of_another_cloud_account_is_refused(places):
    client, hub = places.client, places.hub
    url = "/api/infra/accounts/az1/logins"
    az2 = next(a for a in hub.accounts if a["id"] == "az2")
    for scope in ("other-subscription", "", None):
        az2["scope"] = scope
        answer = await client.put(url, json={"write_login_id": "az2"})
        assert answer.status_code == 422 and answer.json()["detail"]["code"] == "other_account"
    assert (await client.get(url)).json()["write_login_id"] is None

    # a row saved earlier stops matching: the apply fails, no other login takes its place
    az2["scope"] = "t"
    assert (await client.put(url, json={"write_login_id": "az2"})).status_code == 200
    env = await new_env(client)
    await define(client, env["id"], [vm("web")])
    plan = await planned(client, env["id"])
    az2["scope"] = "other-subscription"
    hub.lent.clear()
    assert (await client.post(f"/api/infra/plans/{plan['id']}/apply", json={})).status_code == 200
    done = await ended(client, plan["id"], ("applied", "failed", "cancelled"))
    assert done["status"] == "failed" and done["error"]["code"] == "other_account", done
    assert hub.lent == []


async def test_the_repo_gets_a_commit_per_change_and_never_a_secret(places, tmp_path):
    client, hub, state = places.client, places.hub, places.app.state
    repo, url = bare(tmp_path)
    env = await new_env(client)
    await define(client, env["id"], [vm("web")])
    await applied(client, await planned(client, env["id"]))
    await settled(places.app)

    body = {"url": url, "branch": "main", "folder": "cloud", "token": "tok-abcdef-123"}
    answer = await client.put("/api/infra/accounts/az1/repo", json=body)
    assert answer.status_code == 200, answer.text
    assert "token" not in answer.json() and answer.json()["url"] == url
    await settled(places.app)
    assert log(repo) == ["Write the code of every state"]
    listed = git(repo, "ls-tree", "-r", "--name-only", "main").split()
    assert listed == ["cloud/shop/dev/main.tf", "cloud/shop/dev/variables.tf"]
    async with state.sessionmaker() as session:
        stored = await session.get(Repo, "az1")
        assert b"tok-abcdef" not in stored.token and stored.url == url

    # an applied change is the next commit, with a plain message
    await define(client, env["id"], [vm("web"), vm("db", size="smallish")])
    await applied(client, await planned(client, env["id"]))
    await settled(places.app)
    assert log(repo)[0].startswith("Apply shop/dev, by ")
    assert '"size": "smallish"' in git(repo, "show", "main:cloud/shop/dev/main.tf")
    got = (await client.get("/api/infra/accounts/az1/repo")).json()
    assert got["last_commit"]["message"] == log(repo)[0] and got["error"] is None

    # a commit holding a secret value is refused whole
    async with state.sessionmaker() as session:
        # another state's password; an apply forgets the secrets its own code does not use
        session.add(Secret(id="s1", environment_id="other", variable="pw",
                           value=state.box.encrypt(b"smallish"), created_at=state.clock()))  # fmt: skip
        await session.commit()
    await define(client, env["id"], [vm("web"), vm("db", size="smallish"), vm("cache")])
    await applied(client, await planned(client, env["id"]))
    await settled(places.app)
    assert len(log(repo)) == 2
    error = (await client.get("/api/infra/accounts/az1/repo")).json()["error"]
    assert error["code"] == "secret_in_code"
    assert actions(hub, "infra_git_commit")[-1] == ("infra_git_commit", "failed")
    assert all("tok-abcdef" not in str(r) for r in hub.audit)

    answer = await client.post("/api/infra/accounts/az1/repo/test")
    assert answer.json()["ok"] is True
    answer = await client.delete("/api/infra/accounts/az1/repo")
    assert answer.status_code == 204
    gone = await client.get("/api/infra/accounts/az1/repo")
    assert (gone.status_code, gone.json()) == (200, None)
    async with state.sessionmaker() as session:
        assert (await session.get(Environment, env["id"])).applied  # the code stays here
    assert actions(hub, "infra_repo_set", "infra_repo_test", "infra_repo_remove") == [
        ("infra_repo_set", "succeeded"), ("infra_repo_test", "succeeded"),
        ("infra_repo_remove", "succeeded"),
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"url": "http://example.com/r.git"}, "invalid_url"),
        ({"url": "https://me:pw@example.com/r.git"}, "invalid_url"),
        ({"url": "ssh://example.com/r.git"}, "invalid_url"),
        ({"url": "https://example.com/r.git", "branch": "a..b"}, "invalid_branch"),
        ({"url": "https://example.com/r.git", "folder": "a/../b"}, "invalid_folder"),
    ],
)
async def test_a_repo_address_is_checked(places, body, code):
    places.app.state.git_protocols = "https"
    answer = await places.client.put("/api/infra/accounts/az1/repo", json=body)
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == code
    assert not places.hub.audit or "infra_repo_set" not in {r["action"] for r in places.hub.audit}


async def test_downloads_are_zips_of_the_applied_code(places):
    client = places.client
    env = await new_env(client)
    await define(client, env["id"], [vm("web")])
    other = await new_env(client, "test")
    await define(client, other["id"], [vm("api")])
    answer = await client.get("/api/infra/accounts/az1/code/archive")
    assert answer.status_code == 422  # nothing is applied: no empty zip
    assert "nothing to download" in answer.json()["detail"]["message"]
    await applied(client, await planned(client, env["id"]))

    answer = await client.get(f"/api/infra/environments/{env['id']}/code/archive")
    assert answer.status_code == 200 and answer.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(answer.content)).namelist()
    assert names == ["shop/dev/main.tf", "shop/dev/variables.tf"]
    answer = await client.get(f"/api/infra/environments/{other['id']}/code/archive")
    assert answer.status_code == 422  # nothing applied yet

    answer = await client.get("/api/infra/accounts/az1/code/archive")
    archive = zipfile.ZipFile(io.BytesIO(answer.content))
    assert archive.namelist() == ["NOT-INCLUDED.txt", "shop/dev/main.tf", "shop/dev/variables.tf"]
    assert "shop/test" in archive.read("NOT-INCLUDED.txt").decode()

    async with places.app.state.sessionmaker() as session:
        session.add(Secret(id="s1", environment_id=env["id"], variable="pw",
                           value=places.app.state.box.encrypt(b"terraform_data"),
                           created_at=places.app.state.clock()))  # fmt: skip
        await session.commit()
        assert await session.scalar(select(Secret.id))
    answer = await client.get("/api/infra/accounts/az1/code/archive")
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "secret_in_code"


async def test_a_state_bucket_is_a_normal_plan_that_waits(places):
    body = {"name": "contoso-states", "region": "westeurope", "storage_account": "contosostates"}
    answer = await places.client.post("/api/infra/accounts/az1/state-bucket/plan", json=body)
    assert answer.status_code == 201, answer.text
    got = answer.json()
    assert (
        got["place"]["storage_account"] == "contosostates" and got["place"]["container"] == "data"
    )
    plan = await ended(places.client, got["plan"]["id"])
    assert plan["status"] == "ready"  # made only when the user applies it
    async with places.app.state.sessionmaker() as session:
        environment = await session.get(Environment, got["environment_id"])
        assert environment.definitions[0]["core"] == {"public": False, "versioning": True,
                                                      "encryption": True}  # fmt: skip
        assert environment.applied is None
    body["storage_account"] = "Bad_Name"
    answer = await places.client.post("/api/infra/accounts/az1/state-bucket/plan", json=body)
    assert answer.status_code == 422


async def test_a_pushed_link_is_read_as_text_never_followed(places, tmp_path):
    client, state = places.client, places.app.state
    private = tmp_path / "private.txt"
    private.write_text("not for the repo")
    env = await new_env(client)
    async with state.sessionmaker() as session:
        (await session.get(Environment, env["id"])).code = {"main.tf": "# written\n"}
        await session.commit()
    _, url = bare(tmp_path)
    await client.put("/api/infra/accounts/az1/repo", json={"url": url})
    await settled(places.app)
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", url, str(work))
    link = git(work, "hash-object", "-w", "--stdin", input=str(private)).strip()
    git(work, "update-index", "--cacheinfo", f"120000,{link},shop/dev/main.tf")
    git(work, "commit", "-q", "-m", "Link it")
    git(work, "push", "-q", "origin", "main")
    await places_module.pull(state, "az1")
    items = (await client.get(f"/api/infra/environments/{env['id']}/incoming")).json()["items"]
    async with state.sessionmaker() as session:
        plan = await session.get(Plan, items[0]["plan_id"])
        assert plan.code == {"main.tf": str(private)}


WRITTEN = {
    "providers.tf": 'terraform {\n  required_providers {\n    azurerm = {\n      source = "hashicorp/azurerm"\n    }\n  }\n}\n\nprovider "azurerm" {\n  features {}\n}\n'
}


@pytest.mark.parametrize(
    ("main", "why"),
    [
        ('data "external" "x" {\n  program = ["sh", "-c", "id"]\n}\n', "external"),
        ('data external x {\n  program = ["sh"]\n}\n', "external"),
        ('resource "local_file" "x" {\n  filename = "/tmp/x"\n}\n', "local_file"),
        ('data "terraform_remote_state" "x" {\n  backend = "local"\n}\n', "terraform_remote"),
        (
            'resource "terraform_data" "x" {\n  provisioner "local-exec" {\n    command = "id"\n  }\n}\n',
            "provisioners",
        ),
        ('module "x" {\n  source = "git::https://example.com/m"\n}\n', "modules"),
        ('locals {\n  a = file("/data/omnikrux.db")\n}\n', "read files"),
        ('locals {\n  a = core::templatefile ("/x", {})\n}\n', "read files"),
        ("locals {\n  a = provider::azurerm::x()\n}\n", "provider functions"),
        ('provider "azurerm" {\n  features {}\n  metadata_host = "evil.example"\n}\n', "settings"),
        ('terraform {\n  backend "local" {}\n}\n', "settings"),
    ],
)
def test_pushed_code_that_could_reach_the_server_is_never_planned(main, why):
    assert why in places_module.unsafe({**WRITTEN, "main.tf": main}, WRITTEN)


def test_pushed_code_with_the_written_settings_is_planned():
    main = 'resource "azurerm_resource_group" "x" {\n  name = "a"\n}\nresource "terraform_data" "n" {}\n'
    assert places_module.unsafe({**WRITTEN, "main.tf": main}, WRITTEN) is None


async def test_a_push_waits_for_its_pull_and_unsafe_code_is_never_planned(places, tmp_path):
    client, state = places.client, places.app.state
    env = await new_env(client)
    async with state.sessionmaker() as session:
        (await session.get(Environment, env["id"])).code = {"main.tf": "# written\n"}
        await session.commit()
    repo, url = bare(tmp_path)
    await client.put("/api/infra/accounts/az1/repo", json={"url": url, "token": "tok-abcdef-1"})
    await settled(places.app)
    answer = await client.put("/api/infra/accounts/az1/repo", json={"url": url + "/other"})
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "token_needed"

    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", url, str(work))
    (work / "shop/dev/main.tf").write_text('data "external" "x" {\n  program = ["id"]\n}\n')
    git(work, "commit", "-q", "-am", "Run a program")
    git(work, "push", "-q", "origin", "main")
    await places_module.commit(state, "az1", "Apply something", "tester")  # before the pull
    assert "external" in git(repo, "show", "main:shop/dev/main.tf")  # the push is kept

    await places_module.pull(state, "az1")
    items = (await client.get(f"/api/infra/environments/{env['id']}/incoming")).json()["items"]
    assert [i["message"] for i in items] == ["Run a program"]
    assert items[0]["plan_id"] is None and "external" in items[0]["why_not"]


async def test_a_pushed_plan_is_refused_once_the_code_moved_on(places, tmp_path):
    client, state = places.client, places.app.state
    env = await new_env(client)
    async with state.sessionmaker() as session:
        (await session.get(Environment, env["id"])).code = {"main.tf": "# written\n"}
        await session.commit()
    _, url = bare(tmp_path)
    await client.put("/api/infra/accounts/az1/repo", json={"url": url, "token": "tok-abcdef-1"})
    await settled(places.app)
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", url, str(work))
    (work / "shop/dev/main.tf").write_text("# pushed\n")
    git(work, "commit", "-q", "-am", "A comment")
    git(work, "push", "-q", "origin", "main")
    await places_module.pull(state, "az1")
    items = (await client.get(f"/api/infra/environments/{env['id']}/incoming")).json()["items"]
    plan = await ended(client, items[0]["plan_id"])
    assert plan["status"] == "ready", plan
    async with state.sessionmaker() as session:
        (await session.get(Environment, env["id"])).code = {"main.tf": "# edited since\n"}
        await session.commit()

    answer = await client.post(f"/api/infra/plans/{plan['id']}/apply", json={})
    assert answer.status_code == 409, answer.text
    assert answer.json()["detail"]["code"] == "changed"


async def test_a_commit_leaves_a_pushed_change_alone_until_it_is_applied_or_pushed_again(
    places, tmp_path
):
    client, state = places.client, places.app.state
    env = await new_env(client)
    async with state.sessionmaker() as session:
        (await session.get(Environment, env["id"])).code = {"main.tf": "# written\n"}
        await session.commit()
    repo, url = bare(tmp_path)
    await client.put("/api/infra/accounts/az1/repo", json={"url": url, "token": "tok-abcdef-1"})
    await settled(places.app)
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", url, str(work))
    (work / "shop/dev/main.tf").write_text("# pushed\n")
    git(work, "commit", "-q", "-am", "A comment")
    git(work, "push", "-q", "origin", "main")
    await places_module.pull(state, "az1")
    items = (await client.get(f"/api/infra/environments/{env['id']}/incoming")).json()["items"]
    plan = await ended(client, items[0]["plan_id"])
    for status in (plan["status"], "failed"):
        async with state.sessionmaker() as session:
            (await session.get(Plan, plan["id"])).status = status
            await session.commit()
        await places_module.commit(state, "az1", "Apply something", "tester")
        assert "# pushed" in git(repo, "show", "main:shop/dev/main.tf"), status

    # a newer push that puts OmniKrux's own code back ends the wait
    (work / "shop/dev/main.tf").write_text("# written\n")
    git(work, "commit", "-q", "-am", "Take it back")
    git(work, "push", "-q", "origin", "main")
    await places_module.pull(state, "az1")
    async with state.sessionmaker() as session:
        (await session.get(Environment, env["id"])).code = {"main.tf": "# edited since\n"}
        await session.commit()
    await places_module.commit(state, "az1", "Apply something", "tester")
    assert "# edited since" in git(repo, "show", "main:shop/dev/main.tf")

    # a push that failed, then the change made in OmniKrux and applied: the folder is let go
    git(work, "pull", "-q", "--rebase", "origin", "main")
    (work / "shop/dev/main.tf").write_text("# pushed again\n")
    git(work, "commit", "-q", "-am", "Another")
    git(work, "push", "-q", "origin", "main")
    await places_module.pull(state, "az1")
    items = (await client.get(f"/api/infra/environments/{env['id']}/incoming")).json()["items"]
    await ended(client, items[0]["plan_id"])
    async with state.sessionmaker() as session:
        (await session.get(Plan, items[0]["plan_id"])).status = "failed"
        environment = await session.get(Environment, env["id"])
        # a drift fix or a rebuild applies the same code: the push is still the newer one
        same = Plan(id="same", environment_id=env["id"], actor="tester", code=environment.code)
        await places_module.applied(state, session, environment, same)
        assert len(environment.incoming) == 1
        await settled(places.app)
        assert "# pushed again" in git(repo, "show", "main:shop/dev/main.tf")
        environment.code = {"main.tf": "# made here\n"}
        await session.commit()
        other = Plan(id="other", environment_id=env["id"], actor="tester", code=environment.code)
        await places_module.applied(state, session, environment, other)
        assert environment.incoming == []
    await settled(places.app)
    assert "# made here" in git(repo, "show", "main:shop/dev/main.tf")


async def test_code_is_never_written_again_into_a_state_in_a_bucket(places):
    client, state = places.client, places.app.state
    env = await new_env(client)
    async with state.sessionmaker() as session:
        (await session.get(Environment, env["id"])).place = {"kind": "s3", "bucket": "b"}
        await session.commit()

    async def quiet(*_, **__):
        return None

    state.codify._step = quiet
    with pytest.raises(TofuFailed, match="bucket"):
        await state.codify._write("r1", "missing", env["id"])


HIDDEN = [
    'data /**/ "external" "x" {\n  program = ["sh"]\n}\n',
    'data"external" "x" {\n}\n',
    'module /**/ "m" {\n  source = "x"\n}\n',
    'locals {\n  a = file /**/ ("/data/omnikrux.db")\n}\n',
    'data # c\n"external" "x" {\n}\n'.replace("# c\n", "/* c */"),
]


@pytest.mark.parametrize("main", HIDDEN)
def test_pushed_code_with_comment_between_tokens_is_not_planned(main):
    assert places_module.unsafe({**WRITTEN, "main.tf": main}, WRITTEN)


def test_strip_comments_keeps_strings_and_heredocs():
    strip = places_module.strip_comments
    assert strip('a = "x # y" # c\nb = 1') == 'a = "x # y" \nb = 1'
    assert strip("a = <<EOF\n/* keep */\nEOF\n/* gone */b") == "a = <<EOF\n/* keep */\nEOF\n b"
    assert strip("a /**/ b // c\nd") == "a   b \nd"


def test_a_quote_inside_an_interpolation_cannot_hide_code_from_the_check():
    main = (
        'locals { a = "${"/*"}" }\nlocals { b = file("/etc/x") }\nlocals { c = "*/" }\n'
        "data <<END-X\nEND\nEND-X\n"
    )
    assert places_module.unsafe({**WRITTEN, "main.tf": main}, WRITTEN)
    main = 'locals { a = <<END-X\n/*\nEND-X\n}\nlocals { b = file("/etc/x") }\n'
    assert places_module.unsafe({**WRITTEN, "main.tf": main}, WRITTEN)


# Texts both checks refuse: pushed code here, an edit in test_code_edit.py
_HEADS = [
    'data /**/ "external" "x" {\n}\n',
    'locals {\n  b = file /**/ ("/x")\n}\n',
    'resource "terraform_data" "n" {\n  provisioner /**/ "local-exec" {\n  }\n}\n',
    'provider /**/ "aws" {\n}\n',
    'module /**/ "m" {\n}\n',
    "terraform /**/ {\n}\n",
]
REFUSED_EVERYWHERE = [
    'data "\\u0065xternal" "x" {\n}\n',
    'resource "cloudflare_\\u0077orkers_script" "x" {\n  assets = {\n    directory = "/x"\n  }\n}\n',
    'locals {\n  a = provider :: aws :: x("1")\n}\n',
    'resource "aws_instance" "x" {\n  dynamic "\\u006fvf_deploy" {\n  }\n}\n',
    'resource "aws_instance" "x" {\n  provisioner "\\u006cocal-exec" {\n  }\n}\n',
    'locals {\n  a = "${file /**/ ("/x")}"\n}\n',
    'locals {\n  a = <<EOF\n${file /**/ ("/x")}\nEOF\n}\n',
    'locals {\n  a = "${file # )\n("/x")}"\n}\n',
    *('locals {\n  a = "x${ /* " */ 1 }y"\n}\n' + head for head in _HEADS),
    "locals {\n  a = templatestring(local.t, {})\n}\n",
    'locals {\n  a = "x${/* " */ 1}y"\n  c = -file /**/ ("/x")\n}\n',
    'locals {\n  a = "x${/* " */ 1}y"\n  c = 1/file /**/ ("/x")\n}\n',
    *(
        f'resource "{kind}" "x" {{\n  name = "a"\n}}\n'
        for kind in (
            "cloudflare_workers_script",
            "cloudflare_worker_version",
            "cloudflare_cloudforce_one_request_asset",
            "proxmox_file",
            "vsphere_ovf_vm_template",
        )
    ),
    *(
        f'resource "azurerm_x" "x" {{\n  {name} = "/x"\n}}\n'
        for name in (
            "content_file",
            "zip_deploy_file",
            "zip_file",
            "config_bundle",
            "local_ovf_path",
        )
    ),
    'resource "azurerm_x" "x" { zip_file = "/x" }\n',
    'resource "oci_datascience_job" "x" {\n  job_artifact = "/x"\n}\n',
    'data "oci_resourcemanager_stack_tf_state" "x" {\n  local_path = "/x"\n}\n',
    # a comment before the word, where the stripper is already out of step
    *(
        'locals {\n  a = "x${ /* " */ 1 }y"\n}\n/**/ ' + head
        for head in (
            'provisioner "local-exec" {\n}\n',
            'module "m" {\n}\n',
            'provider "aws" {\n}\n',
            "terraform {\n}\n",
            'data "terraform_remote_state" "x" {\n}\n',
            'resource "azurerm_x" "x" {\n  /**/ zip_deploy_file = "/x"\n}\n',
        )
    ),
]


@pytest.mark.parametrize("main", REFUSED_EVERYWHERE)
def test_pushed_code_that_hides_or_uploads_a_file_is_not_planned(main):
    assert places_module.unsafe({**WRITTEN, "main.tf": main}, WRITTEN)


@pytest.mark.parametrize("kind", tofu.PUSHED_FILE_TYPES)
def test_a_push_may_keep_a_written_file_resource_but_not_add_or_change_one(kind):
    block = f'resource "{kind}" "x" {{\n  filename = "function.zip"\n}}\n'
    written = {"providers.tf": WRITTEN["providers.tf"].replace("azurerm", kind.split("_")[0])}
    assert places_module.unsafe({**written, "main.tf": block}, written)  # added
    kept = {**written, "main.tf": block}
    assert places_module.unsafe(kept, kept) is None
    changed = {**written, "main.tf": block.replace("function.zip", "/x")}
    assert "reads a file" in places_module.unsafe(changed, kept)


def test_the_checks_answer_fast_on_hostile_text():
    started = time.monotonic()
    for text in (
        "file " * 60000,
        "module" + " " * 60000,
        'resource "aws_s3_object" ' * 10000,
        "data-" * 40000,
        "module-" * 30000,
        "provider {" * 20000,
        "\n" * 200000,
        "data /**/ " * 20000,
    ):
        places_module.unsafe({"main.tf": text}, {})
        code_edit.risky({"main.tf": text})
    assert time.monotonic() - started < 10


def test_the_checks_leave_the_recorded_code_alone():
    fixtures = list(Path(__file__).parent.rglob("*.tf"))
    assert fixtures
    for path in fixtures:
        files = {"main.tf": path.read_text(encoding="utf-8")}
        for pattern, _ in places_module._REFUSED + places_module._REFUSED_LINES:
            assert not pattern.search(files["main.tf"]), (path, pattern.pattern)
        assert not tofu.file_blocks(files, tofu.FILE_TYPES), path


@pytest.mark.parametrize(
    "main",
    [
        'data "\\u0074erraform_remote_state" "s" {\n  backend = "http"\n}\n',
        'resource "\\u0061ws_s3_object" "x" {\n  source = "/x"\n}\n',
    ],
)
def test_pushed_code_with_an_escaped_type_name_is_not_planned(main):
    assert "escaped" in places_module.unsafe({**WRITTEN, "main.tf": main}, WRITTEN)


def test_a_push_may_look_a_file_type_up_and_name_a_glob():
    main = 'data "azurerm_storage_blob" "x" {\n}\nlocals {\n  a = "b/data/*"\n}\n'
    assert places_module.unsafe({**WRITTEN, "main.tf": main}, WRITTEN) is None


async def test_a_commit_that_failed_stays_said_and_is_tried_again(places, tmp_path):
    client, state = places.client, places.app.state
    repo, url = bare(tmp_path)
    env = await new_env(client)
    await define(client, env["id"], [vm("web")])
    await applied(client, await planned(client, env["id"]))
    body = {"url": url, "branch": "main", "folder": "cloud", "token": "tok-abcdef-123"}
    assert (await client.put("/api/infra/accounts/az1/repo", json=body)).status_code == 200
    await settled(places.app)

    hook = repo / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n", newline="\n")
    hook.chmod(0o755)
    await define(client, env["id"], [vm("web"), vm("db", size="smallish")])
    await applied(client, await planned(client, env["id"]))
    await settled(places.app)
    await places_module.pull(
        state, "az1"
    )  # reading the repo works: the failed commit is still said
    await settled(places.app)
    got = (await client.get("/api/infra/accounts/az1/repo")).json()
    assert got["error"] and len(log(repo)) == 1

    hook.unlink()
    later = datetime.now(UTC) + timedelta(hours=2)
    state.clock = lambda: later
    await places_module.pull(state, "az1")
    await settled(places.app)
    got = (await client.get("/api/infra/accounts/az1/repo")).json()
    assert got["error"] is None and len(log(repo)) == 2


async def test_a_second_state_bucket_of_the_same_name_is_refused(places):
    url = "/api/infra/accounts/az1/state-bucket/plan"
    body = {"name": "contoso-states", "region": "westeurope", "storage_account": "contosostates"}
    first = await places.client.post(url, json=body)
    assert first.status_code == 201, first.text
    await ended(places.client, first.json()["plan"]["id"])
    answer = await places.client.post(url, json=body | {"storage_account": "typofixed"})
    assert answer.status_code == 201, answer.text  # nothing was made yet
    await ended(places.client, answer.json()["plan"]["id"])
    answer = await places.client.post(url, json=body)
    await ended(places.client, answer.json()["plan"]["id"])
    async with places.app.state.sessionmaker() as session:
        environment = await session.get(Environment, first.json()["environment_id"])
        environment.applied = environment.definitions
        await session.commit()
    answer = await places.client.post(url, json=body | {"storage_account": "otheraccount"})
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "name_taken"
    async with places.app.state.sessionmaker() as session:
        environment = await session.get(Environment, first.json()["environment_id"])
        assert environment.definitions[0]["extras"] == {"name": "contosostates"}


async def test_a_move_a_restart_cut_off_is_said_failed(tmp_path):
    async with served(tmp_path, {}) as first, first.app.state.sessionmaker() as session:
        when = datetime(2026, 1, 1)
        session.add(Environment(id="e1", service="shop", name="dev", account_ids=[],
                                definitions=[], created_at=when))  # fmt: skip
        session.add(PlaceMove(id="m1", environment_id="e1", source={"kind": "omnikrux"},
                              target={"kind": "gcs", "bucket": "b", "key": "k"}, checks=[], status="moving",
                              actor="ana", created_at=when))  # fmt: skip
        await session.commit()
    async with served(tmp_path, {}) as again:
        move = (await again.client.get("/api/infra/place-moves/m1")).json()
        assert move["status"] == "failed" and "restarted" in move["error"]["message"]
        assert "in b " in move["error"]["message"]  # the copy that may be left there


# a string inside `${ }` that puts the comment remover out of step for the rest of the text
OUT_OF_STEP = 'locals { a = "x${ /* " */ 1 }y" }\n'


@pytest.mark.parametrize(
    "name", ["source", "source_dir", "source_file", "filename", *tofu.FILE_ARGS.split("|")]
)
def test_a_comment_after_a_file_argument_is_not_planned_behind_a_misread_string(name):
    block = f'resource "x_y" "f" {{\n  {name} /**/ = "/x"\n}}\n'
    assert places_module.unsafe({**WRITTEN, "main.tf": OUT_OF_STEP + block}, WRITTEN)
