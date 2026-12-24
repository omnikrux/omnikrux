"""Each app runs on its own: no app imports another, and each image can import all it holds."""

import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).parents[1]
CODE = BACKEND / "omnikrux"
DOCKERFILE = (BACKEND.parent / "Dockerfile").read_text(encoding="utf-8")
IMAGES = (
    "hub",
    "kubernetes",
    "monitoring",
    "email",
    "calendar",
    "infra",
    "compliance",
    "secops",
    "assistant",
    "agents",
)
# Folders and files (without .py) that belong to one app. All other code is shared.
OWN = {app: (app,) for app in IMAGES} | {
    "kubernetes": (
        "kubernetes",
        "watch",
        "logs",
        "exec",
        "metrics",
        "portforward",
        "stream_sessions",
        # Kubernetes only, kept in shared folders.
        "actions/falco",
        "actions/wazuh",
        "resources/api",
        "kube/source",
    )
}
# A plain terminal relay the Agent terminal uses too.
SHARED = ("exec", "exec/session")


def owner(module: str) -> str | None:
    path = module.removeprefix("omnikrux.").replace(".", "/")
    if path in SHARED or path.startswith("exec/session/"):
        return None
    for app, roots in OWN.items():
        if any(path == r or path.startswith(r + "/") for r in roots):
            return app
    return None


def imported(tree: ast.AST, name: str):
    """Every module a file names: imports anywhere (lazy ones too) and "omnikrux.x" strings."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from ((a.name, node.lineno) for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:  # relative: counted from the file's own package
                package = ["omnikrux", *name.split("/")][: -node.level]
                base = ".".join(package + ([base] if base else []))
            yield from ((f"{base}.{a.name}", node.lineno) for a in node.names)
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and re.fullmatch(r"omnikrux(\.\w+)+(:\w+)?", node.value)
        ):
            yield node.value.split(":")[0], node.lineno


def test_no_code_imports_another_apps_code():
    assert len(list(CODE.rglob("*.py"))) > 100  # the scan looks at the code
    wrong = []
    for file in sorted(CODE.rglob("*.py")):
        name = file.relative_to(CODE).with_suffix("").as_posix()
        if name == "main":  # the old all-in-one start, in no image
            continue
        source = owner(name.replace("/", "."))
        for module, line in imported(ast.parse(file.read_text(encoding="utf-8")), name):
            target = owner(module) if module.startswith("omnikrux.") else None
            if target is None or target == source:
                continue
            # The hub's path tables (constants in omnikrux/hub/__init__.py) are copied where
            # needed, and shared code may reach into the hub only from inside a hub-only path.
            constant = re.fullmatch(r"omnikrux\.hub\.[A-Z_]+", module)
            if target == "hub" and (source is None or constant):
                continue
            wrong.append(f"{name}.py:{line} ({source or 'shared'}) imports {module}")
    assert wrong == []


# Addresses one app may name of another: each works without that app.
LINKS = {
    ("agents", "/api/assistant/"),  # the Agent terminal points at the Assistant's tools
    ("hub", "/api/agents/"),  # the hub unlocks the Agent terminal with the person's password
}


def test_no_app_names_another_apps_address():
    apps = [app for app in IMAGES if app != "hub"]  # every app talks to the hub
    wrong = []
    for file in sorted(CODE.rglob("*.py")):
        name = file.relative_to(CODE).with_suffix("").as_posix()
        source = owner(name.replace("/", "."))
        if source is None:
            continue
        for line, text in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
            for target in re.findall(rf"/api/({'|'.join(apps)})/", text):
                if target != source and (source, f"/api/{target}/") not in LINKS:
                    wrong.append(f"{name}.py:{line} ({source}) names /api/{target}/")
    assert wrong == []


BLOCK = """
import importlib, importlib.abc, sys

LEFT_OUT, WANTED = sys.argv[1].split(","), sys.argv[2].split(",")

class Missing(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if any(name == m or name.startswith(m + ".") for m in LEFT_OUT):
            raise ModuleNotFoundError("not in this image: " + name)

sys.meta_path.insert(0, Missing())
for name in WANTED:
    importlib.import_module(name)
"""


def module_of(path: str) -> str:
    return "omnikrux." + path.removesuffix(".py").replace("/", ".").removesuffix(".__init__")


@pytest.mark.parametrize("image", IMAGES)
def test_an_image_holds_all_its_app_imports(image):
    stage = DOCKERFILE.split(f"FROM python AS {image}\n", 1)[1].split("\nFROM ", 1)[0]
    left_out = [module_of(p) for p in re.findall(r"--exclude=(\S+)", stage)]
    assert left_out or image == "hub"
    # Files copied back into a left-out folder (the hub's path tables).
    back = [module_of(p) for p in re.findall(r"COPY backend/omnikrux/(\S+\.py) ", stage)]
    # The app's entry, every module of its own, and everything those name, lazy imports too.
    wanted = {f"omnikrux.{image}.__main__"} | set(back)
    for file in sorted(CODE.rglob("*.py")):
        name = file.relative_to(CODE).with_suffix("").as_posix()
        module = module_of(name)
        if owner(name.replace("/", ".")) != image or "migrations" in name or module in left_out:
            continue
        wanted.add(module)
        for named, _ in imported(ast.parse(file.read_text(encoding="utf-8")), name):
            parts = named.split(".")
            # `from a.b import c`: c is a module or a name in b.
            is_module = (BACKEND / Path(*parts)).is_dir() or (BACKEND / Path(*parts)).with_suffix(
                ".py"
            ).is_file()
            if parts[0] == "omnikrux":
                wanted.add(named if is_module else ".".join(parts[:-1]))
    # `omnikrux.hub` itself is there once its __init__ was copied back; its modules are not.
    blocked = [m for m in left_out if m not in back]
    blocked += [
        module_of(f.relative_to(CODE).as_posix())
        for folder in back
        for f in (CODE / folder.removeprefix("omnikrux.")).iterdir()
        if f.name not in ("__init__.py", "__pycache__") and (f.is_dir() or f.suffix == ".py")
    ]
    run = subprocess.run(
        [sys.executable, "-c", BLOCK, ",".join(blocked), ",".join(sorted(wanted))],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=BACKEND,
    )
    assert run.returncode == 0, run.stderr[-1500:]


KUBERNETES_PATHS = (
    "actions", "exec", "logs", "metrics", "portforward", "resources", "watch",
    "stream_sessions.py", "kube/source.py",
)  # fmt: skip


@pytest.mark.parametrize(
    "image", [i for i in IMAGES if i not in ("kubernetes", "monitoring", "agents")]
)
def test_an_image_without_kubernetes_leaves_its_code_out(image):
    stage = DOCKERFILE.split(f"FROM python AS {image}\n", 1)[1].split("\nFROM ", 1)[0]
    left_out = re.findall(r"--exclude=(\S+)", stage)
    assert [p for p in KUBERNETES_PATHS if p not in left_out] == []
