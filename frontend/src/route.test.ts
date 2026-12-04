import { describe, expect, it } from "vitest";
import { parseHash, hashFor } from "./route";

describe("hash routing", () => {
  it("takes any Email address as Email", () => {
    for (const h of ["#/email", "#/email/scheduled", "#/email/folder/INBOX%2FSub", "#/email/folder/Dr%C3%A4fte", "#/email/Search?q=a"]) expect(parseHash(h)).toEqual({ app: "email" });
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
    expect(hashFor("monitoring", "tab-2")).toBe("#/monitoring/tab-2");
    expect(hashFor("monitoring")).toBe("#/monitoring");
    expect(hashFor("audit", "tab-2")).toBe("#/audit");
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
    expect(parseHash("#/unknown")).toBeNull();
  });
});

describe("settings sections", () => {
  it("opens a hub settings section with the provider's return in the query", () => {
    expect(parseHash("#/settings/mail-accounts?connected=acc_1")).toEqual({ app: "settings", section: "mail-accounts", query: { connected: "acc_1" } });
    expect(parseHash("#/settings/mail-accounts?error=access_denied")).toEqual({ app: "settings", section: "mail-accounts", query: { error: "access_denied" } });
    expect(parseHash("#/settings/channels")).toEqual({ app: "settings", section: "channels", query: {} });
    expect(parseHash("#/settings/address")).toEqual({ app: "settings", section: "address", query: {} });
  });
  it("ignores an unknown section", () => { expect(parseHash("#/settings/other")).toBeNull(); });
});
