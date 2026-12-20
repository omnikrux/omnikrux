"""The environment every plan runs in limits which providers OpenTofu installs."""

from omnikrux.infra.codegen import aws
from omnikrux.infra.engine.tofu import ALLOWED_PROVIDERS, run_env


def test_run_env_limits_provider_installation(tmp_path):
    env = run_env(tmp_path, tmp_path / "cache")
    rc = tmp_path / "omnikrux.tofurc"
    assert env["TF_CLI_CONFIG_FILE"] == str(rc) and rc.suffix != ".tf"
    text = rc.read_text()
    assert f'"registry.opentofu.org/{aws.SOURCE}"' in text and "hashicorp/external" not in text
    assert all(f'"{p}"' in text for p in ALLOWED_PROVIDERS)
    assert len(ALLOWED_PROVIDERS) == 12
