"""scripts/sample-cluster.sh, run with a fake docker and kind: it names its own kubeconfig file
on every kind call, and it keeps the kubeconfig list a person already has."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "sample-cluster.sh"
# The hub's /data file is $STATE/data.
DOCKER = """#!/bin/sh
case "$*" in
  "compose ps -q hub") echo abc ;;
  *"test -f /data/"*) [ -f "$STATE/data" ] ;;
  *"cat >/data/"*) cat >"$STATE/data" ;;
  *"rm -f /data/"*) rm -f "$STATE/data" ;;
  "exec -i "*) cat >"$STATE/manifests" ;;
esac
"""
KIND = """#!/bin/sh
echo "$*" >>"$STATE/kind.log"
if [ "$1 $2" = "create cluster" ]; then
  while [ "$1" != --kubeconfig ]; do shift; done
  cat >/dev/null
  printf 'current-context: kind-omnikrux-sample\\n' >"$2"
fi
"""


@pytest.mark.skipif(not shutil.which("sh"), reason="needs sh")
@pytest.mark.parametrize("mine", ["", "OMNIKRUX_KUBECONFIG=/data/mine.yaml"])
def test_adding_and_removing_leaves_the_env_as_it_was(tmp_path, mine):
    bin_dir, work = tmp_path / "bin", tmp_path / "work"
    bin_dir.mkdir()
    work.mkdir()
    for name, text in (("docker", DOCKER), ("kind", KIND)):
        (bin_dir / name).write_bytes(text.encode())
        (bin_dir / name).chmod(0o755)
    (work / "docker-compose.yml").write_text("OMNIKRUX_KUBECONFIG\n")
    env_file = work / ".env"
    env_file.write_bytes(f"OMNIKRUX_PORT=1\n{mine}\n".encode())
    env = os.environ | {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "STATE": tmp_path.as_posix(),
    }

    def run(*args):
        done = subprocess.run(
            [shutil.which("sh"), str(SCRIPT), *args],
            cwd=work,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert done.returncode == 0, done.stdout + done.stderr
        return [line for line in env_file.read_text().splitlines() if line]

    listed = (mine.partition("=")[2] or "/kube/config") + ":/data/sample-kubeconfig.yaml"
    for _ in range(2):  # a second run changes nothing
        assert run() == ["OMNIKRUX_PORT=1", f"OMNIKRUX_KUBECONFIG={listed}"]
    assert (tmp_path / "data").read_text() == "current-context: Sample\n"
    applied = list(yaml.safe_load_all((tmp_path / "manifests").read_text()))
    assert [d["kind"] for d in applied].count("Deployment") == 7

    assert run("remove") == [line for line in ("OMNIKRUX_PORT=1", mine) if line]
    assert not (tmp_path / "data").exists() and not (work / "sample-kubeconfig.yaml").exists()
    calls = (tmp_path / "kind.log").read_text().splitlines()
    assert all("--kubeconfig" in call for call in calls if call != "get clusters"), calls
