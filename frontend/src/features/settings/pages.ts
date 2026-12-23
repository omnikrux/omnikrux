import type { SettingsTab } from "../../route";

/** The pages the hub answers only to a Viewer on OmniKrux: nobody else sees them. */
export const HUB_ONLY: SettingsTab[] = ["people", "tokens", "cloud-accounts", "channels", "address", "sign-in", "compliance"];

/** Which apps read each shared list: it is listed only when one of them is installed. `ids` unknown (hub list loading or failed): nothing is claimed missing. */
const C = ["kubernetes", "monitoring", "compliance", "secops"]; // every app that reads the shared cluster list
export const READERS: Record<string, string[]> = { clusters: C, "cloud-accounts": ["infra", ...C], "mail-accounts": ["email", "calendar"] };
export const wantsPage = (page: string, ids?: string[]) => !ids || !READERS[page] || READERS[page].some((id) => ids.includes(id));
