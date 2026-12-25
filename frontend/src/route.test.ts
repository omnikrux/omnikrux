import { describe, expect, it } from "vitest";
import { parseHash, hashFor, dashboardHash, settingsHash, exploreHash, auditHash } from "./route";

describe("hash routing", () => {
  it("takes any Email address as Email", () => {
    for (const h of ["#/email", "#/email/scheduled", "#/email/folder/INBOX%2FSub", "#/email/folder/Dr%C3%A4fte", "#/email/Search?q=a"]) expect(parseHash(h)).toEqual({ app: "email" });
    expect(parseHash("#/assistant/abc")).toEqual({ app: "assistant" });
    expect(parseHash("#/emailx")).toBeNull();
  });
  it("parses new hashes", () => {
    expect(parseHash("#/kubernetes/tab-1")).toEqual({ app: "kubernetes", tab: "tab-1" });
    expect(parseHash("#/kubernetes")).toEqual({ app: "kubernetes" });
    expect(parseHash("#/audit")).toEqual({ app: "audit" });
    expect(parseHash("#/settings")).toEqual({ app: "settings" });
    expect(hashFor("kubernetes", "tab-1")).toBe("#/kubernetes/tab-1");
  });
  it("parses and writes Monitoring hashes", () => {
    expect(parseHash("#/monitoring")).toEqual({ app: "monitoring" });
    expect(parseHash("#/email/scheduled")).toEqual({ app: "email" });
    expect(parseHash("#/monitoring/tab-2")).toEqual({ app: "monitoring", tab: "tab-2" });
    expect(parseHash("#/monitoring/alerts/r%201")).toEqual({ app: "monitoring", rule: "r 1" });
    expect(parseHash("#/monitoring/incidents/i%201")).toEqual({ app: "monitoring", incident: "i 1" });
    expect(hashFor("monitoring", "tab-2")).toBe("#/monitoring/tab-2");
    expect(hashFor("monitoring")).toBe("#/monitoring");
    expect(hashFor("audit", "tab-2")).toBe("#/audit");
  });
  it("opens Explore with a query from the address, and drops one that is empty or too long", () => {
    expect(parseHash("#/monitoring/explore")).toEqual({ app: "monitoring", tab: "explore" });
    expect(parseHash("#/monitoring/explore?expr=up%7Bjob%3D%22a%22%7D")).toEqual({ app: "monitoring", tab: "explore", query: { expr: 'up{job="a"}' } });
    expect(parseHash("#/monitoring/explore?expr=")).toEqual({ app: "monitoring", tab: "explore" });
    expect(parseHash(`#/monitoring/explore?expr=${"a".repeat(10001)}`)).toEqual({ app: "monitoring", tab: "explore" });
    expect(parseHash(`#/monitoring/explore?expr=${"a".repeat(10000)}`)).toMatchObject({ query: { expr: "a".repeat(10000) } });
  });
  it("opens Calendar from its hash and below it", () => {
    expect(parseHash("#/calendar")).toEqual({ app: "calendar" });
    expect(parseHash("#/calendar/task/t_1a2b")).toEqual({ app: "calendar" });
    expect(parseHash("#/calendars")).toBeNull();
  });
  it("accepts old links and rejects unknown hashes", () => {
    expect(parseHash("#kind=deployments.apps")).toEqual({ legacyKind: "deployments.apps" });
    expect(parseHash("#audit")).toEqual({ app: "audit" });
    expect(parseHash("#kind=Bad Key")).toBeNull();
    expect(parseHash("#kind=clusterrolebindings.rbac.authorization.k8s.io?cluster=c1&name=admins")).toEqual({
      legacyKind: "clusterrolebindings.rbac.authorization.k8s.io", select: { cluster: "c1", name: "admins", namespace: undefined, uid: undefined } });
    expect(parseHash("#kind=pods?name=x")).toEqual({ legacyKind: "pods" }); // no cluster: the kind alone
    expect(parseHash("#kind=Bad Key?cluster=c1")).toBeNull();
    expect(parseHash("#/unknown")).toBeNull();
  });
});

describe("settings sections", () => {
  it("keeps a page name that is not valid percent-encoding as typed", () => {
    expect(parseHash("#/settings/%zz")).toEqual({ app: "settings", missing: "%zz" });
  });
  it("opens a hub settings section with the provider's return in the query", () => {
    expect(parseHash("#/settings/mail-accounts?connected=acc_1")).toEqual({ app: "settings", section: "mail-accounts", query: { connected: "acc_1" } });
    expect(parseHash("#/settings/mail-accounts?error=access_denied")).toEqual({ app: "settings", section: "mail-accounts", query: { error: "access_denied" } });
    expect(parseHash("#/settings/channels")).toEqual({ app: "settings", section: "channels", query: {} });
    expect(parseHash("#/settings/address")).toEqual({ app: "settings", section: "address", query: {} });
  });
  it("opens every other page, and keeps addresses from before the section menu", () => {
    expect(parseHash("#/settings/people")).toEqual({ app: "settings", settingsTab: "people" });
    expect(parseHash("#/settings/clusters")).toEqual({ app: "settings", settingsTab: "clusters" });
    expect(parseHash("#/settings/general")).toEqual({ app: "settings" });
    expect(parseHash("#/settings/accounts")).toEqual({ app: "settings", settingsTab: "mail-accounts" });
    expect(settingsHash("cloud-accounts")).toBe("#/settings/cloud-accounts");
  });
  it("an unknown section keeps the settings page and names the word", () => { expect(parseHash("#/settings/other")).toEqual({ app: "settings", missing: "other" }); });
});

describe("dashboard address", () => {
  const view = { id: "d 1", time: { from: "now-6h", to: "now" }, refresh: "30s", vars: { env: ["prod", "a b"], all: "all" as const, none: [] as string[] } };
  it("writes the id and only what differs from the saved dashboard", () => {
    expect(dashboardHash({ id: "d1" })).toBe("#/monitoring/dashboard/d1");
    expect(dashboardHash({ id: "d1", refresh: null })).toBe("#/monitoring/dashboard/d1?refresh=off");
    expect(dashboardHash(view)).toContain("?from=now-6h&to=now&refresh=30s&var-env=prod&var-env=a+b&var-all=%24__all&var-none=");
  });
  it("reads back what it wrote", () => {
    expect(parseHash(dashboardHash(view))).toEqual({ app: "monitoring", dashboard: view });
    expect(parseHash(dashboardHash({ id: "d1", refresh: null }))).toEqual({ app: "monitoring", dashboard: { id: "d1", refresh: null } });
    expect(parseHash("#/monitoring/dashboard/d1?from=2026-01-01T00:00:00Z&to=now")).toEqual({ app: "monitoring", dashboard: { id: "d1", time: { from: "2026-01-01T00:00:00Z", to: "now" } } });
  });
  it("leaves out a reversed or empty range", () => {
    const bare = { app: "monitoring", dashboard: { id: "d1" } };
    expect(parseHash("#/monitoring/dashboard/d1?from=now&to=now-6h")).toEqual(bare);
    expect(parseHash("#/monitoring/dashboard/d1?from=now&to=now")).toEqual(bare);
    expect(parseHash("#/monitoring/dashboard/d1?from=2026-01-02T00:00:00Z&to=2026-01-01T00:00:00Z")).toEqual(bare);
  });
  it("skips a variable named __proto__", () => {
    const got = parseHash("#/monitoring/dashboard/d1?var-__proto__=a&var-x=1");
    expect(got).toEqual({ app: "monitoring", dashboard: { id: "d1", vars: { x: ["1"] } } });
    expect(Object.getPrototypeOf((got as { dashboard: { vars: object } }).dashboard.vars)).toBe(Object.prototype);
  });
  it("leaves out what does not read, keeping the rest", () => {
    expect(parseHash("#/monitoring/dashboard/d1?from=garbage&to=now&refresh=2s&var-a=1")).toEqual({ app: "monitoring", dashboard: { id: "d1", vars: { a: ["1"] } } });
    expect(parseHash("#/monitoring/dashboard/d1?from=now-6h")).toEqual({ app: "monitoring", dashboard: { id: "d1" } });
    expect(parseHash("#/monitoring/dashboard/d1?from=2026-02-31T00:00:00Z&to=now")).toEqual({ app: "monitoring", dashboard: { id: "d1" } });
  });
  it("keeps the other Monitoring addresses", () => {
    expect(parseHash("#/monitoring/tab-1")).toEqual({ app: "monitoring", tab: "tab-1" });
    expect(parseHash("#/monitoring/alerts/r1")).toEqual({ app: "monitoring", rule: "r1" });
    expect(parseHash("#/monitoring")).toEqual({ app: "monitoring" });
  });

  it('reads each part of an Explore address on its own', () => {
    const link = '#/monitoring/explore?expr=up&project=abc123&source=s-1&from=now-6h&to=now';
    expect(parseHash(link)).toEqual({ app: 'monitoring', tab: 'explore', query: { expr: 'up', project: 'abc123', source: 's-1', from: 'now-6h', to: 'now' } });
    // a broken part is dropped, the rest stays
    expect(parseHash('#/monitoring/explore?expr=up&project=a%20b&from=nope&to=now')).toEqual({ app: 'monitoring', tab: 'explore', query: { expr: 'up' } });
    expect(parseHash('#/monitoring/explore?expr=up&from=now&to=now-1h')).toEqual({ app: 'monitoring', tab: 'explore', query: { expr: 'up' } });
    // a broken percent code never throws
    expect(() => parseHash('#/monitoring/explore?expr=%E0%A4%A&project=%')).not.toThrow();
  });

  it('writes no question mark for an Explore view with nothing in it', () => {
    expect(exploreHash({})).toBe('#/monitoring/explore');
    expect(parseHash(exploreHash({}))).toEqual({ app: 'monitoring', tab: 'explore' });
  });

  it('writes the Explore address the same way it reads it', () => {
    const view = { expr: 'sum(up{a="b"})', project: 'p1', source: 's1', time: { from: 'now-1h', to: 'now' } };
    const parsed = parseHash(exploreHash(view));
    expect(parsed).toMatchObject({ query: { expr: view.expr, project: 'p1', source: 's1', from: 'now-1h', to: 'now' } });
  });
});

it("an unknown settings page keeps its address and names the word", () => {
  expect(parseHash("#/settings/nonsense")).toEqual({ app: "settings", missing: "nonsense" });
});

it("#/incidents is a page of the hub, #/monitoring/incidents is the Alerts tab", () => {
  expect(parseHash("#/incidents")).toEqual({ app: "incidents" });
  expect(hashFor("incidents")).toBe("#/incidents");
});

it("keeps the audit filters in the address", () => {
  const filters = { cluster: "", action: "", text: "web & api", outcome: "" as const, who: "ann (password)", from: "2026-11-07", to: "" };
  expect(parseHash(auditHash(filters))).toEqual({ app: "audit", query: { text: "web & api", who: "ann (password)", from: "2026-11-07" } });
  expect(auditHash({ ...filters, text: "", who: "", from: "" })).toBe("#/audit");
});
