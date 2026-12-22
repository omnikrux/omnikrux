import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import type { CloudAccount } from "../../api/types";
import { useCan } from "../../api/useCan";
import { checkAccount, removeAccount, useCliLogins, useCloudAccounts } from "../../api/useCloud";
import { useNow } from "../../hooks/useNow";
import { CLOUD_NAME, ProviderBadge } from "../territories/ProviderBadge";
import { formatAgo } from "../territories/model";
import { ConnectAccountDialog } from "./ConnectAccountDialog";
import { EditAccountDialog } from "./EditAccountDialog";
import { LoginsSection } from "./LoginsSection";
import { SettingsRemovalDialog } from "./RemoveClusterDialog";
import { CLOUD_PROVIDERS } from "./cloudProviders";
import s from "./CloudSettings.module.css";
import settings from "./SettingsView.module.css";

// an AWS account is not an EKS cluster
const accountBadge = (a: CloudAccount) => a.provider === "aws" ? "aws" : a.kube_provider;

function AccountCard({ account, now, onEdit, onRemove }: { account: CloudAccount; now: Date; onEdit: () => void; onRemove: () => void }) {
  const client = useQueryClient();
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { check, counts } = account;
  const source = account.source === "cli" ? `Your ${CLOUD_PROVIDERS[account.provider].cli} login`
    : account.source === "entered" ? "Entered credentials" : "Workload identity";

  async function checkNow() {
    setChecking(true);
    setError(null);
    try {
      await checkAccount(client, account.id);
    } catch (err) {
      setError(failure(err));
    } finally {
      setChecking(false);
    }
  }

  return <li className={s.item}>
    <div className={s.details}>
      <div className={s.identity}><ProviderBadge provider={accountBadge(account)} /><strong>{account.name}</strong></div>
      <p>{account.principal}</p>
      <p>{source}</p>
      {account.regions?.length ? <p className={s.muted}>Regions: {account.regions.join(", ")}</p> : null}
      <p>{check.checked_at ? <time dateTime={check.checked_at} title={new Date(check.checked_at).toLocaleString()}>Checked {formatAgo(check.checked_at, now)}</time> : "Never checked"}</p>
      {!(account.provider in CLOUD_NAME) && <p>{counts.found} clusters{check.state === "error" && counts.found > 0 && " at the last check that worked"} · {counts.added} in OmniKrux</p>}
      {error && <p className={s.warning} role="alert">{error}</p>}
      {check.message && <p className={s.warning}>{check.message}</p>}
      {check.problems.map((problem, index) => <p className={s.warning} key={`${index}:${problem}`}>{problem}</p>)}
    </div>
    <div className={s.controls}>
      {/* aria-disabled, not disabled: a disabled button drops the keyboard focus to the page. */}
      <button type="button" data-reads aria-disabled={checking} aria-label={checking ? undefined : `Check now for ${account.name}`} onClick={() => { if (!checking) void checkNow(); }}>{checking ? "Checking…" : "Check now"}</button>
      <button type="button" disabled={checking} aria-label={`Edit ${account.name}`} onClick={onEdit}>Edit</button>
      <button type="button" disabled={checking} aria-label={`Remove ${account.name}`} onClick={onRemove}>Remove</button>
    </div>
  </li>;
}

export function AccountsSection() {
  const client = useQueryClient();
  const allowed = useCan("omnikrux", "viewer");
  const accounts = useCloudAccounts(allowed);
  const logins = useCliLogins();
  const heading = useRef<HTMLHeadingElement>(null);
  const now = useNow(30_000);
  const [connecting, setConnecting] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [removing, setRemoving] = useState<CloudAccount | null>(null);
  const target = accounts.data?.find(account => account.id === removing?.id) ?? removing;

  if (!allowed) return null; // the accounts are the hub Viewers'; nothing to say for others
  return <section className={settings.section} id="cloud-accounts" aria-labelledby="cloud-accounts-heading">
    <div className={s.sectionHead}>
      <h2 id="cloud-accounts-heading" ref={heading} tabIndex={-1}>Cloud accounts</h2>
      <button type="button" disabled={logins.isPending} onClick={() => setConnecting(true)}>Connect an account</button>
    </div>
    {!!accounts.data?.length && <p className={s.muted}>The Kubernetes app finds each account's clusters, and the Cloud app reads its resources so you can search, debug and write them as code.</p>}
    {logins.isPending && <p className={s.muted}>Checking for CLI logins…</p>}
    {logins.isError && <p className={s.warning} role="alert">{failure(logins.error)} <button type="button" data-reads onClick={() => void logins.refetch()}>Retry CLI logins</button></p>}
    <LoginsSection logins={logins.data ?? []} />
    {accounts.isPending && <p className={s.muted}>Loading cloud accounts…</p>}
    {accounts.isError && <p className={s.warning} role="alert">{failure(accounts.error)} <button type="button" data-reads onClick={() => void accounts.refetch()}>Retry accounts</button></p>}
    {accounts.data?.length === 0 && <p className={s.muted}>No cloud accounts yet. Connect one: the Kubernetes app finds its clusters, and the Cloud app reads its resources so you can search, debug and write them as code.</p>}
    {!!accounts.data?.length && <ul className={s.items} aria-label="Connected accounts">
      {accounts.data.map(account => <AccountCard key={account.id} account={account} now={now} onEdit={() => setEditing(account.id)} onRemove={() => setRemoving(account)} />)}
    </ul>}
    {connecting && <ConnectAccountDialog logins={logins.data ?? []} onClose={() => setConnecting(false)} />}
    {accounts.data?.find(a => a.id === editing) && <EditAccountDialog account={accounts.data.find(a => a.id === editing)!} onClose={() => setEditing(null)} />}
    {target && <SettingsRemovalDialog provider={accountBadge(target)}
      title={`Remove the ${CLOUD_PROVIDERS[target.provider].account} ${target.name}?`}
      onRemove={() => removeAccount(client, target.id)} onClose={() => setRemoving(null)} focusAfterRemoval={heading}>
      {target.counts.added > 0 && <p>Its {target.counts.added} {target.counts.added === 1 ? "cluster leaves" : "clusters leave"} OmniKrux too.</p>}
      <p>The Cloud app forgets this account's resources and change history. Environments in Build, their code and final snapshots stay, but cannot be planned or removed until you add this account again. Nothing changes in {CLOUD_PROVIDERS[target.provider].cloud}.</p>
    </SettingsRemovalDialog>}
  </section>;
}
