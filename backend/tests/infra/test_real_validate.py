"""The code OmniKrux writes for Azure, Google Cloud and Oracle Cloud, checked by `tofu validate`
with the real providers (the versions the code pins): every type Interactive mode writes, Write
the code's output from the recordings, and that code after every grade Fix and a field edit. No
cloud is reached: `validate` reads only the providers' schemas. Needs OpenTofu (OMNIKRUX_TOFU or
PATH), which fetches each provider once (OMNIKRUX_TOFU_CACHE keeps them between runs)."""

import asyncio
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from omnikrux.infra import code_edit, codegen, grade
from omnikrux.infra.codegen import imported
from omnikrux.infra.engine.tofu import run_env
from omnikrux.infra.models import Environment
from tests.infra import test_codify_azure, test_codify_gcp, test_codify_oci
from tests.infra.test_codegen import CLOUDS, everything
from tests.infra.test_environments import TOFU

pytestmark = pytest.mark.skipif(TOFU is None, reason="OpenTofu is not installed")

# Google types that take no labels: the grade never offers them the tag Fix (grade.NO_LABELS)
NO_LABELS = {"google_compute_firewall", "google_compute_network", "google_compute_subnetwork",
             "google_compute_ssl_certificate"}  # fmt: skip


def validate(files: dict[str, str], folder: Path) -> None:
    """`tofu init` (no backend) then `tofu validate`: fails with the providers' own words."""
    folder.mkdir(parents=True)
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    cache = Path(os.environ.get("OMNIKRUX_TOFU_CACHE") or folder.parent / "providers")
    cache.mkdir(parents=True, exist_ok=True)
    env = run_env(folder, cache)
    init = subprocess.run([TOFU, "init", "-backend=false", "-input=false", "-no-color"],
                          cwd=folder, env=env, capture_output=True, text=True, timeout=1200)  # fmt: skip
    assert init.returncode == 0, init.stdout + init.stderr
    checked = subprocess.run([TOFU, "validate", "-json", "-no-color"], cwd=folder, env=env,
                             capture_output=True, text=True, timeout=600)  # fmt: skip
    result = json.loads(checked.stdout)
    said = [f"{d.get('summary')}: {d.get('detail')} ({(d.get('range') or {}).get('filename')}:"
            f"{((d.get('range') or {}).get('start') or {}).get('line')})"
            for d in result.get("diagnostics", []) if d.get("severity") == "error"]  # fmt: skip
    assert result["valid"], "\n".join(said) + "\n\n" + "\n".join(files.values())


def fixed(code: dict[str, str]) -> dict[str, str]:
    """Every grade Fix the code's blocks can take, one after another, as the Fix button writes
    them; then an Interactive edit of each block's tags."""
    state = SimpleNamespace(service="shop", environment="prod")
    for block in [b for name, text in sorted(code.items()) for b in code_edit.blocks(name, text)]:
        for rule, fixes in grade.FIXES.items():
            fix = fixes.get(block.type, fixes.get("*"))
            if fix is None or (rule in ("no-service-tag", "no-env-tag") and block.type in NO_LABELS):
                continue
            try:
                code = fix(code, block.address, state)
            except ValueError:
                continue  # the grade offers no Fix for code that can't take it
    return code


async def environments(infra) -> list[dict[str, str]]:
    async with infra.app.state.sessionmaker() as session:
        return [e.code for e in await session.scalars(select(Environment)) if e.code]


@pytest.mark.parametrize("cloud", CLOUDS)
async def test_every_type_interactive_mode_writes_validates(cloud, tmp_path):
    files = codegen.render(everything(cloud))
    await asyncio.to_thread(validate, files, tmp_path / "written")
    await asyncio.to_thread(validate, fixed(files), tmp_path / "fixed")


async def test_google_write_the_code_and_its_fixes_validate(infra, tmp_path):
    g = test_codify_gcp
    fake = g.FakeTofu(g.CLOUD, g.GOOGLE, g.SCHEMA)  # as test_codify_gcp's fixture
    infra.app.state.codify.make_run = fake
    infra.hub.accounts = [{"id": "gcp1", "provider": "gcp", "name": "Shop", "scope": g.P}]
    infra.hub.lend["gcp1"] = {"token": "ya29.read-only"}
    await g.test_google_code_imports_plans_nothing_and_asks_about_the_secret(infra, fake, tmp_path)
    await checked(await environments(infra), fake.applied, tmp_path)


async def test_oracle_write_the_code_and_its_fixes_validate(infra, monkeypatch, tmp_path):
    o = test_codify_oci
    fake = o.FakeTofu(o.CLOUD, o.ORACLE, o.SCHEMA)
    infra.app.state.codify.make_run = fake
    infra.hub.accounts = [{"id": "oci1", "provider": "oci", "name": "Shop", "scope": o.TENANCY}]

    async def no_env(hub, accounts, folder):
        return {}

    monkeypatch.setattr("omnikrux.infra.codify.cloud_env", no_env)
    await o.test_oracle_code_imports_plans_nothing_and_asks_about_the_secrets(
        infra, fake, None, tmp_path
    )
    await checked(await environments(infra), fake.applied, tmp_path)


async def test_azure_write_the_code_and_its_fixes_validate(tmp_path):
    """Azure's code writer runs from the recording without the API (see test_codify_azure)."""
    text, variables = test_codify_azure.written()
    head = imported.providers("azure", "eastus", None)
    code = {"main.tf": f"{head}\n{text}",
            "variables.tf": "".join(f'variable "{v}" {{\n  type      = string\n  sensitive = true\n}}\n'
                                    for v in variables)}  # fmt: skip
    await checked([code], [], tmp_path)


async def checked(codes: list[dict[str, str]], applied: list[str], tmp_path) -> None:
    """Each environment's code as stored and after its fixes; each import run as it was sent."""
    assert codes
    for n, code in enumerate(codes):
        await asyncio.to_thread(validate, code, tmp_path / f"env{n}")
        await asyncio.to_thread(validate, fixed(code), tmp_path / f"env{n}-fixed")
    for n, text in enumerate(applied):  # with its import blocks
        await asyncio.to_thread(validate, {"main.tf": text}, tmp_path / f"import{n}")
