import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import type { CloudAccount } from "../../api/types";
import { useCan } from "../../api/useCan";
import { useInstalled } from "../shell/installedApps";
import { checkAccount, removeAccount, useCliLogins, useCloudAccounts } from "../../api/useCloud";
import { useNow } from "../../hooks/useNow";
import { CLOUD_NAME, ProviderBadge } from "../territories/ProviderBadge";
import { formatAgo } from "../territories/model";
import { ConnectAccountDialog } from "./ConnectAccountDialog";
import { EditAccountDialog } from "./EditAccountDialog";
import { LoginsSection } from "./LoginsSection";
import { SettingsRemovalDialog } from "./RemoveClusterDialog";
import { CLOUD_PROVIDERS, connectAsked, connectDone } from "./cloudProviders";
import s from "./CloudSettings.module.css";
import h from "./HubSettings.module.css";
import { RowMenu, SettingsCard, SettingsPage, SettingsSection, pageStyles as ps } from "./page";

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

  return <div role="listitem" className={ps.row}>
    <div className={ps.who}>
      <ProviderBadge provider={accountBadge(account)} />
      <div>
        <b>{account.name}</b>
        <small>{[account.principal, source, account.regions?.length ? `Regions: ${account.regions.join(", ")}` : null].filter(Boolean).join(" · ")}</small>
        <small>{check.checked_at ? <time dateTime={check.checked_at} title={new Date(check.checked_at).toLocaleString()}>Checked {formatAgo(check.checked_at, now)}</time> : "Never checked"}
          {!(account.provider in CLOUD_NAME) && ` · ${counts.found} ${counts.found === 1 ? "cluster" : "clusters"} found${check.state === "error" && counts.found > 0 ? " at the last check that worked" : ""}, ${counts.added} added to OmniKrux`}</small>
        {error && <small className={h.warnText} role="alert">{error}</small>}
        {check.message && <small className={h.warnText}>{check.message}</small>}
        {check.problems.map((problem, index) => <small className={h.warnText} key={`${index}:${problem}`}>{problem}</small>)}
      </div>
    </div>
    <span className={ps.control}>
      {/* aria-disabled, not disabled: a disabled button drops the keyboard focus to the page. */}
      <button type="button" data-reads aria-disabled={checking} aria-label={checking ? undefined : `Check now for ${account.name}`} onClick={() => { if (!checking) void checkNow(); }}>{checking ? "Checking…" : "Check now"}</button>
      <RowMenu name={account.name} items={[
        { id: "edit", label: "Edit", disabled: checking, onSelect: onEdit },
        { id: "remove", label: "Remove", danger: true, divider: true, disabled: checking, onSelect: onRemove },
      ]} />
    </span>
  </div>;
}

export function AccountsSection() {
  const kubeInstalled = useInstalled().has("kubernetes");
  const client = useQueryClient();
  const allowed = useCan("omnikrux", "viewer");
  const accounts = useCloudAccounts(allowed);
  const logins = useCliLogins();
  const heading = useRef<HTMLHeadingElement>(null);
  const now = useNow(30_000);
  // Cloud's first page sends people here with a provider chosen; once connected they get a way back.
  const [asked, setAsked] = useState(connectAsked);
  useEffect(connectDone, []); // the choice is for one visit; leaving without closing must not reopen the dialog later
  const [connecting, setConnecting] = useState(false);
  const [fromCloud, setFromCloud] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [removing, setRemoving] = useState<CloudAccount | null>(null);
  const target = accounts.data?.find(account => account.id === removing?.id) ?? removing;

  if (!allowed) return null; // the accounts are the hub Viewers'; nothing to say for others
  return <div id="cloud-accounts" role="group" aria-label="Cloud accounts" ref={heading} tabIndex={-1} className={ps.focus}>
    <SettingsPage title="Cloud accounts" hint="The Kubernetes app finds each account's clusters, and the Cloud app reads its resources so you can search, debug and write them as code."
      action={(accounts.data ? accounts.data.length > 0 : accounts.isError) ? <button type="button" className={h.primary} disabled={logins.isPending} onClick={() => setConnecting(true)}>Connect an account</button> : undefined}>
    {fromCloud && <p className={s.muted} role="status">Connected. <a href="#/infra">Back to Cloud</a></p>}
    <SettingsSection title="Connected accounts">
      <SettingsCard padded={false}>
        {accounts.isPending && <p className={s.muted} role="status">Loading cloud accounts…</p>}
        {accounts.isError && <p className={s.warning} role="alert">{failure(accounts.error)} <button type="button" data-reads onClick={() => void accounts.refetch()}>Retry accounts</button></p>}
        {accounts.data?.length === 0 && <div className={ps.empty}><p>No cloud accounts yet.{kubeInstalled ? " Connect one and the Kubernetes app finds its clusters." : ""}</p>
          <button type="button" className={h.primary} disabled={logins.isPending} onClick={() => setConnecting(true)}>Connect an account</button></div>}
        {!!accounts.data?.length && <div role="list" aria-label="Connected accounts">
          {accounts.data.map(account => <AccountCard key={account.id} account={account} now={now} onEdit={() => setEditing(account.id)} onRemove={() => setRemoving(account)} />)}
        </div>}
      </SettingsCard>
    </SettingsSection>
    {logins.isPending && <p className={s.muted}>Checking for CLI logins…</p>}
    {logins.isError && <p className={s.warning} role="alert">{failure(logins.error)} <button type="button" data-reads onClick={() => void logins.refetch()}>Retry CLI logins</button></p>}
    <LoginsSection logins={logins.data ?? []} />
    {(connecting || asked) && !logins.isPending && <ConnectAccountDialog logins={logins.data ?? []} initial={asked ?? undefined}
      onConnected={() => setFromCloud(!!asked)} onClose={() => { connectDone(); setAsked(null); setConnecting(false); }} />}
    {accounts.data?.find(a => a.id === editing) && <EditAccountDialog account={accounts.data.find(a => a.id === editing)!} onClose={() => setEditing(null)} />}
    {target && <SettingsRemovalDialog provider={accountBadge(target)}
      title={`Remove the ${CLOUD_PROVIDERS[target.provider].account} ${target.name}?`}
      onRemove={() => removeAccount(client, target.id)} onClose={() => setRemoving(null)} focusAfterRemoval={heading}>
      {target.counts.added > 0 && <p>Its {target.counts.added} {target.counts.added === 1 ? "cluster leaves" : "clusters leave"} OmniKrux too.</p>}
      <p>The Cloud app forgets this account's resources and change history. Environments in Build, their code and final snapshots stay, but cannot be planned or removed until you add this account again. Nothing changes in {CLOUD_PROVIDERS[target.provider].cloud}.</p>
    </SettingsRemovalDialog>}
    </SettingsPage>
  </div>;
}
