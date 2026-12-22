import type { SettingsTab } from "../../route";

// The settings menu, kept apart from the view so the palette can list its pages without loading Settings.
export const MENU: [string, [SettingsTab, string][]][] = [
  ["You", [["account", "My account"], ["look", "Look"]]],
  ["People", [["people", "People and roles"], ["tokens", "Service tokens"], ["sessions", "Session timeouts"]]],
  ["Connections", [["clusters", "Clusters"], ["cloud-accounts", "Cloud accounts"], ["mail-accounts", "Mail and calendars"], ["channels", "Channels"]]],
  ["OmniKrux", [["address", "Public address"], ["sign-in", "Sign-in"], ["encryption", "Secret key"], ["audit", "Audit log"], ["compliance", "Compliance mode"]]],
  ["Apps", [["apps", "Apps and versions"], ["kubernetes", "Kubernetes"], ["monitoring", "Monitoring"], ["email", "Email"], ["calendar", "Calendar"], ["infra", "Cloud"], ["assistant", "Assistant"]]],
];
/** The pages the hub answers only to a Viewer on OmniKrux: nobody else sees them. */
export const HUB_ONLY: SettingsTab[] = ["people", "tokens", "sessions", "cloud-accounts", "channels", "address", "sign-in", "encryption", "compliance"];
