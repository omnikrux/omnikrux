"""What one run needs to reach the clouds: the short-lived credentials the hub lends, set as
the environment the OpenTofu providers read. Nothing here is written to the database."""

import json
import os
from pathlib import Path

from omnikrux.cloud.http import CloudError
from omnikrux.infra.engine.tofu import TofuFailed
from omnikrux.security.secrets import write_private

BIN = Path(__file__).parent / "bin"  # the `az` stand-in for Azure
NOT_YET = "Oracle Cloud changes come in a later step."
OTHER_ACCOUNT = (
    "The login set for changes is not for the same cloud account as the one scans read with. "
    "Nothing was changed. Open Cloud settings and use the same login as scans."
)


def same_cloud(own: dict | None, other: dict | None) -> bool:
    """Both hub logins name one cloud account; an identity that cannot be read never matches."""
    if not own or not other or not own.get("scope"):
        return False
    return (own["provider"], own["scope"]) == (other["provider"], other.get("scope"))


async def cloud_env(hub, accounts: dict[str, str], folder: Path) -> dict[str, str]:
    """`accounts` maps account id to provider, one account per provider."""
    env: dict[str, str] = {}
    for account_id, provider in accounts.items():
        if provider == "oci":  # its provider needs the API private key, which stays in the hub
            raise TofuFailed(NOT_YET, code="not_yet")
        try:
            hub.drop(account_id)  # fresh for this run, not what sync cached an hour ago
            lent = await hub.creds(account_id)
        except CloudError as exc:
            raise TofuFailed(exc.message, code=exc.code or "cloud_login") from None
        if provider == "aws":
            env |= {
                "AWS_ACCESS_KEY_ID": lent["access_key_id"],
                "AWS_SECRET_ACCESS_KEY": lent["secret_access_key"],
            }
            if lent.get("session_token"):
                env["AWS_SESSION_TOKEN"] = lent["session_token"]
        elif provider == "gcp":
            env["GOOGLE_OAUTH_ACCESS_TOKEN"] = lent["token"]
            if lent.get("project"):
                env["GOOGLE_PROJECT"] = lent["project"]
        elif provider == "azure":
            token_file = folder / "az-token.json"
            write_private(token_file, json.dumps(lent).encode())
            env |= {
                "ARM_SUBSCRIPTION_ID": lent["subscription_id"],
                "ARM_TENANT_ID": lent["tenant_id"],
                "ARM_USE_CLI": "true",
                "OMNIKRUX_AZ_TOKEN": str(token_file),
                "PATH": f"{BIN}{os.pathsep}{os.environ.get('PATH', '')}",
            }
    return env
