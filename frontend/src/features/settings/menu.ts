import type { SettingsTab } from "../../route";

// The settings menu, kept apart from the view so the palette can list its pages without loading Settings.
export const MENU: [string, [SettingsTab, string][]][] = [
  ["You", [["account", "My account"], ["look", "Look"]]],
  ["People", [["people", "People and roles"], ["tokens", "Service tokens"], ["sign-in", "Sign-in and sessions"]]],
  ["Connections", [["clusters", "Clusters"], ["cloud-accounts", "Cloud accounts"], ["mail-accounts", "Mail and calendars"], ["channels", "Channels"]]],
  ["System", [["address", "Address and secret key"], ["audit", "Audit log"], ["compliance", "Compliance mode"], ["apps", "Apps and versions"]]],
  ["App settings", [["kubernetes", "Kubernetes"], ["monitoring", "Monitoring"], ["email", "Email"], ["calendar", "Calendar"], ["infra", "Cloud"], ["assistant", "Assistant"]]],
];
/** Old page titles that "Find a setting" still answers to. */
export const FIND_ALSO: Partial<Record<SettingsTab, string>> = { "mail-accounts": "Mail and calendar accounts", apps: "Apps" };
/** Pages that were joined into another: their old addresses open the page that holds them now. */
export const JOINED: Partial<Record<SettingsTab, SettingsTab>> = { sessions: "sign-in", encryption: "address" };
/** The pages the hub answers only to a Viewer on OmniKrux: nobody else sees them. */
export const HUB_ONLY: SettingsTab[] = ["people", "tokens", "cloud-accounts", "channels", "address", "sign-in", "compliance"];
