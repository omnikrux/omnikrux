"""Publishing images (X198): the tag rule, the workflow's guard rails, the image checks, compose."""

import importlib.util
import io
import json
import os
import re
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


WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))


def _perm(name, key):
    return WORKFLOW["jobs"][name].get("permissions", {}).get(key)


def test_workflow_triggers_and_permissions():
    assert set(WORKFLOW[True]) == {"release", "workflow_dispatch"}  # YAML 1.1 reads `on` as True
    assert WORKFLOW[True]["release"] == {"types": ["published"]}
    assert WORKFLOW["permissions"] == {"contents": "read"}
    jobs = WORKFLOW["jobs"]
    for name in jobs:
        assert (_perm(name, "packages") == "write") == (name in {"push", "join"}), name
        assert (_perm(name, "id-token") == "write") == (name == "join"), name
        assert (_perm(name, "attestations") == "write") == (name == "join"), name
    assert _perm("plan", "packages") == "read"
    assert jobs["build"]["permissions"] == {"contents": "read"}
    assert jobs["approve"]["permissions"] == {}


def test_every_action_is_pinned_and_tag_goes_through_env():
    for f in WORKFLOWS:
        for line in f.read_text(encoding="utf-8").splitlines():
            if "uses:" in line:
                assert "uses: actions/" in line or "uses: github/" in line, (f.name, line)
                assert re.fullmatch(r"[0-9a-f]{40}", line.split("@")[1].split()[0]), (f.name, line)
    for job in WORKFLOW["jobs"].values():
        for step in job["steps"]:
            assert "${{" not in step.get("run", ""), step.get("name")


def test_only_a_published_release_starts_anything_by_itself():
    for f in WORKFLOWS:
        triggers = set(yaml.safe_load(f.read_text(encoding="utf-8"))[True])
        assert triggers <= {"workflow_dispatch"} | (
            {"release"} if f.name == "publish.yml" else set()
        ), f.name


def test_manual_start_cannot_push():
    jobs = WORKFLOW["jobs"]
    for name in ("approve", "push", "join"):
        assert jobs[name]["if"] == RELEASE_ONLY, name
    for step in jobs["build"]["steps"]:
        assert "docker login" not in step.get("run", "") and "docker push" not in step.get(
            "run", ""
        )
    uploads = [s for s in jobs["build"]["steps"] if "upload-artifact" in s.get("uses", "")]
    assert uploads and all(
        s["if"] == RELEASE_ONLY and 1 <= s["with"]["retention-days"] <= 7 for s in uploads
    )


def test_one_approval_gates_every_push():
    jobs = WORKFLOW["jobs"]
    assert jobs["approve"]["environment"] == "release" and jobs["approve"]["needs"] == "build"
    assert "strategy" not in jobs["approve"]
    assert "environment" not in jobs["push"] and "environment" not in jobs["join"]
    assert "approve" in jobs["push"]["needs"] and "build" in jobs["push"]["needs"]


def test_a_job_that_runs_a_script_checks_out_first():
    for name, job in WORKFLOW["jobs"].items():
        steps = job["steps"]
        for i, step in enumerate(steps):
            if "scripts/" in step.get("run", ""):
                assert any("actions/checkout" in s.get("uses", "") for s in steps[:i]), name


def test_a_version_is_never_replaced():
    jobs = WORKFLOW["jobs"]
    for name, step in (("plan", 3), ("push", 3)):
        assert "image-new.sh" in jobs[name]["steps"][step]["run"], name
    assert WORKFLOW["concurrency"]["cancel-in-progress"] is False
    assert jobs["join"]["strategy"]["fail-fast"] is False


def test_images_are_built_on_their_own_processor_type_and_pushed_as_checked():
    jobs = WORKFLOW["jobs"]
    for name in ("build", "push"):
        assert jobs[name]["strategy"]["matrix"]["arch"] == ["amd64", "arm64"], name
        assert "ubuntu-24.04-arm" in jobs[name]["runs-on"], name
    assert "--no-cache" in jobs["build"]["steps"][1]["run"]
    assert "check-image.sh" in jobs["build"]["steps"][2]["run"]
    assert "image-pass.sh save" in jobs["build"]["steps"][4]["run"]
    assert "image-pass.sh load" in jobs["push"]["steps"][2]["run"]
    assert jobs["join"]["needs"] == ["plan", "push"]
    # The join takes the pushed digests, never the -amd64 or -arm64 tags.
    join_run = "".join(s.get("run", "") for s in jobs["join"]["steps"])
    assert "-amd64" not in join_run and "-arm64" not in join_run and "@" in join_run
    attest = next(s for s in jobs["join"]["steps"] if "actions/attest" in s.get("uses", ""))
    assert attest["with"]["push-to-registry"] is True
    # The version tag is made after the attestation, and the digests are fetched by exact name.
    steps = [s.get("name", s.get("uses", "")) for s in jobs["join"]["steps"]]
    assert steps.index("Give the signed image its version") > steps.index(attest["uses"])
    for s in jobs["join"]["steps"]:
        if "download-artifact" in s.get("uses", ""):
            assert "*" not in s["with"].get("name", "") + s["with"].get("pattern", "")
    assert jobs["join"]["concurrency"]["cancel-in-progress"] is False


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def _run_script(args, cwd=ROOT, stdin=""):
    return subprocess.run(
        [BASH, *args], cwd=cwd, input=stdin, capture_output=True, text=True, timeout=30, check=False
    )


@pytest.mark.skipif(not BASH, reason="needs bash")
def test_a_release_must_be_on_main(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "a@b.c")
    _git(repo, "config", "user.name", "t")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "one")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    on_main = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    _git(repo, "checkout", "-q", "-b", "side")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "off main")
    script = str(ROOT / "scripts" / "tag-on-main.sh")
    assert _run_script([script, on_main, "origin/main"], repo).returncode == 0
    off = _run_script([script, "HEAD", "origin/main"], repo)
    assert off.returncode == 1 and "not on main" in off.stdout + off.stderr
    assert _run_script([script, "nope", "origin/main"], repo).returncode == 2


@pytest.mark.skipif(not BASH, reason="needs bash")
@pytest.mark.parametrize(
    ("version", "existing", "want"),
    [
        ("1.0.0", "", "move"),
        ("1.0.0", "1.0.1\n1.0.0\n", "keep"),
        ("1.1.0", "1.0.1\n1.0.0\n", "move"),
        ("1.0.0-alpha.10", "1.0.0-alpha.9\n", "move"),
        ("1.0.0-alpha.1", "1.0.0-alpha.9\n", "keep"),
        ("1.0.0-alpha.1", "1.0.0\n", "move"),  # alpha and latest compete only with their own kind
        ("1.0.0", "1.1.0-alpha.1\n", "move"),
    ],
)
def test_a_moving_tag_moves_only_to_the_highest_version(version, existing, want):
    r = _run_script(["scripts/moving-tag.sh", version], stdin=existing)
    assert r.returncode == 0 and r.stdout.strip() == want, r.stderr


def test_ci_and_scan_install_uv_from_hashes():
    req = (ROOT / "scripts" / "ci-uv.txt").read_text(encoding="utf-8")
    assert "uv==0.13.7" in req and req.count("--hash=sha256:") >= 2
    for name in ("ci.yml", "scan.yml"):
        text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
        assert "pip install --require-hashes -r " in text and "ci-uv.txt" in text, name
    assert "by hand only" in (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def _layer(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for name, data in files.items():
            data, mode = data if isinstance(data, tuple) else (data, 0o644)
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


LABELS = {
    "org.opencontainers.image.source": "https://github.com/omnikrux/omnikrux",
    "org.opencontainers.image.licenses": "AGPL-3.0-only",
    "org.opencontainers.image.title": "omnikrux-email",
}
NOTICES = {"usr/share/licenses/omnikrux/THIRD_PARTY.md": b"notices"}


def _image(tmp_path, layers, user="10001:10001", env=(), labels=LABELS) -> str:
    cfg = {"config": {"User": user, "Env": list(env), "Labels": labels}, "history": []}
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
    layers = [{"app/backend/omnikrux/a.py": b"print(1)", "etc/hosts": b"", **NOTICES}]
    assert _check(_image(tmp_path, layers, env=["PATH=/bin"])) == []


def _found(tmp_path, bad: dict, **kw) -> list[str]:
    """The findings for a clean image plus one bad member."""
    return _check(_image(tmp_path, [{"etc/hosts": b"", **NOTICES}, bad], **kw))


@pytest.mark.parametrize(
    ("bad", "want"),
    [
        ({"app/x": (b"", 0o4755)}, "setuid or setgid file: app/x"),
        ({"app/w": (b"", 0o666)}, "world writable file: app/w"),
        ({"usr/local/bin/uv": b"x"}, "tool that must not be in the image: usr/local/bin/uv"),
        ({"app/.venv/bin/uvx": b"x"}, "tool that must not be in the image: app/.venv/bin/uvx"),
        ({"usr/local/lib/python3.13/site-packages/pip/__init__.py": b"x"}, "tool that must not be in the image: usr/local/lib/python3.13/site-packages/pip/__init__.py"),
        ({"usr/local/bin/pip3": b"x"}, "tool that must not be in the image: usr/local/bin/pip3"),
        ({"AGENTS.md": b"x"}, "forbidden file: AGENTS.md"),
        ({"app/." + "c" + "laude/s.json": b"x"}, "forbidden folder: app/." + "c" + "laude/s.json"),
        ({"app/docs/superpowers/p.md": b"x"}, "package cache or internal notes: app/docs/superpowers/p.md"),
        ({"app/ca.pem": b"x"}, "forbidden file: app/ca.pem"),
        ({"app/backend/omnikrux/t.py": b"k = 'AIza" + b"a" * 35 + b"'"}, "secret like value: app/backend/omnikrux/t.py"),
        ({"app/backend/omnikrux/j.py": b"eyJabcdefghij.eyJabcdefghij.abcdefghij"}, "secret like value: app/backend/omnikrux/j.py"),
    ],
)  # fmt: skip
def test_each_new_rule_finds_its_one_bad_member(tmp_path, bad, want):
    assert _found(tmp_path, bad) == [want]


def test_what_a_later_layer_hides_is_not_on_the_final_file_system(tmp_path):
    hidden = [
        {"usr/local/bin/pip": b"x", "app/w": (b"", 0o666)},
        {"usr/local/bin/.wh.pip": b"", "app/.wh.w": b""},
    ]
    layers = [{"etc/hosts": b"", **NOTICES}, *hidden]
    assert _check(_image(tmp_path, layers)) == []


def test_pip_is_allowed_only_in_the_agent_shell(tmp_path):
    shell = LABELS | {"org.opencontainers.image.title": "omnikrux-agents-shell"}
    assert _found(tmp_path, {"usr/local/bin/pip": b"x"}, labels=shell) == []


def test_labels_and_licences_are_required(tmp_path):
    layers = [{"usr/local/bin/helm": b"x", "app/static/index.html": b"x"}]
    found = " ".join(_check(_image(tmp_path, layers, labels={"com.docker.compose.project": "p"})))
    for want in (
        "label missing: org.opencontainers.image.source",
        "hand built image label: com.docker.compose.project",
        "licence notices missing",
        "licence of helm missing",
        "licences of the web pages missing: app/static",
    ):
        assert want in found
    layers = [
        {
            "usr/local/bin/helm": b"x",
            "usr/share/licenses/helm/LICENSE": b"x",
            "app/static/index.html": b"x",
            "app/static/THIRD_PARTY_LICENSES.md": b"x",
            **NOTICES,
        }
    ]
    assert _check(_image(tmp_path, layers)) == []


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


def test_cosign_signs_by_digest_after_attest_and_before_the_version():
    steps = WORKFLOW["jobs"]["join"]["steps"]
    names = [s.get("name", s.get("uses", "")) for s in steps]
    attest = next(i for i, n in enumerate(names) if n.startswith("actions/attest"))
    sign = names.index("Sign with cosign")
    assert names.index("Get cosign") < names.index("Join both types") and "login" not in "".join(
        steps[names.index("Get cosign")]["run"]
    )
    assert attest < sign < names.index("Give the signed image its version")
    run = steps[sign]["run"]
    assert 'cosign sign --yes --recursive "$IMAGE@$DIGEST"' in run
    assert 'cosign verify --certificate-identity "https://github.com/$WORKFLOW_REF"' in run
    assert "token.actions.githubusercontent.com" in run and "$VERSION" not in run
    assert _perm("join", "id-token") == "write"
    assert (
        "cosign"
        not in WORKFLOW_FILE.read_text(encoding="utf-8").split("  push:")[1].split("  join:")[0]
    )


def _fake_cosign(tmp_path, content=b"#!/bin/sh\necho fake\n", sha=None):
    import hashlib

    rel = tmp_path / "rel"
    rel.mkdir()
    machine = subprocess.check_output([BASH, "-c", "uname -m"], text=True).strip()
    arch = "arm64" if machine in ("aarch64", "arm64") else "amd64"
    (rel / f"cosign-linux-{arch}").write_bytes(content)
    sha = sha or hashlib.sha256(content).hexdigest()
    df = tmp_path / "Dockerfile"
    df.write_text(
        f"ARG COSIGN_VERSION=9.9.9\nARG COSIGN_AMD64_SHA256={sha}\nARG COSIGN_ARM64_SHA256={sha}\n"
    )
    return df, {"COSIGN_BASE_URL": rel.as_uri()}


@pytest.mark.skipif(not BASH, reason="needs bash")
def test_cosign_script_takes_version_and_checksum_from_the_dockerfile(tmp_path):
    df, env = _fake_cosign(tmp_path)
    out = tmp_path / "bin"
    r = subprocess.run(
        [BASH, "scripts/get-cosign.sh", str(out), str(df)],
        cwd=ROOT, env=os.environ | env, capture_output=True, text=True, timeout=30, check=False,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert os.access(out / "cosign", os.X_OK)
    # the real Dockerfile has what the script reads
    real = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^ARG COSIGN_VERSION=\d+\.\d+\.\d+$", real, re.MULTILINE)
    assert (
        len(re.findall(r"^ARG COSIGN_(?:AMD64|ARM64)_SHA256=[0-9a-f]{64}$", real, re.MULTILINE))
        == 2
    )


@pytest.mark.skipif(not BASH, reason="needs bash")
def test_cosign_script_refuses_a_file_with_the_wrong_checksum(tmp_path):
    df, env = _fake_cosign(tmp_path, sha="0" * 64)
    out = tmp_path / "bin"
    r = subprocess.run(
        [BASH, "scripts/get-cosign.sh", str(out), str(df)],
        cwd=ROOT, env=os.environ | env, capture_output=True, text=True, timeout=30, check=False,
    )  # fmt: skip
    assert r.returncode == 1 and not (out / "cosign").exists()
