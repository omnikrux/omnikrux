import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getAccountPeople, handOverAccount, putShares, words, type Account, type Share } from "./api/hubAccounts";
import { Drawer } from "./Drawer";
import s from "./HubSettings.module.css";

const key = (x: Share) => `${x.kind}:${x.id}`;

/** Who else may use an account (people, or single sign-on groups), and handing it to its real owner. Only the owner opens it; a mailbox and its calendar from one connect change together. */
export function ShareDrawer({ accounts, onClose, onChanged }: { accounts: Account[]; onClose: () => void; onChanged: () => void }) {
  const account = accounts[0];
  const people = useQuery({ queryKey: ["hub", "account-people"], queryFn: getAccountPeople, retry: false });
  const [shares, setShares] = useState<Share[]>(account.shared_with ?? []);
  const [pick, setPick] = useState("");
  const [group, setGroup] = useState("");
  const [owner, setOwner] = useState("");
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [handed, setHanded] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const name = (x: Share) => x.kind === "group" ? `Group ${x.id}` : people.data?.users.find(u => u.id === x.id)?.name ?? "A person no longer in OmniKrux";
  const add = (x: Share) => { if (x.id && !shares.some(y => key(y) === key(x))) setShares([...shares, x]); };
  const others = people.data?.users.filter(u => u.id !== people.data?.me) ?? [];
  const chosen = () => { const [kind, ...rest] = pick.split(":"); add({ kind: kind as Share["kind"], id: rest.join(":") }); setPick(""); };
  const target = others.find(u => u.id === owner);

  /** One by one, so a retry after a half done pair skips the account that is no longer ours. */
  async function handOver(to: string) {
    for (const a of accounts.filter(x => !handed.includes(x.id))) { await handOverAccount(a.id, to); setHanded(h => [...h, a.id]); }
  }
  async function run(act: () => Promise<unknown>) {
    setBusy(true); setError(null);
    try { await act(); onChanged(); onClose(); } catch (err) { setError(words(err)); } finally { setBusy(false); }
  }
  return <Drawer title={`Share ${account.address}`} hint="People you share with can read and use it in Email and Calendar. Only you can change or remove it." onClose={onClose}>
    {people.isError && <p className={s.err} role="alert">{words(people.error)}</p>}
    <div className={s.form}>
      {shares.length === 0 ? <p className={s.sm}>Not shared. Only you can use it.</p>
        : <ul className={s.chips} aria-label="Shared with">{shares.map(x => <li key={key(x)} className={s.chip}>{name(x)}
          <button type="button" className={s.btn} aria-label={`Stop sharing with ${name(x)}`} onClick={() => setShares(shares.filter(y => key(y) !== key(x)))}>Remove</button></li>)}</ul>}
      <div className={s.inline}>
        <label className={s.field}>Add a person or group
        <select value={pick} onChange={e => setPick(e.target.value)}>
          <option value="">Choose…</option>
          {others.length > 0 && <optgroup label="People">{others.map(u => <option key={u.id} value={`user:${u.id}`}>{u.name}</option>)}</optgroup>}
          {(people.data?.groups.length ?? 0) > 0 && <optgroup label="Groups">{people.data!.groups.map(g => <option key={g} value={`group:${g}`}>{g}</option>)}</optgroup>}
        </select>
        </label>
        <button type="button" className={s.btn} disabled={!pick} onClick={chosen}>Add</button>
      </div>
      <form className={s.inline} onSubmit={e => { e.preventDefault(); add({ kind: "group", id: group.trim() }); setGroup(""); }}>
        <label className={s.field}>Or a group name from single sign-on<input value={group} maxLength={200} onChange={e => setGroup(e.target.value)} /></label>
        <button type="submit" className={s.btn} disabled={!group.trim()}>Add group</button>
      </form>
      <button type="button" className={s.primary} disabled={busy} onClick={() => void run(() => Promise.all(accounts.map(a => putShares(a.id, shares))))}>{busy ? "Saving…" : "Save sharing"}</button>
    </div>
    <div className={s.form}>
      <label className={s.field}>Hand over to
        <select value={owner} onChange={e => { setOwner(e.target.value); setSure(false); }}>
          <option value="">Choose a person…</option>
          {others.map(u => <option key={u.id} value={u.id}>{u.name}</option>)}
        </select>
        <small>The account becomes theirs. You lose it unless they share it back.</small>
      </label>
      {target && !sure && <button type="button" className={s.btn} onClick={() => setSure(true)}>Hand over</button>}
      {target && sure && <p className={s.note}>Hand {account.address} over to {target.name}? <button type="button" className={s.primary} disabled={busy} autoFocus onClick={() => void run(() => handOver(target.id))}>Hand over to {target.name}</button></p>}
    </div>
    {error && <p className={s.err} role="alert">{error}</p>}
  </Drawer>;
}
