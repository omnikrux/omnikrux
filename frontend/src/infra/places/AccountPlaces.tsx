import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { ChangedNotice, GoneNotice, isChanged, isGone } from "../../api/Changed";
import { useCan } from "../../api/useCan";
import { useNow } from "../../hooks/useNow";
import { ago, providerOf, useOverview, type Account } from "../api";
import shared from "../Infra.module.css";
import { archiveUrl, loginsKey, removeRepo, repoQuery, repoKey, saveRepo, setWriteLogin, testRepo, useLogins, useRepo, type Repo } from "./api";
import Download from "./Download";
import styles from "./Places.module.css";
import ap from "../../features/settings/appPages.module.css";
import { SettingsCard } from "../../features/settings/page";
import { HowToGet } from "../../features/settings/page/HowToGet";
import { REPO, GUIDE as CLOUD_GUIDE } from "../howto";

/** The part of Cloud's Settings page about each account (its section heading is on the page): which login makes changes, and where its code is kept. */
export default function AccountPlaces() {
  const q = useOverview();
  const accounts = q.data?.accounts;
  return (
    <div className={styles.wrapper}>
      {q.isPending && <p className={shared.hint} role="status">Loading…</p>}
      {q.isError && <p className={shared.alert} data-tone="bad" role="alert">{failure(q.error)}</p>}
      {accounts?.length === 0 && <SettingsCard><p className={ap.note}>No cloud accounts. <a className={ap.link} href="#/settings/cloud-accounts">Add one in Settings</a></p></SettingsCard>}
      {accounts?.map(a => <AccountCard key={a.id} account={a} />)}
    </div>
  );
}

function AccountCard({ account }: { account: Account }) {
  return (
    <section className={`${shared.island} ${styles.account}`} aria-label={account.name}>
      <div className={styles.accountHead}>
        <h3>{account.name} <span className={shared.hint}>{providerOf(account.provider).label}</span></h3>
        <Download url={archiveUrl.account(account.id)} fileName={`${account.name}-code.zip`} label="Download all code" />
      </div>
      <LoginRow account={account} />
      <GitRow account={account} />
    </section>
  );
}

// No picker: the hub holds one login per cloud account, so any "other login" is another account and
// apply would run there. Offer one once the hub can hold two logins of the same account.
function LoginRow({ account }: { account: Account }) {
  const client = useQueryClient();
  const q = useLogins(account.id);
  const admin = useCan("infra", "admin");
  const [bad, setBad] = useState("");
  const [busy, setBusy] = useState(false);
  const l = q.data;
  const writer = l?.write_login_id ? l.choices.find(c => c.id === l.write_login_id)?.name ?? "a login the hub no longer lists" : null;
  async function reset() {
    setBusy(true);
    setBad("");
    try { client.setQueryData(loginsKey(account.id), await setWriteLogin(account.id, null)); } catch (e) { setBad(failure(e)); }
    setBusy(false);
  }
  return (
    <div className={styles.block}>
      <h4>Logins</h4>
      {q.isPending && <p className={shared.hint} role="status">Loading…</p>}
      {q.isError && <p className={shared.alert} data-tone="bad" role="alert">{failure(q.error)}</p>}
      {l && <p>Scans read with <b>{account.name}</b>. Changes (apply and Put it back) use <b>{writer ?? account.name}</b>.</p>}
      {admin && writer && <div className={styles.buttons}><button type="button" className={shared.btn} disabled={busy} onClick={() => void reset()}>Use the same login as scans</button></div>}
      {bad && <p className={shared.alert} data-tone="bad" role="alert">{bad}</p>}
    </div>
  );
}

function GitRow({ account }: { account: Account }) {
  const q = useRepo(account.id);
  const admin = useCan("infra", "admin");
  return (
    <div className={styles.block}>
      <h4>Code in Git</h4>
      {q.isPending && <p className={shared.hint} role="status">Loading…</p>}
      {q.isError && <p className={shared.alert} data-tone="bad" role="alert">{failure(q.error)}</p>}
      {q.data !== undefined && (admin ? <GitForm account={account} repo={q.data} />
        : <p className={shared.hint}>{q.data ? `Also committed to ${q.data.url}, branch ${q.data.branch}.` : "The code stays inside OmniKrux."}</p>)}
      {!admin && q.data?.error && <GitError title="The last try failed." raw={q.data.error.message} />}
    </div>
  );
}

/** Git's own words as one plain sentence; anything unknown says only that it failed. */
export function gitProblem(raw: string): string {
  if (/could not resolve host|connection (refused|timed out)|failed to connect|couldn't connect/i.test(raw)) return "No server answered at that address. Check the address.";
  if (/authentication failed|could not read (username|password)|access denied|\b40[13]\b/i.test(raw)) return "The server refused the access token. Check the token and what it may read and write.";
  if (/not found|does not appear to be a git repository|\b404\b/i.test(raw)) return "There is no repo at that address, or the token may not see it.";
  return "Git could not use the repo.";
}

function GitError({ title, raw }: { title: string; raw: string }) {
  const plain = gitProblem(raw);
  return (
    <div className={shared.alert} data-tone="bad" role="alert">
      <span><b>{title}</b> {plain}<details><summary>What Git said</summary>{raw}</details></span>
    </div>
  );
}

function GitForm({ account, repo }: { account: Account; repo: Repo | null }) {
  const client = useQueryClient();
  const now = useNow(30_000);
  const [url, setUrl] = useState(repo?.url ?? "");
  const [branch, setBranch] = useState(repo?.branch ?? "main");
  const [folder, setFolder] = useState(repo?.folder ?? "");
  const [token, setToken] = useState("");
  const [note, setNote] = useState("");
  const [bad, setBad] = useState("");
  const [problem, setProblem] = useState<unknown>(null); // a refused save: someone else changed or removed the repo first
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState(false);
  // The stamp the form was opened with moves only when this form saves or loads, never with the refresh that shows the last commit.
  const [version, setVersion] = useState(repo?.version ?? "none");

  async function run(fn: () => Promise<string>) {
    setBusy(true);
    setNote("");
    setBad("");
    setProblem(null);
    try { setNote(await fn()); } catch (e) { if (isChanged(e) || isGone(e)) setProblem(e); else setBad(failure(e)); }
    setBusy(false);
  }
  const fresh = () => client.fetchQuery({ ...repoQuery(account.id), staleTime: 0 });
  /** Show what is saved now, with its stamp. */
  const load = async () => {
    const now = await fresh();
    setUrl(now?.url ?? ""); setBranch(now?.branch ?? "main"); setFolder(now?.folder ?? ""); setToken("");
    setVersion(now?.version ?? "none"); setProblem(null);
  };
  const keepMine = async () => { const now = await fresh(); await save(now?.version ?? "none"); };
  const save = (stamp = version) => run(async () => {
    const saved = await saveRepo(account.id, { url: url.trim(), branch: branch.trim(), folder: folder.trim(), version: stamp, ...(token ? { token } : {}) });
    client.setQueryData(repoKey(account.id), saved);
    setVersion(saved.version);
    setToken("");
    // Saved is not working: ask the repo before saying the code is on its way.
    const r = await testRepo(account.id);
    if (!r.ok) throw new Error(r.message);
    return "Saved. OmniKrux is writing the code to the repo.";
  });
  const test = () => run(async () => {
    const r = await testRepo(account.id);
    if (!r.ok) throw new Error(r.message);
    return r.message;
  });
  const disconnect = () => run(async () => {
    await removeRepo(account.id);
    client.setQueryData(repoKey(account.id), null);
    setVersion("none");
    setUrl(""); setBranch("main"); setFolder(""); setToken(""); setRemoving(false);
    return "";
  });

  return (
    <form onSubmit={e => { e.preventDefault(); void save(); }}>
      <HowToGet id="repo" steps={REPO} docs={CLOUD_GUIDE} />
      {!repo && <p className={shared.hint}>The code stays inside OmniKrux. Connect a repo to also commit it there, one folder for each environment. Changes you push to that folder wait for your review before they are applied.</p>}
      <div className={styles.fields}>
        <label className={styles.fl}>Repo address (https)
          <input className={shared.field} type="url" required value={url} spellCheck={false} placeholder="https://git.example.com/me/infra.git" onChange={e => setUrl(e.target.value)} />
        </label>
        <label className={styles.fl}>Branch
          <input className={shared.field} required value={branch} spellCheck={false} onChange={e => setBranch(e.target.value)} />
        </label>
        <label className={styles.fl}>Folder in the repo (optional)
          <input className={shared.field} value={folder} spellCheck={false} onChange={e => setFolder(e.target.value)} />
        </label>
        <label className={styles.fl}>Access token
          <input className={shared.field} type="password" value={token} autoComplete="new-password" placeholder={repo ? "Empty keeps the saved one" : ""} onChange={e => setToken(e.target.value)} />
        </label>
      </div>
      <div className={styles.buttons}>
        <button type="submit" className={`${shared.btn} ${shared.btnPrimary}`} disabled={busy}>{repo ? "Save" : "Connect"}</button>
        {repo && <button type="button" className={shared.btn} disabled={busy} onClick={() => void test()}>Test the connection</button>}
        {repo && (
          <button type="button" className={`${shared.btn} ${removing ? styles.armed : shared.btnGhost}`} disabled={busy}
            onBlur={() => setRemoving(false)} onKeyDown={e => { if (e.key === "Escape") setRemoving(false); }}
            onClick={() => (removing ? void disconnect() : setRemoving(true))}>
            {removing ? "Press again to disconnect" : "Disconnect"}
          </button>
        )}
      </div>
      {removing && <p className={shared.hint} role="status">The code stays inside OmniKrux and in the repo. OmniKrux stops committing and reading it.</p>}
      <p role="status">{note}</p>
      <ChangedNotice error={problem} onLoad={() => void load()} onKeep={() => void keepMine()} busy={busy} reread={fresh} />
      <GoneNotice on={isGone(problem)} onClose={() => void load()} />
      {bad && <GitError title="That did not work." raw={bad} />}
      {repo?.error && repo.error.message !== bad && <GitError title="The last try failed." raw={repo.error.message} />}
      {repo && (
        <p className={shared.hint}>
          {repo.last_commit ? <>Last commit <code>{repo.last_commit.sha.slice(0, 8)}</code> {ago(repo.last_commit.at, now)}: {repo.last_commit.message}</> : "No commit yet."}
          {repo.last_pull_at && ` Read ${ago(repo.last_pull_at, now)}.`}
        </p>
      )}
    </form>
  );
}
