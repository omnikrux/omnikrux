"""Log sources (S6c): what Wazuh could receive from the cloud accounts OmniKrux knows, whether it
does, and the steps to turn each on. OmniKrux never turns cloud logging on itself.

A source's state is read from Wazuh's own alerts of the last 24 hours, counted per source tag
(`aws.<kind>`, `azure`, `ms-graph`, `office365`, `gcp`, `github`). Two sources that share a tag
(Azure activity and Entra) show the same state: shortcut: split them when Wazuh gives each its
own field. WAF rows are not listed: shortcut: add one per web ACL when Cloud's inventory route
lists them."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta
from xml.sax.saxutils import escape

SILENT = timedelta(hours=24)
FILES = "/var/ossec/etc/omnikrux/"  # where the manager mounts a source's secret files
SECRET = "REPLACE_WITH_SECRET"

_AWS = {  # tag kind: (title, what to turn on, cost note, wodle bucket type)
    "cloudtrail": ("CloudTrail", "Create a trail that writes to an S3 bucket (CloudTrail, Trails, Create trail).", "CloudTrail's first trail of management events is free; S3 storage and extra trails are billed.", "cloudtrail"),
    "guardduty": ("GuardDuty", "Turn on GuardDuty and export findings to an S3 bucket (GuardDuty, Settings, Findings export options).", "GuardDuty bills per volume analysed after a 30 day trial.", "guardduty"),
    "vpcflow": ("VPC flow logs", "On each VPC, create a flow log that publishes to an S3 bucket.", "Flow logs bill for the data they publish and the S3 storage.", "vpcflow"),
    "securityhub": ("Security Hub", "Turn on Security Hub and send its findings to an S3 bucket through EventBridge and Firehose.", "Security Hub bills per check and per finding ingested.", "custom"),
}  # fmt: skip


def _aws_block(account: str, kind: str) -> str:
    return (f"<wodle name=\"aws-s3\">\n  <disabled>no</disabled>\n  <interval>10m</interval>\n"
            f"  <run_on_start>yes</run_on_start>\n  <skip_on_error>yes</skip_on_error>\n"
            f"  <bucket type=\"{_AWS[kind][3]}\">\n    <name>REPLACE_WITH_BUCKET_NAME</name>\n"
            f"    <aws_profile>omnikrux</aws_profile>\n"
            f"  </bucket>\n</wodle>\n")  # fmt: skip


def _aws(account: dict) -> list[dict]:
    aid = str(account["account_id"])
    out = []
    for kind, (title, turn_on, cost, _) in _AWS.items():
        out.append({
            "id": f"aws:{aid}:{kind}", "group": account["name"], "place": f"AWS {aid}",
            "name": title, "tag": f"aws.{kind}", "cloud_steps": [turn_on],
            "cost_note": cost,
            "login": ["Create an IAM user for Wazuh with the AWS managed policy AmazonS3ReadOnlyAccess on the log bucket only.",
                      "Create an access key for it and keep it for the Add to Wazuh step."],
            "block": _aws_block(aid, kind), "secret_names": ["aws_access_key_id", "aws_secret_access_key"],
            "files": lambda s: {"aws-credentials": "[omnikrux]\naws_access_key_id = {aws_access_key_id}\n"
                                "aws_secret_access_key = {aws_secret_access_key}\n".format_map(s)},
        })  # fmt: skip
    return out


def _azure(account: dict) -> list[dict]:
    aid, group = str(account["account_id"]), account["name"]
    auth = FILES + "azure-auth.txt"
    block = ("<wodle name=\"azure-logs\">\n  <disabled>no</disabled>\n  <interval>1d</interval>\n"
             "  <run_on_start>yes</run_on_start>\n  <log_analytics>\n"
             f"    <auth_path>{auth}</auth_path>\n    <tenantdomain>REPLACE_WITH_TENANT_DOMAIN</tenantdomain>\n"
             "    <request>\n      <tag>azure-activity</tag>\n      <query>AzureActivity</query>\n"
             "      <workspace>REPLACE_WITH_WORKSPACE_ID</workspace>\n      <time_offset>1d</time_offset>\n"
             "    </request>\n  </log_analytics>\n</wodle>\n")  # fmt: skip
    login = [
        "Register an application in Microsoft Entra ID and give it Log Analytics Reader on the workspace.",
        "Create a client secret for it and keep the application id and secret.",
    ]
    files = lambda s: {
        "azure-auth.txt": f"application_id = {s['application_id']}\napplication_key = {s['application_key']}\n"
    }
    base = {"group": group, "place": f"Azure {aid}", "login": login, "secret_names": ["application_id", "application_key"], "files": files}  # fmt: skip
    graph = ("<wodle name=\"ms-graph\">\n  <enabled>yes</enabled>\n  <only_future_events>yes</only_future_events>\n"
             "  <interval>5m</interval>\n  <version>v1.0</version>\n  <api_auth>\n"
             "    <client_id>REPLACE_WITH_CLIENT_ID</client_id>\n"
             f"    <tenant_id>REPLACE_WITH_TENANT_ID</tenant_id>\n    <secret_value>{SECRET}</secret_value>\n"
             "    <api_type>global</api_type>\n  </api_auth>\n  <resource>\n    <name>security</name>\n"
             "    <relationship>alerts_v2</relationship>\n  </resource>\n</wodle>\n")  # fmt: skip
    o365 = ("<office365>\n  <enabled>yes</enabled>\n  <interval>1m</interval>\n  <curl_max_size>1M</curl_max_size>\n"
            "  <only_future_events>yes</only_future_events>\n  <api_auth>\n    <tenant_id>REPLACE_WITH_TENANT_ID</tenant_id>\n"
            f"    <client_id>REPLACE_WITH_CLIENT_ID</client_id>\n    <client_secret>{SECRET}</client_secret>\n"
            "    <api_type>commercial</api_type>\n  </api_auth>\n  <subscriptions>\n    <subscription>Audit.AzureActiveDirectory</subscription>\n"
            "    <subscription>Audit.Exchange</subscription>\n  </subscriptions>\n</office365>\n")  # fmt: skip
    return [
        {**base, "id": f"azure:{aid}:activity", "name": "Activity and resource logs", "tag": "azure",
         "cloud_steps": ["Send the subscription's activity log and each resource's diagnostic settings to one Log Analytics workspace."],
         "cost_note": "Log Analytics bills per GB ingested and kept.", "block": block},
        {**base, "id": f"azure:{aid}:entra", "name": "Entra sign-ins", "tag": "azure",
         "cloud_steps": ["In Entra ID, Diagnostic settings, send SignInLogs and AuditLogs to the same Log Analytics workspace (needs Entra ID P1)."],
         "cost_note": "Needs an Entra ID P1 licence; the workspace bills per GB.", "block": block},
        {**base, "id": f"azure:{aid}:graph", "name": "Microsoft Graph (Defender and Intune)", "tag": "ms-graph",
         "cloud_steps": ["Give the application SecurityAlert.Read.All and DeviceManagementManagedDevices.Read.All (application permissions) and grant admin consent."],
         "cost_note": "Needs Defender and Intune licences to have anything to read.", "block": graph,
         "secret_names": ["client_secret"], "files": lambda s: {"ms-graph-secret": s["client_secret"]}},
        {**base, "id": f"azure:{aid}:o365", "name": "Office 365", "tag": "office365",
         "cloud_steps": ["Turn on audit logging in the Microsoft Purview compliance portal and give the application ActivityFeed.Read."],
         "cost_note": "Audit (Standard) comes with most Microsoft 365 plans.", "block": o365,
         "secret_names": ["client_secret"], "files": lambda s: {"office365-secret": s["client_secret"]}},
    ]  # fmt: skip


def _gcp(account: dict) -> list[dict]:
    aid = str(account["account_id"])
    block = ("<gcp-pubsub>\n  <pull_on_start>yes</pull_on_start>\n  <interval>1m</interval>\n"
             "  <project_id>REPLACE_WITH_PROJECT_ID</project_id>\n  <subscription_name>REPLACE_WITH_SUBSCRIPTION</subscription_name>\n"
             f"  <credentials_file>{FILES}gcp-credentials.json</credentials_file>\n</gcp-pubsub>\n")  # fmt: skip
    return [{
        "id": f"gcp:{aid}:audit", "group": account["name"], "place": f"GCP {aid}",
        "name": "Cloud Audit Logs", "tag": "gcp",
        "cloud_steps": ["Create a log sink for the audit logs to a Pub/Sub topic, and a pull subscription on it."],
        "cost_note": "Admin activity audit logs are free; Pub/Sub bills per GB delivered.",
        "login": ["Create a service account with Pub/Sub Subscriber on that subscription.", "Download a JSON key for it."],
        "block": block, "secret_names": ["credentials_json"], "files": lambda s: {"gcp-credentials.json": s["credentials_json"]},
    }]  # fmt: skip


def _github(conn: dict) -> dict:
    block = ("<github>\n  <enabled>yes</enabled>\n  <interval>1m</interval>\n  <time_delay>1m</time_delay>\n"
             "  <curl_max_size>1M</curl_max_size>\n  <only_future_events>yes</only_future_events>\n  <api_auth>\n"
             f"    <org_name>{escape(conn['name'])}</org_name>\n    <api_token>{SECRET}</api_token>\n  </api_auth>\n"
             "  <api_parameters>\n    <event_type>all</event_type>\n  </api_parameters>\n</github>\n")  # fmt: skip
    return {"id": f"github:{conn['id']}", "group": "GitHub", "place": conn["name"], "name": "GitHub audit log",
            "tag": "github", "cloud_steps": ["The audit log API needs a GitHub Enterprise Cloud organization."],
            "cost_note": "Needs GitHub Enterprise Cloud.",
            "login": ["Create a token with the read:audit_log scope, owned by an organization owner."],
            "block": block, "secret_names": ["api_token"], "files": lambda s: {"github-token": s["api_token"]}}  # fmt: skip


def catalog(accounts: list[dict], github: list[dict]) -> list[dict]:
    """The sources worth listing: cloud accounts as Cloud names them, and GitHub connections."""
    out: list[dict] = []
    for a in accounts:
        make = {"aws": _aws, "azure": _azure, "gcp": _gcp}.get(str(a.get("provider")))
        if make and a.get("account_id") is not None:
            out += make({**a, "name": str(a.get("name") or a["account_id"])})
    out += [_github(c) for c in github if c["kind"] == "github"]
    return out


def _file_name(source_id: str, name: str) -> str:
    """A Secret key: letters, digits, dot, dash, underscore, at most 60. Prefixed with the source,
    so two sources never share a file; a long id is replaced by a short hash."""
    head = re.sub(r"[^A-Za-z0-9._-]", "_", source_id).lstrip(".")
    out = f"{head}.{name}"
    return out if len(out) <= 60 else f"{hashlib.sha1(source_id.encode()).hexdigest()[:12]}.{name}"


def secret_files(source: dict, secrets: dict[str, str]) -> dict[str, str]:
    """The files a source's secrets go into; the names asked for must all be given."""
    missing = [n for n in source["secret_names"] if not secrets.get(n)]
    if missing:
        raise ValueError(", ".join(missing))
    return {_file_name(source["id"], n): t for n, t in source["files"](secrets).items()}


def with_state(defs: list[dict], counts: dict[str, dict], remembered: dict[str, str],
               configured: set[str], now: datetime) -> tuple[list[dict], dict[str, str]]:  # fmt: skip
    """Each source with its state: reporting (events in 24 hours), silent (reported before, none
    now), waiting (set up through OmniKrux, no event yet) or not_set_up. Returns the remembered
    last-event times too, updated."""
    remembered = dict(remembered)
    out = []
    for d in defs:
        got = counts.get(d["tag"]) or {}
        events = int(got.get("events") or 0)
        if events:
            remembered[d["id"]] = str(got.get("last_event") or now.isoformat())
        before = remembered.get(d["id"])
        state = ("reporting" if events else "silent" if before else
                 "waiting" if d["id"] in configured else "not_set_up")  # fmt: skip
        out.append({"id": d["id"], "group": d["group"], "place": d["place"], "name": d["name"],
                    "state": state, "last_event": before, "events_24h": events,
                    "cloud_steps": d["cloud_steps"], "cost_note": d["cost_note"], "login": d["login"],
                    "block": d["block"], "secret_names": d["secret_names"]})  # fmt: skip
    return out, remembered
