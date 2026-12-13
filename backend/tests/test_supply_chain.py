"""No workflow runs on its own (they cost the maintainer's limited Actions minutes)."""

from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def test_every_workflow_is_manual_only():
    files = sorted(WORKFLOWS.glob("*.y*ml"))
    assert files
    for path in files:
        # YAML 1.1 reads the key `on` as True.
        triggers = yaml.safe_load(path.read_text(encoding="utf-8"))[True]
        assert set(triggers) == {"workflow_dispatch"}, path.name
