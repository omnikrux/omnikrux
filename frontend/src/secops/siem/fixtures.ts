import type { AgentPlan, Destination, Host, Hosts, Sources, Status } from "./api";

const lv = { critical: 0, high: 0, medium: 0, low: 0 };
export const vm = (o: Partial<Host> = {}): Host => ({ key: "vm1", kind: "vm", name: "web-1", provider: "AWS", place: "eu-west-1", cluster_id: null, ips: ["10.0.0.4"], os: "Ubuntu 22.04", agent: { id: "001", status: "active", version: "4.14.1", last_seen: null }, coverage: "covered", alerts_24h: { ...lv, high: 2, medium: 1 }, findings: 1, one_click: true, why_not: null, ...o });
export const hosts: Hosts = {
  items: [vm(), vm({ key: "vm2", name: "db-1", agent: null, coverage: "no_agent", alerts_24h: lv, findings: 0 }), vm({ key: "vm3", name: "old-1", agent: { id: "003", status: "disconnected", version: null, last_seen: "2026-12-10T10:00:00Z" }, coverage: "disconnected" }),
    vm({ key: "vm4", name: "gcp-1", provider: "GCP", agent: null, coverage: "no_agent", one_click: false, why_not: "Needs the guest agent turned on." })],
  not_checked: ["Azure: no read access to account b"], read_at: "2026-12-15T10:00:00Z", stale: false,
};
export const status = (o: Partial<Status> = {}): Status => ({
  mode: "linked", wazuh: { version: "4.14.1", place: null, status: "ok", error: null, last_read: "2026-12-15T10:00:00Z" }, agent_address: null,
  coverage: { machines: 4, covered: 1, no_agent: 2, disconnected: 1 }, read_at: "2026-12-15T10:00:00Z", sources: { total: 2, reporting: 1, silent: 0, not_set_up: 1, waiting: 0 }, ...o,
});
export const sources: Sources = {
  items: [
    { id: "s1", group: "AWS account 1", place: "eu-west-1", name: "CloudTrail", state: "reporting", last_event: "2026-12-15T09:58:00Z", events_24h: 120, cloud_steps: ["Turn on CloudTrail"], cost_note: "Storage bills in your account.", login: ["s3:GetObject"], block: "<wodle name=\"aws-s3\"/>", secret_names: ["secret_key"], can_add: true },
    { id: "s2", group: "AWS account 1", place: "eu-west-1", name: "VPC flow logs", state: "not_set_up", last_event: null, events_24h: null, cloud_steps: [], cost_note: null, login: [], block: "<x/>", secret_names: [], can_add: true },
  ], read_at: null, stale: false,
};
export const agentPlan: AgentPlan = { plan_id: "ap1", approval: "none", machines: [{ id: "vm2", name: "db-1", method: "AWS Systems Manager", command_masked: "install.sh --password ****" }], skipped: [{ id: "vm4", name: "gcp-1", why_not: "Needs the guest agent turned on.", command: "curl ... | sh" }] };
export const dest = (o: Partial<Destination> = {}): Destination => ({ id: "d1", kind: "splunk", name: "Splunk prod", enabled: true, send: { findings: true, audit: false }, config: { url: "https://splunk:8088", sourcetype: "omnikrux" }, secret_set: { token: true }, state: { last_sent_at: null, last_error: "connection refused", queued: 3, dropped: 0 }, ...o });
