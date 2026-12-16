import { useQuery } from "@tanstack/react-query";
import { getJson } from "../../api/http";
import { KEY } from "../api";
import type { Severity } from "../model";

// The shape /api/secops/identity answers with (backend/omnikrux/secops/router.py). A Viewer's answer has names and emails removed by the API.
export const TOPICS = [["no_mfa", "No MFA"], ["old_keys", "Old keys"], ["unused_admins", "Unused admins"], ["too_many_owners", "Too many owners"], ["root_used", "Root used"]] as const;
export type Topic = (typeof TOPICS)[number][0];
export interface IdentityFinding { id: string; severity: Severity; title: string; place?: string; path: string; line: number | null; fixable: boolean; topic: Topic; place_id: string }
export interface IdentityPlace { kind: string; id: string; name: string; read: boolean; read_at: string | null; reason?: string | null; not_checked: { check: string; reason: string }[] }
export interface IdentityApi { places: IdentityPlace[]; topics: Record<Topic, number>; unchecked?: Partial<Record<Topic, string[]>>; findings: IdentityFinding[]; names_hidden: boolean }

export const useIdentity = () => useQuery({ queryKey: [...KEY, "identity"], queryFn: () => getJson<IdentityApi>("/api/secops/identity") });
