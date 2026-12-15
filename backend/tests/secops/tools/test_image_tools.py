import os
import shutil
import subprocess

import pytest

# Set OMNIKRUX_SECOPS_IMAGE to a built omnikrux-secops image to run this.
IMAGE = os.environ.get("OMNIKRUX_SECOPS_IMAGE")


@pytest.mark.skipif(
    not (IMAGE and shutil.which("docker")), reason="needs docker and OMNIKRUX_SECOPS_IMAGE"
)
@pytest.mark.parametrize(
    "argv", [["trivy", "--version"], ["cosign", "version"], ["kyverno", "version"]]
)
def test_image_has_tools(argv):
    r = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", argv[0], IMAGE, *argv[1:]],
        check=False,
        capture_output=True,
        timeout=120,
    )
    assert r.returncode == 0
