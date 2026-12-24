import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getJson } from "../../../api/http";
import { ME_KEY } from "../../../api/session";
import { useClusters } from "../../../api/useClusters";
import { useHubApps } from "../../shell/hubApps";
import type { Invite, Names, People } from "./model";

export type Environment = { id: string; service: string; name: string };
export type Sso = {
  configured: boolean; provider: string | null; label: string | null; redirect_uri: string; version?: string | null;
  settings: { provider: string; issuer: string; client_id: string; allowed_domain: string | null; label: string | null } | null;
};

export type Directory = {
  provider: string | null; supported: boolean; reuses_sign_in: boolean; reading: boolean;
  settings: { client_id: string | null; admin_email: string | null; group: string | null; secret_saved: boolean } | null;
  read_at: string | null; error: string | null; failed_at: string | null;
  people: number; counted: number; signed_in: number; groups: { id: string; name: string }[];
};

export type Compliance = {
  on: boolean; scan_id: string | null; changed_at?: string; changed_by?: string; reason: string | null;
  settings: { id: string; title: string; value: string | number | boolean; on_requires: string }[];
  checks: { id: string; title: string; value: string | number | boolean }[];
  plain_connections: { kind: "mail" | "cluster"; id: string; name: string }[];
};

export const useCompliance = () => useQuery({ queryKey: ["access", "compliance"], queryFn: () => getJson<Compliance>("/api/hub/compliance"), retry: false });
export const usePeople = (enabled = true) => useQuery({ queryKey: ["access", "people"], queryFn: () => getJson<People>("/api/hub/people"), retry: false, enabled });
export const useDirectory = () => useQuery({ queryKey: ["access", "directory"], queryFn: () => getJson<Directory>("/api/hub/sso/directory"), retry: false, refetchInterval: q => q.state.data?.reading ? 3000 : false });
export const useInvites = () => useQuery({ queryKey: ["access", "invites"], queryFn: () => getJson<Invite[]>("/api/hub/invites"), retry: false });
export const useSso = () => useQuery({ queryKey: ["access", "sso"], queryFn: () => getJson<Sso>("/api/hub/sso"), retry: false });

/** The real clusters and Cloud environments a grant can name, and their names for the chips. */
export function useScopes() {
  const clusters = useClusters().data ?? [];
  const installed = useHubApps().data?.apps ?? [];
  const cloud = installed.some(a => a.id === "infra");
  const environments = useQuery({ queryKey: ["access", "environments"], queryFn: () => getJson<{ environments: Environment[] }>("/api/infra/environments"), retry: false, enabled: cloud });
  const list = environments.data?.environments ?? [];
  const names: Names = {
    cluster: id => clusters.find(c => c.id === id)?.name ?? id,
    environment: id => { const e = list.find(x => x.id === id); return e ? `${e.service} / ${e.name}` : id; },
  };
  return { clusters, environments: list, environmentsFailed: environments.isError, apps: installed.map(a => a.id), names };
}

/** After any change: the lists again, and who I am, since the change may be about me. */
export function useReload() {
  const client = useQueryClient();
  return () => Promise.all([client.invalidateQueries({ queryKey: ["access"] }), client.invalidateQueries({ queryKey: ME_KEY })]);
}
