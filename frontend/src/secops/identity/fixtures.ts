import type { IdentityApi } from "./api";

export const identity: IdentityApi = {
  names_hidden: false,
  topics: { no_mfa: 2, old_keys: 1, unused_admins: 0, too_many_owners: 0, root_used: 1 },
  places: [
    { kind: "omnikrux", id: "omnikrux", name: "OmniKrux", read: true, read_at: "2026-12-15T06:00:00Z", not_checked: [{ check: "sso_mfa", reason: "set at your identity provider" }] },
    { kind: "aws", id: "a1", name: "aws-prod", read: true, read_at: "2026-12-15T06:00:00Z", not_checked: [] },
    { kind: "azure", id: "z1", name: "azure-main", read: true, read_at: "2026-12-15T06:00:00Z", not_checked: [{ check: "mfa", reason: "needs an Entra ID P1 license" }] },
  ],
  findings: [
    { id: "i1", severity: "high", title: "Break-glass account without TOTP", place: "OmniKrux user break-glass", path: "", line: null, fixable: false, topic: "no_mfa", place_id: "omnikrux" },
    { id: "i2", severity: "high", title: "User ana has no MFA", place: "IAM user ana", path: "", line: null, fixable: false, topic: "no_mfa", place_id: "a1" },
    { id: "i3", severity: "high", title: "Access key 214 days old", place: "IAM user deploy-bot", path: "", line: null, fixable: false, topic: "old_keys", place_id: "a1" },
    { id: "i4", severity: "critical", title: "Root user used 3 days ago", place: "AWS root", path: "", line: null, fixable: false, topic: "root_used", place_id: "a1" },
  ],
};
export const detail = (id: string) => ({ why: `Why ${id}.`, steps: ["Open IAM.", "Fix it."], edits: [], pr: null });
