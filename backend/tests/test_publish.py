"""Publishing images (X198): the tag rule, the workflow's guard rails, the image checks, compose."""

import importlib.util
import io
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_FILE = ROOT / ".github" / "workflows" / "publish.yml"
WORKFLOW = yaml.safe_load(WORKFLOW_FILE.read_text(encoding="utf-8"))
BASH = shutil.which("bash")
RELEASE_ONLY = "github.event_name == 'release'"


def _plan(tag: str) -> tuple[int, dict[str, str]]:
    # The tag goes through the environment, as in the workflow: a newline survives that on Windows.
    cmd = [BASH, "-c", 'bash scripts/publish-plan.sh "$TAG"']
    r = subprocess.run(
        cmd,
        cwd=ROOT,
        env=os.environ | {"TAG": tag},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return r.returncode, dict(line.split("=", 1) for line in r.stdout.splitlines())


@pytest.mark.skipif(not BASH, reason="needs bash")
@pytest.mark.parametrize(
    ("app", "targets"),
    [
        ("kubernetes", ["kubernetes"]),
        ("monitoring", ["monitoring"]),
        ("email", ["email"]),
        ("calendar", ["calendar"]),
        ("compliance", ["compliance"]),
        ("assistant", ["assistant"]),
        ("hub", ["hub"]),
        ("cloud", ["infra"]),
        ("security", ["secops"]),
        ("agents", ["agents", "agents-shell"]),
    ],
)
def test_every_app_names_its_images(app, targets):
    code, out = _plan(f"{app}-v0.1.0-alpha.2")
    assert code == 0
    assert json.loads(out["targets"]) == targets
    assert (out["version"], out["moving"]) == ("0.1.0-alpha.2", "alpha")
    code, out = _plan(f"{app}-v1.2.3")
    assert (code, out["version"], out["moving"]) == (0, "1.2.3", "latest")


@pytest.mark.skipif(not BASH, reason="needs bash")
@pytest.mark.parametrize(
    "tag",
    [
        "infra-v0.1.0",  # the app is called cloud, not infra
        "nothing-v0.1.0",
        "kubernetes-0.1.0",
        "kubernetes-v0.1",
        "kubernetes-v0.1.0-gamma.1",
        "kubernetes-v0.1.0-alpha",
        "kubernetes-v0.1.0-alpha.1; echo x",
        "kubernetes-v0.1.0\nhub-v1.0.0",
        "v0.1.0",
        "",
    ],
)
def test_bad_tags_stop(tag):
    code, out = _plan(tag)
    assert code == 1 and not out


def test_workflow_triggers_and_permissions():
    assert set(WORKFLOW[True]) == {"release", "workflow_dispatch"}  # YAML 1.1 reads `on` as True
    assert WORKFLOW[True]["release"] == {"types": ["published"]}
    assert WORKFLOW["permissions"] == {"contents": "read"}
    for name, job in WORKFLOW["jobs"].items():
        assert (job["permissions"].get("packages") == "write") == (name in {"build", "join"}), name
    assert WORKFLOW["jobs"]["plan"]["permissions"]["packages"] == "read"


def test_workflow_actions_are_pinned_and_tag_goes_through_env():
    for line in WORKFLOW_FILE.read_text(encoding="utf-8").splitlines():
        if "uses:" in line:
            assert "uses: actions/" in line and len(line.split("@")[1].split()[0]) == 40, line
    for job in WORKFLOW["jobs"].values():
        for step in job["steps"]:
            assert "${{" not in step.get("run", ""), step.get("name")


def test_manual_start_cannot_push():
    # The version check logs in to read (plan has packages: read only); every write is release only.
    assert WORKFLOW["jobs"]["plan"]["permissions"]["packages"] == "read"
    writes = 0
    for name in ("build", "join"):
        job = WORKFLOW["jobs"][name]
        for step in job["steps"]:
            if "docker login" in step.get("run", ""):
                writes += 1
                assert RELEASE_ONLY in (step.get("if"), job.get("if")), (name, step.get("name"))
    assert writes == 2  # the push, the join
    for step in WORKFLOW["jobs"]["build"]["steps"]:
        assert "docker push" not in step.get("run", "") or step["if"] == RELEASE_ONLY


def test_a_job_that_runs_a_script_checks_out_first():
    for name, job in WORKFLOW["jobs"].items():
        steps = job["steps"]
        for i, step in enumerate(steps):
            if "scripts/" in step.get("run", ""):
                assert any("actions/checkout" in s.get("uses", "") for s in steps[:i]), name


def test_a_version_is_never_replaced():
    jobs = WORKFLOW["jobs"]
    for name, step in (("plan", 2), ("build", 4), ("join", 1)):
        assert "image-new.sh" in jobs[name]["steps"][step]["run"], name
    assert WORKFLOW["concurrency"]["cancel-in-progress"] is False
    assert jobs["join"]["strategy"]["fail-fast"] is False


def test_images_are_built_on_their_own_processor_type():
    build = WORKFLOW["jobs"]["build"]
    assert build["strategy"]["matrix"]["arch"] == ["amd64", "arm64"]
    assert "ubuntu-24.04-arm" in build["runs-on"]
    assert "--no-cache" in build["steps"][1]["run"]
    assert "check-image.sh" in build["steps"][2]["run"]
    assert WORKFLOW["jobs"]["join"]["needs"] == ["plan", "build"]


def _layer(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _image(tmp_path, layers, user="10001:10001", env=()) -> str:
    cfg = {"config": {"User": user, "Env": list(env), "Labels": {}}, "history": []}
    manifest = [{"Config": "cfg.json", "Layers": [f"l{i}.tar" for i in range(len(layers))]}]
    members = {"manifest.json": json.dumps(manifest).encode(), "cfg.json": json.dumps(cfg).encode()}
    members |= {f"l{i}.tar": _layer(files) for i, files in enumerate(layers)}
    path = tmp_path / "image.tar"
    path.write_bytes(_layer(members))
    return str(path)


def _check(path):
    spec = importlib.util.spec_from_file_location(
        "check_image", ROOT / "scripts" / "check_image.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.check(path)


def test_clean_image_passes(tmp_path):
    layers = [{"app/backend/omnikrux/a.py": b"print(1)", "etc/hosts": b""}]
    assert _check(_image(tmp_path, layers, env=["PATH=/bin"])) == []


def test_planted_files_are_found_even_when_deleted_later(tmp_path):
    layers = [
        {
            "app/.env": b"A=1",
            "app/backend/omnikrux/k.py": b"-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n",
            "app/backend/omnikrux/h.py": b"p = '/Users/someone/x'",
            "app/backend/tests/t.py": b"x",
        },
        {"app/.wh..env": b""},  # the deletion: the file is still in the first layer
    ]
    found = " ".join(_check(_image(tmp_path, layers)))
    for want in (
        "app/.env",
        "private key block: app/backend/omnikrux/k.py",
        "home path: app/backend/omnikrux/h.py",
        "tests or docs",
    ):
        assert want in found
    assert "BEGIN" not in found and "someone" not in found  # names only, never content


def test_root_files_and_more_secret_names_are_found(tmp_path):
    layers = [{"/.env": b"A=1", "./.git/config": b"x", "app/ui/a.js": b"p='/home/bob/x'"}]
    env = [
        "npm_token=abc",
        "DATABASE_URL=postgres://u:pw@h/d",
        "GPG_KEY=ABCDEF",
        "OMNIKRUX_JOIN_KEY=",
    ]
    found = " ".join(_check(_image(tmp_path, layers, env=env)))
    for want in (": .env", ": .git/config", "home path: app/ui/a.js", "npm_token"):
        assert want in found
    assert found.count("in environment") == 2  # npm_token and the URL with a password
    assert "GPG_KEY" not in found and "OMNIKRUX_JOIN_KEY" not in found


def test_user_and_secret_values_are_found_without_printing_them(tmp_path):
    found = " ".join(
        _check(_image(tmp_path, [{}], user="root", env=["DB_PASSWORD=hunter2hunter2", "OK="]))
    )
    assert "uid 10001" in found and "DB_PASSWORD" in found and "hunter2" not in found


def test_compose_names():
    if not shutil.which("docker"):
        pytest.skip("needs docker")
    clean = {k: v for k, v in os.environ.items() if not k.startswith("OMNIKRUX_")}

    def images(env):
        cmd = ["docker", "compose", "--profile", "all", "--profile", "agents", "config", "--images"]
        out = subprocess.run(
            cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=60, check=False
        ).stdout
        return set(out.split())

    today = images(clean)
    assert "omnikrux-infra:dev" in today and all(
        i.startswith("omnikrux-") and i.endswith(":dev") for i in today
    )
    ready = images(
        clean | {"OMNIKRUX_IMAGES": "ghcr.io/omnikrux/omnikrux", "OMNIKRUX_TAG": "alpha"}
    )
    assert "ghcr.io/omnikrux/omnikrux-agents-shell:alpha" in ready and len(ready) == len(today)
