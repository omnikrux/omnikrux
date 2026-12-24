"""What Security asks the owning apps to plan (S6c). Kubernetes plans the Wazuh install, the agent on
every node and the log source files; Cloud plans the agent on virtual machines. Security never holds
a cluster or cloud login: it forwards the request with the person's identity, so the app answers
only what that person may do, and the browser applies the plan in the owning app."""

from __future__ import annotations

import re
from typing import Any

from fastapi import Request

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.secops.router import fail
from omnikrux.security.identity import identity_of

WAZUH_VERSION = "4.14.11"
ADDRESS = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.:-]{0,251}[A-Za-z0-9])?")
GROUP = re.compile(r"[A-Za-z0-9._-]{1,64}")
OSES = ("linux-deb", "linux-rpm", "windows")
NO_ADDRESS = "Set the address agents use"
KUBE = "/internal/relay/kubernetes/wazuh/"
CLOUD = "/internal/relay/infra/"


def checked_address(address: str | None) -> str:
    if not address or not ADDRESS.fullmatch(address.strip()):
        raise fail(409, "no_agent_address", NO_ADDRESS)
    return address.strip()


def checked_group(group: str | None) -> str:
    group = (group or "default").strip()
    if not GROUP.fullmatch(group):
        raise fail(
            422,
            "bad_group",
            "The agent group can use letters, numbers, dots, dashes and underscores.",
        )
    return group


def install_command(os: str, address: str, group: str, password_set: bool) -> str:
    """The copy command: the Wazuh package for this system from packages.wazuh.com over HTTPS. The
    address and group were checked, so nothing in them reaches a shell. The enrollment password,
    when there is one, shows masked: the person pastes their own."""
    if os not in OSES:
        raise fail(422, "bad_os", "Choose linux-deb, linux-rpm or windows.")
    v = WAZUH_VERSION
    pw = " WAZUH_REGISTRATION_PASSWORD='<enrollment password>'" if password_set else ""
    env = f"WAZUH_MANAGER='{address}' WAZUH_AGENT_GROUP='{group}'{pw}"
    if os == "linux-deb":
        deb = f"wazuh-agent_{v}-1_amd64.deb"
        return (f"wget https://packages.wazuh.com/4.x/apt/pool/main/w/wazuh-agent/{deb} && "
                f"sudo {env} dpkg -i ./{deb} && sudo systemctl daemon-reload && "
                "sudo systemctl enable --now wazuh-agent")  # fmt: skip
    if os == "linux-rpm":
        rpm = f"wazuh-agent-{v}-1.x86_64.rpm"
        return (f"curl -o {rpm} https://packages.wazuh.com/4.x/yum/{rpm} && sudo {env} rpm -ihv {rpm} && "
                "sudo systemctl daemon-reload && sudo systemctl enable --now wazuh-agent")  # fmt: skip
    msi = f"wazuh-agent-{v}-1.msi"
    win = f"WAZUH_MANAGER='{address}' WAZUH_AGENT_GROUP='{group}'" + (
        " WAZUH_REGISTRATION_PASSWORD='<enrollment password>'" if password_set else "")  # fmt: skip
    return (f"Invoke-WebRequest -Uri https://packages.wazuh.com/4.x/windows/{msi} -OutFile $env:tmp\\{msi}; "
            f"msiexec.exe /i $env:tmp\\{msi} /q {win}; NET START WazuhSvc")  # fmt: skip


async def forward(
    request: Request, path: str, body: dict | None = None, method: str = "POST"
) -> Any:
    """Ask the owning app, for this person. Its refusals come back in its own plain words."""
    try:
        return await request.app.state.hub.call(method, path, body, person=identity_of(request))
    except HubUnreachable:
        raise fail(
            502, "app_unreachable", "The app that plans this could not be reached."
        ) from None
    except HubAnswered as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        if detail.get("code") == "app_not_installed":
            app = "Cloud" if path.startswith(CLOUD) else "Kubernetes"
            raise fail(
                409, "app_not_installed", f"The {app} app is not installed."
            ) from None
        status = exc.status if 400 <= exc.status < 500 else 502
        raise fail(status, str(detail.get("code") or "app_refused"),
                   str(detail.get("message") or "The app refused the request.")[:300]) from None  # fmt: skip
