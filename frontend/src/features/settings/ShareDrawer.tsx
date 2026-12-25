import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getAccountPeople, getAccounts, handOverAccount, HubError, putShares, words, type Account, type Share } from "./api/hubAccounts";
import { ChangedNotice, GoneNotice, isChanged, isGone } from "../../api/Changed";
import { Drawer } from "./Drawer";
import s from "./HubSettings.module.css";

const key = (x: Share) => `${x.kind}:${x.id}`;
/** What the sharing form starts from: the full list, then the busy-only one. */
const listed = (as: Account[]): Share[] => {
  // A pair holds the list on its calendar half, never on the mailbox; full wins over busy.
  const all = [...as.flatMap(a => a.shared_with ?? []), ...as.flatMap(a => (a.busy_with ?? []).map(x => ({ ...x, level: "busy" as const })))];
  return all.filter((x, i) => all.findIndex(y => key(y) === key(x)) === i);
};

/** Who else may use an account (people, or single sign-on groups), and handing it to its real owner. Only the owner opens it; a mailbox and its calendar from one connect change together. */
export function ShareDrawer({ accounts, onClose, onChanged }: { accounts: Account[]; onClose: () => void; onChanged: () => void }) {
  const account = accounts[0];
  const people = useQuery({ queryKey: ["hub", "account-people"], queryFn: getAccountPeople, retry: false });
  const [shares, setShares] = useState<Share[]>(listed(accounts));
  const [pick, setPick] = useState("");
  const [group, setGroup] = useState("");
  const [owner, setOwner] = useState("");
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [handed, setHanded] = useState<string[]>([]);
  const [error, setError] = useState<unknown>(null);
  // The stamp each account's list was opened with: a refresh of the page never moves it.
  const [versions, setVersions] = useState<Record<string, string | null | undefined>>(() => Object.fromEntries(accounts.map(a => [a.id, a.version])));
  const picker = useRef<HTMLSelectElement>(null);
  const name = (x: Share) => x.kind === "group" ? `Group ${x.id}` : people.data?.users.find(u => u.id === x.id)?.name ?? "A person no longer in OmniKrux";
  const add = (x: Share) => { if (x.id && !shares.some(y => key(y) === key(x))) setShares([...shares, x]); };
  const others = people.data?.users.filter(u => u.id !== people.data?.me) ?? [];
  const chosen = () => { const [kind, ...rest] = pick.split(":"); add({ kind: kind as Share["kind"], id: rest.join(":") }); setPick(""); };
  const target = others.find(u => u.id === owner);
  const canBusy = accounts.some(a => a.provider !== "imap"); // only a calendar can be shared as busy times
  const setLevel = (x: Share, level: "full" | "busy") => setShares(shares.map(y => key(y) === key(x) ? { ...y, level } : y));

  /** One by one, so a retry after a half done pair skips the account that is no longer ours. */
  async function handOver(to: string) {
    for (const a of accounts.filter(x => !handed.includes(x.id))) { await handOverAccount(a.id, to); setHanded(h => [...h, a.id]); }
  }
  async function run(act: () => Promise<unknown>) {
    setBusy(true); setError(null);
    try { await act(); onChanged(); onClose(); } catch (err) { setError(err); } finally { setBusy(false); }
  }
  /** Each account of the pair is saved on its own stamp; one that went through keeps its new stamp, so a retry is not refused for it. */
  const refused = useRef<string | null>(null); // the account whose save was refused, so "Load" shows that one's list
  async function saveShares(use: Record<string, string | null | undefined> = versions) {
    setBusy(true); setError(null);
    const done = await Promise.allSettled(accounts.map(a => putShares(a.id, a.provider === "imap" ? shares.filter(x => x.level !== "busy") : shares, use[a.id])));
    setVersions(Object.fromEntries(accounts.map((a, i) => { const r = done[i]; return [a.id, r.status === "fulfilled" ? r.value.version : use[a.id]]; })));
    const bad = done.find(r => r.status === "rejected");
    refused.current = bad ? accounts[done.indexOf(bad)].id : null;
    if (done.some(r => r.status === "fulfilled")) onChanged();
    if (bad) setError(bad.reason); else onClose();
    setBusy(false);
  }
  /** A finished fresh read, never an old copy; says so when it cannot be had or the account is gone. */
  async function fresh(): Promise<Account[]> {
    const now = (await getAccounts()).filter(a => accounts.some(x => x.id === a.id));
    if (now.length < accounts.length) throw new HubError(404, "Deleted");
    return now;
  }
  async function loadSaved() {
    setBusy(true);
    try {
      const now = await fresh();
      setShares(listed(now));
      setVersions(Object.fromEntries(now.map(a => [a.id, a.version])));
      setError(null);
      picker.current?.focus();
    } catch (err) { setError(err); }
    setBusy(false);
  }
  async function keepMine() {
    setBusy(true);
    let now: Account[];
    try { now = await fresh(); } catch (err) { setError(err); setBusy(false); return; }
    setBusy(false);
    picker.current?.focus();
    await saveShares(Object.fromEntries(now.map(a => [a.id, a.version])));
  }
  return <Drawer title={`Share ${account.address}`} hint="People you share with can read and use it in Email and Calendar. Only you can change or remove it." onClose={onClose}>
    {people.isError && <p className={s.err} role="alert">{words(people.error)}</p>}
    <div className={s.form}>
      {shares.length === 0 ? <p className={s.sm}>Not shared. Only you can use it.</p>
        : <ul className={s.chips} aria-label="Shared with">{shares.map(x => <li key={key(x)} className={s.chip}>{name(x)}
          {canBusy && <select aria-label={`What ${name(x)} sees`} value={x.level === "busy" ? "busy" : "full"} onChange={e => setLevel(x, e.target.value as "full" | "busy")}>
            <option value="full">Everything</option><option value="busy">Only when I am busy</option></select>}
          <button type="button" className={s.btn} aria-label={`Stop sharing with ${name(x)}`} onClick={() => setShares(shares.filter(y => key(y) !== key(x)))}>Remove</button></li>)}</ul>}
      {shares.some(x => x.level === "busy") && <p className={s.sm}>They see that you are busy, not why.</p>}
      <div className={s.inline}>
        <label className={s.field}>Add a person or group
        <select ref={picker} value={pick} onChange={e => setPick(e.target.value)}>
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
      <button type="button" className={s.primary} disabled={busy} onClick={() => void saveShares()}>{busy ? "Saving…" : "Save sharing"}</button>
      <ChangedNotice error={error} busy={busy} onLoad={() => void loadSaved()} onKeep={() => void keepMine()} />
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
    <GoneNotice on={isGone(error)} onClose={onClose} />
    {error !== null && !isChanged(error) && !isGone(error) && <p className={s.err} role="alert">{words(error)}</p>}
  </Drawer>;
}
