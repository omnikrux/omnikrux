"""The Compliance image leaves out other apps' code, so nothing it imports may need it."""

import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).parents[3]
BLOCK = """
import importlib.abc, sys

class Missing(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if any(name == m or name.startswith(m + ".") for m in sys.argv[1:]):
            raise ModuleNotFoundError("not in the compliance image: " + name)

sys.meta_path.insert(0, Missing())
import omnikrux.compliance.__main__
"""


def test_the_compliance_app_starts_without_what_its_image_leaves_out():
    text = (REPO / "Dockerfile").read_text(encoding="utf-8")
    stage = text.split("FROM python AS compliance", 1)[1].split("FROM ", 1)[0]
    left_out = [
        "omnikrux." + path.removesuffix(".py").replace("/", ".")
        for path in re.findall(r"--exclude=(\S+)", stage)
    ]
    assert "omnikrux.hub" in left_out
    run = subprocess.run(
        [sys.executable, "-c", BLOCK, *left_out],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert run.returncode == 0, run.stderr
