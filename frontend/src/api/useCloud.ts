import { useQuery, type QueryClient } from "@tanstack/react-query";
import { clusterLifecycle } from "./clusterLifecycle";
import { useCan } from "./useCan";
import { deleteEmpty, getJson, patchJson, postEmpty, postJson, putJson } from "./http";
import type { AccountIn, CliLogin, CloudAccount, Cluster, Discovered, SettingsInfo } from "./types";
import { CLUSTERS_QUERY_KEY, evictClusters } from "./useClusters";

const ACCOUNTS_QUERY_KEY = ["cloud-accounts"] as const;
const LOGINS_QUERY_KEY = ["cloud-logins"] as const;
export const CLOUD_DISCOVERED_QUERY_KEY = ["cloud-discovered"] as const;
const CLOUD_QUERY_KEYS = [ACCOUNTS_QUERY_KEY, LOGINS_QUERY_KEY, CLOUD_DISCOVERED_QUERY_KEY, CLUSTERS_QUERY_KEY];
const REFRESH_MS = 30_000;

// The hub serves the cloud accounts to hub Viewers only: others make no request and see no section.
export function useCloudAccounts(enabled = true) {
  return useQuery({ queryKey: ACCOUNTS_QUERY_KEY, queryFn: () => getJson<CloudAccount[]>("/api/cloud/accounts"), enabled: useCan("omnikrux", "viewer") && enabled,
    // A new account is checked in the background: look again soon, not in 30 s.
    refetchInterval: q => (q.state.data?.some(account => account.check?.state === "never") ? 2_000 : REFRESH_MS) });
}

export function useCliLogins() {
  return useQuery({ queryKey: LOGINS_QUERY_KEY, queryFn: () => getJson<CliLogin[]>("/api/cloud/logins") });
}

export function useDiscovered() {
  return useQuery({ queryKey: CLOUD_DISCOVERED_QUERY_KEY, queryFn: () => getJson<Discovered[]>("/api/cloud/discovered"), enabled: useCan("omnikrux", "viewer"), refetchInterval: REFRESH_MS });
}

export function useSettingsInfo() {
  return useQuery({ queryKey: ["settings"], queryFn: () => getJson<SettingsInfo>("/api/settings") });
}

function invalidateCloud(client: QueryClient) {
  // ["infra"] too: the Cloud app must not go on showing an account that is gone, or miss a new one.
  for (const queryKey of [...CLOUD_QUERY_KEYS, ["infra"]]) void client.invalidateQueries({ queryKey });
}

export async function connectAccount(client: QueryClient, body: AccountIn): Promise<CloudAccount> {
  const account = await postJson<CloudAccount>("/api/cloud/accounts", body, { cache: "no-store" });
  invalidateCloud(client);
  return account;
}

export async function editAccount(client: QueryClient, id: string, body: { name: string; regions?: string[] }): Promise<CloudAccount> {
  const account = await patchJson<CloudAccount>(`/api/cloud/accounts/${encodeURIComponent(id)}`, body);
  invalidateCloud(client);
  return account;
}

/** The server checks the new keys before it keeps them; the old ones are never sent here. */
export async function replaceKeys(client: QueryClient, id: string, body: AccountIn): Promise<CloudAccount> {
  const account = await putJson<CloudAccount>(`/api/cloud/accounts/${encodeURIComponent(id)}/keys`, body);
  invalidateCloud(client);
  return account;
}

/** An Oracle account's Customer Secret Key, for OpenTofu state in an Oracle bucket; null removes it. */
export async function setStateKey(client: QueryClient, id: string, key: { access_key_id: string; secret_key: string } | null): Promise<void> {
  const path = `/api/cloud/accounts/${encodeURIComponent(id)}/state-key`;
  await (key ? putJson<CloudAccount>(path, key) : deleteEmpty(path));
  invalidateCloud(client);
}

export async function removeAccount(client: QueryClient, id: string): Promise<void> {
  await deleteEmpty(`/api/cloud/accounts/${encodeURIComponent(id)}`);
  await client.cancelQueries({ queryKey: ACCOUNTS_QUERY_KEY });
  client.setQueryData<CloudAccount[]>(ACCOUNTS_QUERY_KEY, accounts => accounts?.filter(account => account.id !== id));
  const owned = client.getQueryData<Cluster[]>(CLUSTERS_QUERY_KEY)?.filter(cluster => cluster.cloud?.account_id === id) ?? [];
  await evictClusters(client, owned.map(cluster => cluster.id));
  invalidateCloud(client);
}

export async function checkAccount(client: QueryClient, id: string): Promise<CloudAccount> {
  const account = await postJson<CloudAccount>(`/api/cloud/accounts/${encodeURIComponent(id)}/check`);
  invalidateCloud(client);
  return account;
}

export async function addDiscovered(client: QueryClient, ids: string[]) {
  const lifecycle = clusterLifecycle(client);
  const started = lifecycle.startChange();
  const result = await postJson<{ added: Cluster[]; failed: { id: string; message: string }[] }>("/api/cloud/discovered/add", { ids });
  lifecycle.added(result.added.map(cluster => cluster.id), started);
  invalidateCloud(client);
  return result;
}

export async function dismissDiscovered(client: QueryClient, ids: string[]): Promise<void> {
  await postEmpty("/api/cloud/discovered/dismiss", { ids });
  invalidateCloud(client);
}
