"""An OpenTofu run can open only its own folder and what it needs to start (closed.py). The
tests that really lock need Linux with Landlock and are skipped elsewhere."""

import asyncio
import json
import logging
import os
import shutil
import signal
import sys
from pathlib import Path

import pytest

from omnikrux.infra.engine import closed
from omnikrux.infra.engine.tofu import Run, TofuFailed

linux = pytest.mark.skipif(not closed.version(), reason="needs Linux with Landlock")


@pytest.fixture(autouse=True)
def _fresh_check():
    check = closed.lockable  # before a test swaps it
    check.cache_clear()
    yield
    check.cache_clear()


def a_run(tofu: str, cache: Path) -> Run:
    return Run(tofu=tofu, cache=cache, files={})


def test_the_command_for_a_closed_in_run(tmp_path, monkeypatch):
    monkeypatch.setattr(closed, "lockable", lambda: True)
    certs = os.pathsep.join(["/x/certs", "/y/certs"])
    monkeypatch.setenv("SSL_CERT_FILE", "/x/ca.pem")
    monkeypatch.setenv("SSL_CERT_DIR", certs)
    with a_run(sys.executable, tmp_path / "cache") as run:
        argv, env = run._start(["plan", "-json"])
        folder = str(run.folder)
    tofu = shutil.which(sys.executable)
    assert argv[:4] == [sys.executable, "-I", "-S", closed.__file__]
    assert argv[4 : argv.index("--")] == [
        f"rw={folder}", f"rw={tmp_path / 'cache'}", "rw=/dev/null",
        "ro=/usr", "ro=/lib", "ro=/bin", "ro=/sbin", "ro=/etc", "ro=/app",
        "ro=/dev/urandom", "ro=/dev/random", f"ro={os.path.dirname(os.path.realpath(tofu))}",
        "ro=/x/ca.pem", "ro=/x/certs", "ro=/y/certs",
    ]  # fmt: skip
    assert argv[argv.index("--") + 1 :] == [tofu, "plan", "-json"]
    assert env["TMPDIR"] == folder
    assert (tmp_path / "cache").is_dir()  # a path that is missing is not opened


def test_without_landlock_the_run_goes_on_as_before(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(closed, "version", lambda: 0)
    with a_run("tofu", tmp_path / "cache") as run, caplog.at_level(logging.WARNING):
        assert run._start(["plan"]) == (["tofu", "plan"], run.env)
        assert run._start(["show"]) == (["tofu", "show"], run.env)
    assert [r.name for r in caplog.records] == [closed.__name__]  # said once


async def test_a_missing_opentofu_keeps_its_message(tmp_path, monkeypatch):
    monkeypatch.setattr(closed, "lockable", lambda: True)
    run = a_run(str(tmp_path / "no-tofu"), tmp_path / "cache")
    with run, pytest.raises(TofuFailed) as failed:
        await run.fmt()
    assert failed.value.code == "no_tofu"


# What a program reads inside the lock: python stands in for OpenTofu.
TRY = """
import json, os, subprocess, sys

def attempt(what):
    try:
        return what()
    except PermissionError:
        return "refused"

data, cache = sys.argv[1], sys.argv[2]
print(json.dumps({
    "data": attempt(lambda: open(data + "/omnikrux.db").read()),
    "server": attempt(lambda: open("/proc/1/environ", "rb").read().decode()),
    "list": attempt(lambda: os.listdir(data)),
    "cache": attempt(lambda: open(cache + "/provider").read()),
    "child": subprocess.run(["cat", data + "/omnikrux.db"], capture_output=True).returncode,
    "own": attempt(lambda: open(os.environ["TMPDIR"] + "/mine", "w").write("x")),
}))
"""


@linux
async def test_only_its_own_folders_open(tmp_path, monkeypatch):
    data = tmp_path / "data"
    cache = data / "providers"  # as in the image: the one part of /data a run may use
    cache.mkdir(parents=True)
    (data / "omnikrux.db").write_text("secret")
    (cache / "provider").write_text("plugin")
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "not-there.pem"))  # no error
    with a_run(sys.executable, cache) as run:
        seen = json.loads(await run._capture(["-c", TRY, str(data), str(cache)]))
    assert seen.pop("child") != 0
    assert seen == {
        "data": "refused",
        "server": "refused",
        "list": "refused",
        "cache": "plugin",
        "own": 1,
    }


@linux
async def test_exit_code_and_stop_reach_the_program(tmp_path):
    with a_run(sys.executable, tmp_path / "cache") as run:
        with pytest.raises(TofuFailed):
            await run._run(["-c", "raise SystemExit(7)"], 30, plain=True)
        assert run.process.returncode == 7
        run.on_line = lambda _: run.stop()
        with pytest.raises(TofuFailed):
            code = "import time; print('up', flush=True); time.sleep(30)"
            await asyncio.wait_for(run._run(["-c", code], 30, plain=True), 20)
        assert run.process.returncode == -signal.SIGTERM


@linux
async def test_the_az_stand_in_starts_inside(tmp_path):
    with a_run(sys.executable, tmp_path / "cache") as run:
        token = run.folder / "az-token.json"
        token.write_text(json.dumps({"subscription_id": "s", "tenant_id": "t", "token": "k"}))
        from omnikrux.infra.engine.creds import BIN

        run.env |= {"OMNIKRUX_AZ_TOKEN": str(token), "PATH": f"{BIN}:{os.environ['PATH']}"}
        code = "import subprocess; print(subprocess.check_output(['az', 'account', 'show']))"
        assert b'"tenantId": "t"' in await run._capture(["-c", code])


@linux
def test_locking_that_fails_stops_the_run(tmp_path, capsys, monkeypatch):
    def broken(_):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(closed, "lock", broken)
    monkeypatch.setattr(os, "execvp", lambda *a: pytest.fail("started without the lock"))
    with pytest.raises(SystemExit) as stopped:
        closed.main(["ro=/usr", "--", "true"])
    assert "was not started" in str(stopped.value)


# The real OpenTofu: what hostile code would call, and what OmniKrux itself runs.
tofu = os.environ.get("OMNIKRUX_TOFU") or shutil.which("tofu")


@linux
@pytest.mark.skipif(not tofu, reason="needs OpenTofu")
async def test_real_opentofu_closed_in(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "omnikrux.db").write_text("secret")
    main = "".join(
        f'output "{name}" {{\n value = {value}\n}}\n'
        for name, value in {
            "data": f'try(file("{data}/omnikrux.db"), "refused")',
            "server": 'try(file("/proc/1/environ"), "refused")',
            "list": f'fileset("{data}", "*")',
        }.items()
    )
    with Run(tofu=tofu, cache=data / "providers", files={"main.tf": main}) as run:
        await run.init()
        shown, _ = await run.plan()
        values = {k: v["after"] for k, v in shown["output_changes"].items()}
        assert values == {"data": "refused", "server": "refused", "list": []}
        await run.fmt()
        assert await run.schema()
        state = {"version": 4, "serial": 1, "lineage": "x", "outputs": {}, "resources": []}
        await run.push(json.dumps(state).encode())
        assert json.loads(await run.pull())["lineage"] == "x"
