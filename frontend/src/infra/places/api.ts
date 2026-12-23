import { useQuery } from "@tanstack/react-query";
import { deleteEmpty, fail, getJson, postJson, putJson } from "../../api/http";
import type { Plan } from "../build/api";

export interface Logins { read_login_id: string; write_login_id: string | null; choices: { id: string; name: string }[] }
export interface Repo {
  version: string; url: string; branch: string; folder: string; connected_at: string | null; last_pull_at: string | null;
  last_commit: { sha: string; message: string; at: string } | null; error: { code: string; message: string } | null;
}
export interface Incoming { sha: string; author: string; message: string; at: string; plan_id: string | null; why_not?: string }
export interface Place {
  kind: "omnikrux" | "s3" | "azurerm" | "gcs" | "oci"; bucket: string | null; key: string | null; region: string | null;
  storage_account: string | null; container: string | null; resource_group: string | null; namespace: string | null; encrypted: boolean;
}
export type PlaceTarget = { kind: "omnikrux" } | { kind: "s3"; bucket: string; region: string; key?: string }
  | { kind: "azurerm"; storage_account: string; container: string; resource_group: string; key?: string }
  | { kind: "gcs"; bucket: string; key?: string } | { kind: "oci"; namespace: string; bucket: string; region: string; key?: string };
export interface Move {
  id: string; from: Place; to: Place; checks: { name: string; ok: boolean; message: string }[];
  status?: "planned" | "moving" | "done" | "failed"; error?: { code: string; message: string } | null;
}

const BASE = "/api/infra";
const enc = encodeURIComponent;
const account = (id: string) => `${BASE}/accounts/${enc(id)}`;
const env = (id: string) => `${BASE}/environments/${enc(id)}`;

export const setWriteLogin = (id: string, write_login_id: string | null) => putJson<Logins>(`${account(id)}/logins`, { write_login_id });
export const saveRepo = (id: string, body: { url: string; branch: string; folder: string; token?: string; version: string }) => putJson<Repo>(`${account(id)}/repo`, body);
export const testRepo = (id: string) => postJson<{ ok: boolean; message: string }>(`${account(id)}/repo/test`);
export const removeRepo = (id: string) => deleteEmpty(`${account(id)}/repo`);
export const planMove = (id: string, target: PlaceTarget) => postJson<Move>(`${env(id)}/place/plan`, target);
export const applyMove = (id: string) => postJson<{ status: string }>(`${BASE}/place-moves/${enc(id)}/apply`);
export const getMove = (id: string) => getJson<Move>(`${BASE}/place-moves/${enc(id)}`);
export const planStateBucket = (id: string, body: { name: string; region: string; storage_account?: string; namespace?: string }) =>
  postJson<{ environment_id: string; plan: Plan; place: PlaceTarget }>(`${account(id)}/state-bucket/plan`, body);

export const loginsKey = (id: string) => ["infra", "logins", id];
export const repoKey = (id: string) => ["infra", "repo", id];
export const useLogins = (id: string) => useQuery({ queryKey: loginsKey(id), queryFn: () => getJson<Logins>(`${account(id)}/logins`) });
/** `null` when no repo is connected. The first commit after a save runs in the background, so look often for a little while. */
export const repoQuery = (id: string) => ({
  queryKey: repoKey(id), enabled: !!id,
  queryFn: () => getJson<Repo | null>(`${account(id)}/repo`),
  // shortcut: the quick look follows only the first connect (a later save shows within 30 s), time it from the save if that annoys
  refetchInterval: (q: { state: { data?: Repo | null } }) => {
    const r = q.state.data;
    return r && Date.now() - new Date(r.connected_at ?? 0).getTime() < 30_000 && !r.error ? 3_000 : 30_000;
  },
});
export const useRepo = (id: string) => useQuery(repoQuery(id));
/** Under the environment's key, so a finished run reads these again with it. */
export const useIncoming = (id: string) => useQuery({ queryKey: ["infra", "environment", id, "incoming"], queryFn: () => getJson<{ items: Incoming[] }>(`${env(id)}/incoming`), refetchInterval: 60_000 });
export const usePlace = (id: string) => useQuery({ queryKey: ["infra", "environment", id, "place"], queryFn: () => getJson<Place>(`${env(id)}/place`) });

export const archiveUrl = { environment: (id: string) => `${env(id)}/code/archive`, account: (id: string) => `${account(id)}/code/archive` };

/** Fetched first, so a refusal is shown as words instead of leaving the page for a JSON answer. */
export async function download(url: string, fileName: string): Promise<void> {
  const res = await fetch(url);
  if (!res.ok) return fail(res);
  const href = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = href;
  link.download = fileName;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(href), 0);
}

export const placeName: Record<Place["kind"], string> = {
  omnikrux: "Inside OmniKrux", s3: "S3 bucket", azurerm: "Azure storage", gcs: "Cloud Storage bucket", oci: "OCI Object Storage bucket",
};
/** "bucket/key", "account/container/key", "namespace/bucket/key", or nothing for OmniKrux itself. */
export const placeText = (p: Place) =>
  p.kind === "s3" || p.kind === "gcs" ? `${p.bucket}/${p.key}` : p.kind === "azurerm" ? `${p.storage_account}/${p.container}/${p.key}`
    : p.kind === "oci" ? `${p.namespace}/${p.bucket}/${p.key}` : "";
