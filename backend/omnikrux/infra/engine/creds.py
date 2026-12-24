"""What one run needs to reach the clouds: the short-lived credentials the hub lends, set as
the environment the OpenTofu providers read. Nothing here is written to the database."""

import json
import os
from datetime import timedelta
from pathlib import Path

from omnikrux.cloud.http import CloudError
from omnikrux.cloud.types import OCI_OCID, OCI_REGION
from omnikrux.infra.engine.tofu import TofuFailed
from omnikrux.security.secrets import write_private

BIN = Path(__file__).parent / "bin"  # the `az` stand-in for Azure
# OCI's session token lives an hour (cloud/oci.py SESSION_MINUTES) and cannot be renewed; an
# apply may run 90 minutes, so one that fails past the hour (less a minute) says why.
OCI_SESSION = timedelta(minutes=59)
OCI_EXPIRED = (
    "The Oracle Cloud session token for this run lasts one hour and ran out before the apply "
    "finished. What was applied before that is kept in the state. Plan again to finish the rest."
)
NO_STATE_KEY = (
    "This environment keeps its state in an Oracle bucket. Add a Customer Secret Key to the "
    "Oracle account in Settings."
)
# shortcut: AWS_ACCESS_KEY_ID would be both the AWS login and the Oracle bucket's key, so an
# environment with both clouds keeps its state elsewhere; lift once the s3 backend takes the key
# another way than the environment or a file
AWS_AND_OCI = (
    "This environment uses AWS too, and its state can't be in an Oracle bucket then. Keep it in "
    "OmniKrux or in an AWS bucket."
)
OTHER_ACCOUNT = (
    "The login set for changes is not for the same cloud account as the one scans read with. "
    "Nothing was changed. Open Cloud settings and use the same login as scans."
)


def same_cloud(own: dict | None, other: dict | None) -> bool:
    """Both hub logins name one cloud account; an identity that cannot be read never matches."""
    if not own or not other or not own.get("scope"):
        return False
    return (own["provider"], own["scope"]) == (other["provider"], other.get("scope"))


async def cloud_env(
    hub, accounts: dict[str, str], folder: Path, place: dict | None = None
) -> dict[str, str]:
    """`accounts` maps account id to provider, one account per provider; `place` is where the
    state lives (None: OmniKrux)."""
    env: dict[str, str] = {}
    authorities: list[str | None] = []  # per on-premises login, the CA it trusts
    if place and place["kind"] == "oci":  # first: a missing key fails before any other login
        env |= await oci_state_env(hub, accounts)
    for account_id, provider in accounts.items():
        try:
            if provider == "oci":  # the API key stays in the hub: a session token for this run
                lent = await hub.session(account_id)
            else:
                hub.drop(account_id)  # fresh for this run, not what sync cached an hour ago
                lent = await hub.creds(account_id)
        except CloudError as exc:
            raise TofuFailed(exc.message, code=exc.code or "cloud_login") from None
        if provider == "proxmox":
            env |= {
                "PROXMOX_VE_ENDPOINT": lent["endpoint"],
                "PROXMOX_VE_API_TOKEN": lent["token"],
            }
            authorities.append(lent.get("ca_cert"))
        elif provider == "vsphere":
            env |= {
                "VSPHERE_SERVER": lent["endpoint"].removeprefix("https://"),
                "VSPHERE_USER": lent["username"],
                "VSPHERE_PASSWORD": lent["password"],
            }
            authorities.append(lent.get("ca_cert"))
        elif provider == "oci":
            env |= _oci(lent, folder)
        elif provider == "aws":
            env |= {
                "AWS_ACCESS_KEY_ID": lent["access_key_id"],
                "AWS_SECRET_ACCESS_KEY": lent["secret_access_key"],
            }
            if lent.get("session_token"):
                env["AWS_SESSION_TOKEN"] = lent["session_token"]
        elif provider == "hetzner":
            env["HCLOUD_TOKEN"] = lent["token"]
        elif provider == "digitalocean":
            env["DIGITALOCEAN_TOKEN"] = lent["token"]
            if lent.get("spaces_access_key"):
                env["SPACES_ACCESS_KEY_ID"] = lent["spaces_access_key"]
                env["SPACES_SECRET_ACCESS_KEY"] = lent["spaces_secret_key"]
        elif provider == "cloudflare":
            env["CLOUDFLARE_API_TOKEN"] = lent["token"]
            env["OMNIKRUX_CF_ACCOUNT"] = lent["account_id"]  # runs.SCOPE_ENV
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
    if any(authorities):
        env |= _trust(authorities, folder, alone=len(authorities) == len(accounts) and not place)
    return env


def login_secrets(env: dict[str, str], folder: Path) -> set[str]:
    """What signs a run in to its cloud, in its environment or its folder: never shown or kept."""
    named = ("SECRET", "TOKEN", "PASSWORD", "KEY")
    found = {
        value
        for name, value in env.items()
        if any(word in name for word in named) and not name.endswith("_KEY_ID")  # an identifier
    }
    if token := env.get("OMNIKRUX_AZ_TOKEN"):  # a file's path
        found |= {token, json.loads(Path(token).read_text()).get("token")}
    for file in (folder / ".oci" / "session_token", folder / ".oci" / "session_key.pem"):
        if file.is_file():  # by line, the way output is hidden
            found |= set(file.read_text().split("\n"))
    return {value for value in found if value}


def _trust(authorities: list[str | None], folder: Path, *, alone: bool) -> dict[str, str]:
    """The servers' CA certificates for the providers, which take them only from the process:
    the Proxmox and vSphere providers have no setting for one. `init` also trusts what the operator trusts
    (a corporate proxy, say). When every login of the run has its own CA, nothing else is
    trusted after `init` (tofu.py).

    shortcut: OpenTofu on Windows ignores SSL_CERT_FILE; OmniKrux ships as a Linux image."""
    operator = os.environ.get("SSL_CERT_FILE")
    theirs = [Path(operator).read_text()] if operator and Path(operator).is_file() else []
    ours = [pem for pem in authorities if pem]

    def bundle(name: str, pems: list[str]) -> str:
        path = folder / name
        write_private(path, ("\n".join(pem.strip() for pem in pems) + "\n").encode())
        return str(path)

    env = {"SSL_CERT_FILE": bundle("authorities.pem", theirs + ours)}
    if alone and all(authorities):
        env["OMNIKRUX_ONLY_CA"] = bundle("only-authorities.pem", ours)
    return env


async def oci_state_env(hub, accounts: dict[str, str]) -> dict[str, str]:
    """The Customer Secret Key of the run's Oracle login, as the s3 backend reads it from the
    environment: never written to a file or the backend block."""
    if "aws" in accounts.values():
        raise TofuFailed(AWS_AND_OCI, code="invalid")
    login = next((a for a, p in accounts.items() if p == "oci"), None)
    if login is None:
        raise TofuFailed(NO_STATE_KEY, code="no_state_key")
    try:
        key = await hub.state_key(login)
    except CloudError as exc:
        if exc.code in ("no_state_key", "unknown_account"):
            raise TofuFailed(NO_STATE_KEY, code="no_state_key") from None
        raise TofuFailed(exc.message, code=exc.code or "cloud_login") from None
    return {
        "AWS_ACCESS_KEY_ID": key["access_key_id"],
        "AWS_SECRET_ACCESS_KEY": key["secret_access_key"],
    }


def _oci(lent: dict, folder: Path) -> dict[str, str]:
    """The provider's `SecurityToken` login: a config profile, the token and its throwaway key
    in the run folder, which the provider reads as its home."""
    tenancy, region, fingerprint = lent["tenancy"], lent["region"], lent["fingerprint"]
    if not (
        OCI_OCID.fullmatch(tenancy)
        and OCI_REGION.fullmatch(region)
        and all(c in "0123456789abcdef:" for c in fingerprint)
        and lent["token"].isascii()
        and lent["token"].isprintable()
    ):  # each goes on a line of the config file
        raise TofuFailed("The hub sent an unreadable Oracle Cloud login.", code="cloud_login")
    home = folder / ".oci"
    home.mkdir(mode=0o700)
    key, token = home / "session_key.pem", home / "session_token"
    write_private(key, lent["private_key"].encode())
    write_private(token, lent["token"].encode())
    config = (
        f"[DEFAULT]\ntenancy={tenancy}\nregion={region}\nfingerprint={fingerprint}\n"
        f"key_file={key}\nsecurity_token_file={token}\n"
    )
    write_private(home / "config", config.encode())
    return {
        "TF_HOME_OVERRIDE": str(folder),  # the provider reads <home>/.oci/config
        "OCI_AUTH": "SecurityToken",
        "OCI_CONFIG_FILE_PROFILE": "DEFAULT",
        "OCI_REGION": region,
        # not read by the provider: the root compartment a new resource goes in (runs.SCOPE_ENV)
        "OMNIKRUX_OCI_TENANCY": tenancy,
    }
