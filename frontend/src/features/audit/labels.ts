import type { AuditRecord, StatusClass } from "../../api/types";

/** What each action reads as in the log, in the order the Action filter offers them. */
export const ACTION_LABELS: readonly (readonly [action: string, label: string])[] = [
  ["scale", "Scaled"],
  ["restart", "Restarted"],
  ["rollback", "Rolled back"],
  ["edit", "Edited"],
  ["create", "Created"],
  ["install", "Installed"],
  ["uninstall", "Uninstalled"],
  ["delete", "Deleted"],
  ["change_request", "Asked for approval"],
  ["change_review", "Decided on a change request"],
  ["evict", "Requested an eviction"],
  ["suspend", "Suspended"],
  ["resume", "Resumed"],
  ["run_now", "Started a run of"],
  ["argo_refresh", "Refreshed"],
  ["argo_sync", "Asked Argo CD to sync"],
  ["flux_reconcile", "Asked Flux to reconcile"],
  ["cordon", "Cordoned"],
  ["uncordon", "Uncordoned"],
  ["drain", "Drained"],
  ["wazuh_install", "Installed Wazuh"],
  ["wazuh_agents", "Installed the Wazuh agent on nodes"],
  ["wazuh_config", "Changed the Wazuh config"],
  ["wazuh_credentials", "Read the logins of a Wazuh"],
  ["falco_install", "Installed Falco"],
  ["shell", "Opened a shell"],
  ["debug_container", "Started a debug container"],
  ["node_shell", "Started a node shell"],
  ["port_forward", "Port-forwarded"],
  ["secret_reveal", "Revealed a secret key"],
  ["cluster_add", "Added a cluster"],
  ["cluster_remove", "Removed a cluster"],
  ["cluster_dismiss", "Hid a found cluster"],
  ["cluster_environment", "Set a cluster's environment"],
  ["cluster_read_only", "Changed read only on"],
  ["cluster_unlock", "Unlocked"],
  ["cloud_account_add", "Connected a cloud account"],
  ["cloud_account_remove", "Removed a cloud account"],
  ["cloud_account_edit", "Edited a cloud account"],
  ["cloud_account_keys", "Replaced the keys of a cloud account"],
  ["source_add", "Added a source"],
  ["source_change", "Changed a source"],
  ["source_remove", "Removed a source"],
  ["project_add", "Added a project"],
  ["project_change", "Changed a project"],
  ["project_remove", "Removed a project"],
  ["group_add", "Added a group"],
  ["group_change", "Changed a group"],
  ["group_remove", "Removed a group"],
  ["dashboard_add", "Added a dashboard"],
  ["dashboard_save", "Saved a dashboard"],
  ["dashboard_remove", "Removed a dashboard"],
  ["dashboard_restore", "Restored a dashboard version"],
  ["dashboard_import", "Imported a dashboard"],
  ["dashboard_update", "Updated a dashboard from its source"],
  ["monitoring_export", "Exported from Monitoring"],
  ["grafana_add", "Connected a Grafana"],
  ["grafana_change", "Changed a Grafana connection"],
  ["grafana_remove", "Removed a Grafana connection"],
  ["alert_rule_add", "Added an alert rule"],
  ["alert_rule_change", "Changed an alert rule"],
  ["alert_rule_remove", "Removed an alert rule"],
  ["contact_point_add", "Added a contact point"],
  ["contact_point_change", "Changed a contact point"],
  ["contact_point_remove", "Removed a contact point"],
  ["contact_point_test", "Sent a test message"],
  ["silence_add", "Added a silence"],
  ["silence_remove", "Expired a silence"],
  ["incident_open", "Opened an incident"],
  ["incident_take", "Took an incident"],
  ["incident_note", "Added a note to an incident"],
  ["incident_severity", "Changed how bad an incident is"],
  ["incident_close", "Closed an incident"],
  ["incident_settings", "Changed the incident settings"],
  ["incident_status_page", "Changed what an incident says on the status page"],
  ["status_page", "Changed the public status page"],
  ["check_add", "Added a website check"],
  ["check_change", "Changed a website check"],
  ["check_remove", "Removed a website check"],
  ["check_report", "Changed the monthly uptime mail"],
  ["check_import", "Imported website checks"],
  ["server_add", "Added a server"],
  ["server_change", "Changed a server"],
  ["server_remove", "Removed a server"],
  ["server_key", "Made a new key for a server"],
  ["loki_rule_write", "Wrote a Loki rule"],
  ["loki_rule_remove", "Removed a Loki rule"],
  ["mail_send", "Sent mail"],
  ["mail_schedule", "Scheduled mail to send later"],
  ["mail_schedule_change", "Changed the time of a scheduled mail"],
  ["mail_schedule_discard", "Discarded a scheduled mail"],
  ["signature_change", "Changed a mail signature"],
  ["mail_sender_change", "Changed the addresses a mailbox can send from"],
  ["mail_claim", "Took a mail conversation (I have this)"],
  ["mail_claim_takeover", "Took over a mail conversation from someone"],
  ["mail_claim_release", "Removed a name from a mail conversation (gave it back)"],
  ["mail_trash", "Moved mail to Trash"],
  ["mail_delete", "Deleted mail for good"],
  ["mail_folder_add", "Created a mail folder"],
  ["mail_folder_change", "Renamed a mail folder"],
  ["mail_folder_remove", "Deleted a mail folder"],
  ["invite_answer", "Answered an invitation"],
  ["template_add", "Added a reply template"],
  ["template_change", "Changed a reply template"],
  ["template_remove", "Removed a reply template"],
  ["calendar_event_add", "Added an event"],
  ["calendar_event_change", "Changed an event"],
  ["calendar_event_remove", "Removed an event"],
  ["calendar_task_add", "Added a task"],
  ["calendar_task_change", "Changed a task"],
  ["calendar_task_move", "Moved a task"],
  ["calendar_task_remove", "Removed a task"],
  ["calendar_note_save", "Saved note"],
  ["calendar_reminder_set", "Set reminder"],
  ["calendar_key_date_add", "Added a key date"],
  ["calendar_key_date_change", "Changed a key date"],
  ["calendar_key_date_remove", "Removed a key date"],
  ["calendar_key_date_sync", "Updated the certificate dates Monitoring keeps"],
  ["calendar_checklist_add", "Added a checklist"],
  ["calendar_checklist_change", "Changed a checklist"],
  ["calendar_checklist_remove", "Removed a checklist"],
  ["calendar_window_add", "Added a window"],
  ["calendar_window_change", "Changed a window"],
  ["calendar_window_remove", "Removed a window"],
  ["calendar_oncall_set", "Changed the on-call rota"],
  ["calendar_oncall_remove", "Removed an on-call shift"],
  ["calendar_person_add", "Added an on-call person"],
  ["calendar_person_change", "Changed an on-call person"],
  ["calendar_person_remove", "Removed an on-call person"],
  ["calendar_pto_add", "Added days off"],
  ["calendar_pto_change", "Changed days off"],
  ["calendar_pto_remove", "Removed days off"],
  ["calendar_zone_set", "Set time zone"],
  ["calendar_invite_calendar_set", "Chose the calendar for email invites"],
  ["calendar_link_add", "Made a link without sign-in"],
  ["calendar_link_remove", "Removed a link without sign-in"],
  ["account_connect", "Connected a mail or calendar account"],
  ["account_reconnect", "Signed in to an account again"],
  ["account_rename", "Renamed an account"],
  ["account_remove", "Removed an account"],
  ["channel_add", "Added a notification channel"],
  ["channel_change", "Changed a notification channel"],
  ["channel_remove", "Removed a notification channel"],
  ["channel_default", "Set the default notification channel"],
  ["notify_send", "Sent a notification"],
  ["address_change", "Changed the public address"],
  ["alive_change", "Changed the alive call"],
  ["open_links_change", "Changed links without sign-in"],
  ["oauth_client_change", "Changed a sign-in app registration"],
  ["audit_chain_start", "Started the audit chain"],
  ["audit_export", "Exported the audit log"],
  ["audit_keep_change", "Changed how long the audit log keeps records"],
  ["audit_prune", "Deleted old audit records"],
  ["sign_in", "Sign-in"],
  ["setup_claim", "Set up OmniKrux"],
  ["break_glass_reset", "Reset the local administrator account"],
  ["grant_add", "Granted a role"],
  ["grant_remove", "Removed a role"],
  ["token_create", "Made a service token"],
  ["token_revoke", "Revoked a service token"],
  ["token_asks_change", "Changed when an agent asks before applying"],
  ["sso_change", "Changed single sign-on"],
  ["directory_change", "Changed the directory read"],
  ["directory_read", "Read the sign-in directory"],
  ["session_settings_change", "Changed session timeouts"],
  ["backup", "Backed up OmniKrux's data"],
  ["backup_plan_change", "Changed the backup plan"],
  ["restore", "Restored OmniKrux's data"],
  ["restore_test", "Ran a restore test"],
  ["key_export", "Exported a secret key"],
  ["sessions_end", "Ended a person's sessions"],
  ["person_remove", "Removed a person"],
  ["totp_enrol", "Added an authenticator"],
  ["totp_replace", "Replaced an authenticator"],
  ["password_change", "Changed a password"],
  ["invite_create", "Invited a person"],
  ["invite_revoke", "Cancelled an invite"],
  ["invite_accept", "Joined from an invite"],
  ["sign_in_reset", "Reset a person's sign-in"],
  ["compliance_on", "Turned compliance mode on"],
  ["compliance_off", "Turned compliance mode off"],
  ["infra_environment_add", "Added a cloud environment"],
  ["infra_environment_change", "Changed a cloud environment"],
  ["infra_environment_remove", "Removed a cloud environment"],
  ["infra_protect", "Changed a cloud environment's protection"],
  ["infra_template_save", "Saved a cloud template"],
  ["infra_template_remove", "Deleted a cloud template"],
  ["infra_plan", "Planned a cloud change"],
  ["infra_apply", "Applied a cloud change"],
  ["infra_cancel", "Cancelled a cloud change"],
  ["infra_adopt", "Adopted cloud resources"],
  ["infra_snapshot_remove", "Removed a final snapshot"],
  ["infra_snapshot_keep", "Kept a final snapshot"],
  ["infra_finding_dismiss", "Dismissed a grade finding"],
  ["infra_finding_reopen", "Reopened a grade finding"],
  ["infra_finding_expire", "Reopened a grade finding, the date passed"],
  ["infra_logins_set", "Set a cloud write login"],
  ["infra_repo_set", "Connected a cloud Git repo"],
  ["infra_repo_remove", "Disconnected a cloud Git repo"],
  ["infra_repo_test", "Tested a cloud Git repo"],
  ["infra_git_commit", "Committed cloud code to Git"],
  ["infra_spend_source_set", "Set the AWS spend source"],
  ["infra_spend_source_remove", "Removed the AWS spend source"],
  ["infra_spend_limit_set", "Set a cloud spending limit"],
  ["infra_spend_limit_remove", "Removed a cloud spending limit"],
  ["infra_git_pull", "Pulled pushed cloud code from Git"],
  ["infra_state_move", "Moved a cloud state"],
  ["infra_agent_install", "Installed the Wazuh agent on VMs"],
  ["infra_codify", "Started writing cloud code"],
  ["infra_codify_cancel", "Cancelled writing cloud code"],
  ["infra_codify_answer", "Answered a cloud code question"],
  ["infra_codify_change", "Changed an answer to a cloud code question"],
  ["infra_secret_add", "Added a cloud secret by hand"],
  ["infra_import", "Imported into state, nothing changed in the cloud"],
  ["compliance_scan", "Ran the compliance scan"],
  ["compliance_task_add", "Made a compliance task"],
  ["compliance_attest", "Attested a compliance check"],
  ["compliance_exception_add", "Accepted a compliance risk"],
  ["compliance_exception_end", "Ended an accepted compliance risk"],
  ["compliance_record_save", "Saved a compliance record"],
  ["compliance_record_delete", "Deleted a compliance record"],
  ["compliance_policy_save", "Saved a policy draft"],
  ["compliance_policy_publish", "Published a policy"],
  ["compliance_accept", "Accepted a policy or training"],
  ["compliance_evidence_add", "Uploaded evidence"],
  ["compliance_evidence_download", "Downloaded evidence"],
  ["compliance_evidence_delete", "Deleted evidence"],
  ["compliance_task_remind", "Asked a task owner"],
  ["compliance_task_edit", "Changed a task"],
  ["compliance_export", "Exported compliance evidence"],
  ["compliance_access_link", "Linked an access identity"],
  ["compliance_access_unlink", "Undid an access identity link"],
  ["compliance_access_prefix", "Set a cluster's sign-in prefix"],
  ["compliance_review_start", "Started an access review"],
  ["compliance_review_decide", "Decided an access review item"],
  ["compliance_review_cancel", "Cancelled an access review"],
  ["compliance_framework_add", "Added an own compliance framework"],
  ["compliance_framework_change", "Changed what meets a framework item"],
  ["compliance_framework_remove", "Removed an own compliance framework"],
  ["secops_connection_add", "Connected a code platform"],
  ["secops_connection_change", "Changed a code platform connection"],
  ["secops_connection_remove", "Removed a code platform connection"],
  ["secops_owner_set", "Set a finding's owner"],
  ["secops_accept", "Accepted a security finding"],
  ["secops_accept_end", "Ended an accepted security finding"],
  ["secops_check_off", "Turned a security check off"],
  ["secops_check_on", "Turned a security check back on"],
  ["secops_fix_open", "Opened a fix PR"],
  ["secops_detection_state", "Marked a detection"],
  ["secops_detection_rule_change", "Changed a detection rule"],
  ["secops_falco_plan", "Planned a Falco install"],
  ["secops_registry_add", "Added a container registry"],
  ["secops_registry_change", "Changed a container registry"],
  ["secops_registry_remove", "Removed a container registry"],
  ["secops_signing_change", "Changed image signing"],
  ["secops_kyverno_turn_on", "Turned Kyverno on"],
  ["secops_exposure_public", "Made a service public"],
  ["secops_exposure_public_undo", "Took a service off the public internet"],
  ["secops_siem_link", "Linked a SIEM"],
  ["secops_siem_unlink", "Unlinked a SIEM"],
  ["secops_siem_test", "Tested a SIEM link"],
  ["secops_siem_install", "Installed a SIEM"],
  ["secops_siem_agents", "Installed SIEM agents"],
  ["secops_siem_source", "Changed what a SIEM reads"],
  ["secops_siem_destination_add", "Added a SIEM destination"],
  ["secops_siem_destination_change", "Changed a SIEM destination"],
  ["secops_siem_destination_remove", "Removed a SIEM destination"],
  ["secops_siem_destination_test", "Tested a SIEM destination"],
  ["assistant_provider_add", "Added an OmniKrux assistant model provider"],
  ["assistant_provider_change", "Changed an OmniKrux assistant model provider"],
  ["assistant_provider_remove", "Removed an OmniKrux assistant model provider"],
  ["assistant_consent_change", "Changed the OmniKrux assistant's consent"],
  ["assistant_price_change", "Changed a model's price in the OmniKrux assistant"],
  ["assistant_setting_change", "Changed an OmniKrux assistant setting"],
  ["assistant_connection_change", "Changed an OmniKrux assistant connection"],
  ["agents_unlock", "Unlocked the agent terminal"],
  ["agents_claim", "Set up the agent terminal"],
  ["agents_take_over", "Took over the agent terminal"],
  ["agents_install", "Installed an agent"],
  ["agents_session", "Opened an agent terminal session"],
  ["agents_connect", "Connected an agent to OmniKrux"],
  ["agents_program_add", "Added a program to the agent terminal"],
  ["agents_program_change", "Changed a program of the agent terminal"],
  ["agents_program_remove", "Removed a program from the agent terminal"],
  ["app_remove", "Removed an app"],
];

const BY_ACTION = new Map(ACTION_LABELS);

/** The Action filter's groups: each runs from its first action to the next group's, in the order above. */
const GROUP_STARTS: Record<string, string> = {
  scale: "Kubernetes", cloud_account_add: "Cloud accounts", source_add: "Monitoring", mail_send: "Email",
  calendar_event_add: "Calendar", account_connect: "Console", sign_in: "Sign-in", infra_environment_add: "Cloud",
  compliance_scan: "Compliance", secops_connection_add: "Security", assistant_provider_add: "OmniKrux assistant",
};
export const ACTION_GROUPS = ACTION_LABELS.reduce<{ label: string; actions: (typeof ACTION_LABELS)[number][] }[]>((groups, entry) => {
  if (Object.hasOwn(GROUP_STARTS, entry[0])) groups.push({ label: GROUP_STARTS[entry[0]], actions: [] });
  groups.at(-1)!.actions.push(entry);
  return groups;
}, []);

/** Sentence-case words for an action; one this console doesn't know reads as its own name. */
export function actionLabel(action: string): string {
  const known = BY_ACTION.get(action);
  if (known !== undefined) return known;
  const words = action.replace(/_/g, " ").trim();
  return words === "" ? "Unknown action" : words[0].toUpperCase() + words.slice(1);
}

/** A record's action in words: Monitoring's removal of an already expired silence shares its
 * action with expiring one, and says what it did (its details say so). */
export function recordActionLabel(r: Pick<AuditRecord, "app" | "action" | "details">): string {
  if (r.app === "monitoring" && r.action === "silence_remove" && r.details?.removed_expired === true) return "Removed an expired silence";
  if (r.action === "cloud_account_edit") {
    const fields = ["name", "regions"].filter((f) => r.details && f in r.details);
    if (fields.length) return `Edited a cloud account (${fields.join(", ")})`;
  }
  if (r.action === "cluster_read_only" && typeof r.details?.on === "boolean") return `Turned ${r.details.on ? "on" : "off"} read only for`;
  return actionLabel(r.action);
}

/** What Monitoring's records act on, in words (the record's kind key is the object in the singular). */
export const MONITORING_KINDS: Record<string, string> = {
  source: "Source", project: "Project", group: "Group", dashboard: "Dashboard", alert_rule: "Alert rule",
  contact_point: "Contact point", silence: "Silence", incident: "Incident", status_page: "Status page", check: "Website check", loki_rule: "Loki rule", grafana: "Grafana connection",
};

/** The kind key as one thing: "deployments.apps" -> "deployment". */
export function kindWord(key: string): string {
  const base = key.split(".")[0];
  if (base.endsWith("ies")) return `${base.slice(0, -3)}y`;
  if (base.endsWith("sses")) return base.slice(0, -2);
  return base.endsWith("s") ? base.slice(0, -1) : base;
}

/**
 * What the row acted on. A node shell is a pod of the audit (its kind is `pods`), but the thing
 * that was opened is the node, which the record keeps in its details.
 */
export function whatOf(r: Pick<AuditRecord, "app" | "action" | "kind" | "name" | "details">): { kind: string | null; name: string } {
  if (r.kind === "cloud-account") return { kind: "Cloud account", name: r.name ?? "" };
  if (r.action === "node_shell") {
    const node = r.details?.node;
    if (typeof node === "string" && node !== "") return { kind: null, name: `Node ${node}` };
  }
  if (r.app === "monitoring") {
    // Own keys only: a kind such as "constructor" never reads an inherited property.
    const own = (key: string) => (Object.hasOwn(MONITORING_KINDS, key) ? MONITORING_KINDS[key] : undefined);
    const word = own(r.kind) ?? own(kindWord(r.kind));
    if (word !== undefined) return { kind: word, name: r.name ?? "" };
  }
  const word = kindWord(r.kind);
  if (r.app === "infra") return { kind: word === "codify" ? "Code" : word.charAt(0).toUpperCase() + word.slice(1), name: r.name ?? "" };
  return { kind: word, name: r.name ?? "" };
}

/** What a record without a diff says about itself in words, or null when it says nothing. */
export function changeOf(r: Pick<AuditRecord, "app" | "action" | "details">): string | null {
  if (r.action === "cluster_unlock" && typeof r.details?.reason === "string") return `Reason: ${r.details.reason}`;
  if (r.app === "infra") {
    const counts = (r.details?.changes ?? {}) as Record<string, number>;
    const said = Object.entries({ create: "to add", update: "to change", replace: "to replace", delete: "to destroy", import: "to import" })
      .flatMap(([action, words]) => (counts[action] ? [`${counts[action]} ${words}`] : []));
    return said.length ? `The plan: ${said.join(", ")}.` : null;
  }
  if (r.app !== "monitoring") return null;
  const { change, handed_to: handedTo } = r.details ?? {};
  if (typeof change === "string" && change !== "") return change;
  if (typeof handedTo === "string" && handedTo !== "") return `Its imported dashboards were handed to ${handedTo}.`;
  return null;
}

/**
 * How it ended. `ended` (a shell or port-forward that was closed) reads as done, like a success;
 * `started` and `unknown` are the open ring: nothing says it worked.
 */
export function outcomeOf(outcome: string, message?: string | null): { label: string; cls: StatusClass } {
  // An apply cancelled in its wait ends without having run.
  if (outcome === "ended" && message === "Cancelled before it started.") return { label: "Cancelled", cls: "done" };
  switch (outcome) {
    case "succeeded":
      return { label: "Succeeded", cls: "ok" };
    case "ended":
      return { label: "Ended", cls: "ok" };
    case "failed":
      return { label: "Failed", cls: "bad" };
    case "started":
      return { label: "Started", cls: "warn" };
    default:
      return { label: "Unknown", cls: "warn" };
  }
}

/** The message column: the server's words, or a plain line where a record has none. */
export function messageOf(r: Pick<AuditRecord, "message" | "outcome">): string {
  if (r.message) return r.message;
  if (r.outcome === "started") return "Still in progress.";
  if (r.outcome === "unknown") return "It isn't known how this ended.";
  return "";
}

export type DiffKind = "add" | "remove" | "meta" | "context";

/**
 * A diff line's kind. The server's diff is a unified diff whose file lines are always the first
 * two (`--- before`, `+++ after`), so only those and the `@@` hunk lines are headers: a removed
 * line whose own text starts with `--` is still a removed line.
 */
export function diffKind(line: string, index: number): DiffKind {
  if ((index === 0 && line.startsWith("--- ")) || (index === 1 && line.startsWith("+++ ")) || line.startsWith("@@")) return "meta";
  if (line.startsWith("+")) return "add";
  if (line.startsWith("-")) return "remove";
  return "context";
}

/** Plain words for the days a retention setting keeps records (0 is for ever). */
const keepWords = (d: unknown) => (d === 0 ? "for ever" : `${String(d)} days`);

/** The first word of a label (past tense) and what "could not ..." takes in its place. */
export const VERBS: Record<string, string> = {
  Hid: "hide",
  "Rolled back": "roll back", "Backed up": "back up", "Signed in": "sign in", "Joined from an invite": "join from an invite", "Port-forwarded": "port-forward", "Ran": "run", "Wrote": "write", "Made": "make", "Read": "read", "Sent": "send",
  "Undid": "undo", "Took": "take", "Chose": "choose", "Kept": "keep", "Set": "set", "Reset": "reset", "Deleted": "delete", "Saved": "save", "Created": "create", "Moved": "move",
  "Scaled": "scale", "Restarted": "restart", "Refreshed": "refresh", "Edited": "edit", "Installed": "install", "Uninstalled": "uninstall", "Asked": "ask", "Decided": "decide", "Requested": "request", "Suspended": "suspend",
  "Resumed": "resume", "Cordoned": "cordon", "Uncordoned": "uncordon", "Drained": "drain", "Changed": "change", "Opened": "open", "Started": "start", "Revealed": "reveal", "Added": "add",
  "Removed": "remove", "Connected": "connect", "Replaced": "replace", "Restored": "restore", "Imported": "import", "Updated": "update", "Exported": "export", "Renamed": "rename", "Answered": "answer",
  "Granted": "grant", "Revoked": "revoke", "Ended": "end", "Invited": "invite", "Cancelled": "cancel", "Joined": "join", "Turned": "turn", "Planned": "plan", "Applied": "apply", "Adopted": "adopt",
  "Dismissed": "dismiss", "Reopened": "reopen", "Committed": "commit", "Disconnected": "disconnect", "Tested": "test", "Pulled": "pull", "Linked": "link", "Unlinked": "unlink", "Uploaded": "upload",
  "Downloaded": "download", "Attested": "attest", "Accepted": "accept", "Published": "publish", "Marked": "mark", "Expired": "expire", "Signed": "sign", "Scheduled": "schedule", "Discarded": "discard", "Unlocked": "unlock", "Closed": "close",
};

/** The same sentence when the action failed ("Could not remove ...") or its end is not known ("Tried to remove ..."). */
export function untold(sentence: string, outcome: string | undefined): string {
  if (outcome !== "failed" && outcome !== "unknown") return sentence;
  const key = Object.keys(VERBS).filter(k => sentence === k || /^[ :]$/.test(sentence[k.length] ?? "") && sentence.startsWith(k)).sort((a, b) => b.length - a.length)[0];
  if (!key) return sentence;
  return `${outcome === "failed" ? "Could not" : "Tried to"} ${VERBS[key]}${sentence.slice(key.length)}`;
}

// The name goes after a colon where the label ends in a thing that is not the named one ("Set a cluster's environment: prod").
const COLON_END = /('s [\w -]+|shell|public|internet|off|on|again|sessions|prefix|reads|source|Monitoring)$/;
// The object is an id nobody reads; it stays in the raw record.
const NO_NAME = new Set(["compliance_scan"]);
const settingWords = (names: string) => {
  const list = names.split(",").map(n => n.trim().replace(/_/g, " ")).filter(Boolean);
  return list.length > 1 ? `${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}` : list[0] ?? "";
};

/** The row's one sentence: the action in words with the object's name in it. */
export function sentenceOf(r: Pick<AuditRecord, "app" | "action" | "kind" | "name" | "details"> & { actor?: string; outcome?: string }): string {
  const outcome = r.outcome?.toLowerCase();
  const text = told(r);
  // "NAME signed in" starts with the name, so the verb lookup cannot find it.
  const m = outcome === "failed" || outcome === "unknown" ? /^(.+) (signed in|joined from an invite)$/.exec(text) : null;
  if (m) return `${m[1]} ${outcome === "failed" ? "could not" : "may not have"} ${m[2] === "signed in" ? "sign in" : "join from an invite"}`;
  return untold(text, outcome);
}

function told(r: Pick<AuditRecord, "app" | "action" | "kind" | "name" | "details"> & { actor?: string }): string {
  const name = NO_NAME.has(r.action) ? "" : whatOf(r).name;
  const who = (r.actor ?? "").replace(/\s*\(.*\)$/, "");
  if (r.action === "sign_in") return name && name !== who ? `${name} signed in` : "Signed in";
  if (r.action === "invite_accept") return name && name !== who ? `${name} joined from an invite` : "Joined from an invite";
  if (r.action === "audit_keep_change" && typeof r.details?.days === "number") return `Changed how long the audit log keeps records to ${keepWords(r.details.days)}`;
  // The record holds who owns it after the change (`owner`) and before it (`was`, not in old records).
  if (r.action === "secops_owner_set" && name && r.details && "owner" in r.details) {
    const { was, owner, due } = r.details;
    const until = typeof due === "string" ? `, due ${due}` : "";
    if (typeof was === "string" && typeof owner !== "string") return `Removed ${was} from the finding ${name}${until}`;
    if (typeof was === "string" && was !== owner) return `Changed the owner of the finding ${name} from ${was} to ${owner}${until}`;
    return `Set the owner of the finding ${name} to ${typeof owner === "string" ? owner : "nobody"}${until}`;
  }
  if (r.action === "assistant_setting_change" && name) return `Changed the OmniKrux assistant settings: ${settingWords(name)}`;
  const label = recordActionLabel(r);
  if (!name || r.kind === "Setting") return label;
  const the = label.replace(/ an? /, " the ");
  if (COLON_END.test(the)) return `${the}: ${name}`;
  if (/ an? /.test(label)) return `${the} ${name}`;
  if (r.app === "kubernetes") {
    const kind = whatOf(r).kind;
    return kind && !label.toLowerCase().includes(kind.toLowerCase()) ? `${label} ${kind.toLowerCase()} ${name}` : `${label} ${name}`;
  }
  return `${label}: ${name}`;
}

/** Where it happened, as quiet words: the app, or the cluster and namespace. */
export function whereOf(r: Pick<AuditRecord, "app" | "cluster_name" | "namespace">, appNames: Record<string, string>): string {
  return appNames[r.app] ?? (r.namespace ? `${r.cluster_name} / ${r.namespace}` : r.cluster_name);
}

/** Before and now in words, for the records that carry both. */
export function beforeNow(r: Pick<AuditRecord, "action" | "details">): { before: string; now: string } | null {
  const d = r.details ?? {};
  if (r.action === "audit_keep_change" && typeof d.days === "number" && typeof d.was === "number") return { before: keepWords(d.was), now: keepWords(d.days) };
  return null;
}
