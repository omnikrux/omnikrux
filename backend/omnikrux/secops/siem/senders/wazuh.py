"""Wazuh: the events go to the Wazuh indexer, index omnikrux-events-YYYY.MM (Wazuh's syslog input
has no TLS). A linked Wazuh is written directly, an installed one through the Kubernetes app."""

import base64
from datetime import UTC, datetime

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.secops.siem.senders import (
    Dest,
    Rejected,
    SendError,
    bulk_check,
    doc_id,
    jsonl,
    post,
)


def index(e: dict) -> str:
    try:
        at = datetime.fromisoformat(e["at"]).astimezone(UTC)
    except (KeyError, ValueError):
        at = datetime.now(UTC)
    return f"omnikrux-events-{at:%Y.%m}"


async def send(dest: Dest, events: list[dict]) -> None:
    link, hub = dest.link, dest.hub
    if link is None or link["mode"] not in ("linked", "installed"):
        raise SendError("There is no Wazuh to send to. Link or install one first.")
    if link["mode"] == "installed":
        try:
            got = await hub.call("POST", "/internal/relay/kubernetes/wazuh/index",
                                 {"cluster_id": link["cluster_id"], "events": events,
                                  **({"target": link["target"]} if link.get("target") else {})})  # fmt: skip
        except (HubAnswered, HubUnreachable):
            raise SendError("The Kubernetes app could not write to the Wazuh indexer.") from None
        if got.get("errors"):
            n = (
                got["errors"]
                if isinstance(got["errors"], int) and not isinstance(got["errors"], bool)
                else None
            )
            raise Rejected("The Wazuh indexer refused some events.", n)
        return
    rows = [r for e in events for r in ({"create": {"_index": index(e), "_id": doc_id(e)}}, e)]
    auth = base64.b64encode(f"{link['indexer_user']}:{link['indexer_password']}".encode()).decode()
    answer = await post(link["indexer_url"].rstrip("/") + "/_bulk",
                        headers={"Authorization": f"Basic {auth}", "Content-Type": "application/x-ndjson"},
                        ca_pem=link.get("ca_pem"), part="Wazuh indexer", content=jsonl(rows))  # fmt: skip
    bulk_check(answer, "Wazuh indexer")
