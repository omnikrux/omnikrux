"""Microsoft Sentinel through the Logs Ingestion API: config {tenant_id, client_id, dce_url,
dcr_immutable_id, stream}, secret {client_secret}. The columns the table needs are TimeGenerated,
Type, Change, ItemId, CheckId, Area, Severity, Title, Place, Status, Url, Actor, Action, Target,
Outcome and Detail (text)."""

import json

from omnikrux.secops.siem.senders import Dest, SendError, post

LOGIN = "https://login.microsoftonline.com"  # replaced in tests
SCOPE = "https://monitor.azure.com//.default"


def row(e: dict) -> dict:
    s = lambda k: json.dumps(e[k]) if isinstance(e.get(k), (dict, list)) else e.get(k)
    return {"TimeGenerated": e["at"], "Type": e["type"], "Change": e.get("change"), "ItemId": str(e.get("id", "")),
            "CheckId": e.get("check_id"), "Area": e.get("area"), "Severity": e.get("severity"),
            "Title": e.get("title"), "Place": e.get("place"), "Status": e.get("status"), "Url": e.get("url"),
            "Actor": e.get("actor"), "Action": e.get("action"), "Target": s("target"),
            "Outcome": e.get("outcome"), "Detail": s("detail")}  # fmt: skip


async def send(dest: Dest, events: list[dict]) -> None:
    c = dest.config
    got = await post(f"{LOGIN}/{c['tenant_id']}/oauth2/v2.0/token", headers={}, part="Microsoft sign-in",
                     data={"grant_type": "client_credentials", "client_id": c["client_id"],
                           "client_secret": dest.secret["client_secret"], "scope": SCOPE})  # fmt: skip
    try:
        token = json.loads(got)["access_token"]
    except (ValueError, KeyError, TypeError):
        raise SendError("Microsoft sign-in gave an answer this can't read.") from None
    url = f"{c['dce_url'].rstrip('/')}/dataCollectionRules/{c['dcr_immutable_id']}/streams/{c['stream']}"
    await post(url + "?api-version=2023-01-01",
               headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
               part="Sentinel", content=json.dumps([row(e) for e in events]).encode())  # fmt: skip
