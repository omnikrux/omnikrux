"""The secops image leaves out `actions`, so the SIEM api must not import it."""

import subprocess
import sys


def test_siem_api_does_not_pull_in_the_actions_package():
    code = "import sys, omnikrux.secops.siem.api; sys.exit(1 if 'omnikrux.actions' in sys.modules else 0)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
