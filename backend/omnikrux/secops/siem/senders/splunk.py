"""Splunk HTTP Event Collector: config {url, index?, sourcetype, ca_pem?}, secret {token}."""

import json
from datetime import datetime

from omnikrux.secops.siem.senders import Dest, post


async def send(dest: Dest, events: list[dict]) -> None:
    c = dest.config
    body = []
    for e in events:
        row = {"time": datetime.fromisoformat(e["at"]).timestamp(), "source": "omnikrux",
               "sourcetype": c["sourcetype"], "event": e}  # fmt: skip
        if c.get("index"):
            row["index"] = c["index"]
        body.append(json.dumps(row))
    await post(c["url"].rstrip("/") + "/services/collector/event",
               headers={"Authorization": f"Splunk {dest.secret['token']}"}, ca_pem=c.get("ca_pem"),
               part="Splunk", content="\n".join(body).encode())  # fmt: skip
