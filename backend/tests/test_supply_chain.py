"""No workflow runs on a push or a schedule; only publish.yml also starts on a release (X198)."""

from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def test_every_workflow_is_manual_only():
    files = sorted(WORKFLOWS.glob("*.y*ml"))
    assert files
    for path in files:
        # YAML 1.1 reads the key `on` as True.
        triggers = yaml.safe_load(path.read_text(encoding="utf-8"))[True]
        want = (
            {"release", "workflow_dispatch"}
            if path.name == "publish.yml"
            else {"workflow_dispatch"}
        )
        assert set(triggers) == want, path.name
