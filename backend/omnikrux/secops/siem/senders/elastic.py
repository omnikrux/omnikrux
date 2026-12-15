"""Elastic bulk into a data stream (ECS names for the common fields): config {url, data_stream,
ca_pem?}, secret {api_key}."""

import json

from omnikrux.secops.siem.senders import Dest, SendError, jsonl, post


def ecs(e: dict) -> dict:
    kind = e["type"]
    doc = {"@timestamp": e["at"], "message": e.get("title") or e.get("action") or kind,
           "event": {"kind": "event", "category": ["configuration" if kind == "audit" else "vulnerability"],
                     "action": e.get("change") or e.get("action"), "dataset": f"omnikrux.{kind}"},
           "observer": {"vendor": "OmniKrux", "product": "Security" if kind == "finding" else "Hub"},
           "omnikrux": e}  # fmt: skip
    if e.get("severity"):
        doc["event"]["severity_name"] = e["severity"]
    return doc


async def send(dest: Dest, events: list[dict]) -> None:
    c = dest.config
    rows = [r for e in events for r in ({"create": {}}, ecs(e))]
    answer = await post(c["url"].rstrip("/") + f"/{c['data_stream']}/_bulk",
                        headers={"Authorization": f"ApiKey {dest.secret['api_key']}",
                                 "Content-Type": "application/x-ndjson"},
                        ca_pem=c.get("ca_pem"), part="Elastic", content=jsonl(rows))  # fmt: skip
    try:
        failed = json.loads(answer).get("errors")
    except ValueError:
        failed = False
    if failed:
        raise SendError(
            "Elastic did not accept some events (check the data stream name and the key's rights)."
        )
