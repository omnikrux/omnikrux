import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { useNow } from "../../hooks/useNow";
import { ago, providerOf, useOverview, type Account } from "../api";
import shared from "../Infra.module.css";
import { archiveUrl, loginsKey, removeRepo, repoKey, saveRepo, setWriteLogin, testRepo, useLogins, useRepo, type Repo } from "./api";
import Download from "./Download";
import styles from "./Places.module.css";

const WRITE_HINT: Record<string, string> = {
  aws: "a policy for the services you build, such as PowerUserAccess",
  azure: "the Contributor role on the resource groups you build in",
  gcp: "the Editor role on the projects you build in",
  oci: "a policy that can manage resources in the compartments you build in",
};

/** The part of Cloud's Settings tab about each account: which login makes changes, and where its code is kept. */
export default function AccountPlaces() {
  const q = useOverview();
  const accounts = q.data?.accounts;
  return (
    <section aria-labelledby="cloud-places" className={styles.wrapper}>
      <h2 id="cloud-places">Logins and code</h2>
      <p>For each cloud account: which login makes changes, and whether OmniKrux also keeps its code in your Git.</p>
      {q.isPending && <p className={shared.hint} role="status">Loading…</p>}
      {q.isError && <p className={shared.alert} data-tone="bad" role="alert">{failure(q.error)}</p>}
      {accounts?.length === 0 && <p className={shared.hint}>No cloud accounts. <a href="#/settings/kubernetes">Add one in Settings</a></p>}
      {accounts?.map(a => <AccountCard key={a.id} account={a} />)}
    </section>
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

function LoginRow({ account }: { account: Account }) {
  const client = useQueryClient();
  const q = useLogins(account.id);
  const [note, setNote] = useState("");
  const [bad, setBad] = useState("");
  const [busy, setBusy] = useState(false);
  const l = q.data;
  const writer = l?.choices.find(c => c.id === l.write_login_id)?.name;
  async function change(value: string) {
    setBusy(true);
    setNote("");
    setBad("");
    try {
      client.setQueryData(loginsKey(account.id), await setWriteLogin(account.id, value || null));
      setNote("Saved");
    } catch (e) { setBad(failure(e)); }
    setBusy(false);
  }
  return (
    <div className={styles.block}>
      <h4>Logins</h4>
      {q.isPending && <p className={shared.hint} role="status">Loading…</p>}
      {q.isError && <p className={shared.alert} data-tone="bad" role="alert">{failure(q.error)}</p>}
      {l && <>
        <p>Scans read with <b>{account.name}</b>. Changes (apply and Put it back) use <b>{writer ?? account.name}</b>{l.write_login_id && !writer ? " (a login the hub no longer lists)" : ""}.</p>
        <label className={styles.fl}>Login for changes
          <select className={shared.field} value={l.write_login_id ?? ""} disabled={busy} onChange={e => void change(e.target.value)}>
            <option value="">The same login as scans</option>
            {l.choices.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
            {l.write_login_id && !writer && <option value={l.write_login_id}>Missing login</option>}
          </select>
        </label>
        <p className={shared.hint}>
          A separate login keeps scans read only: give it {WRITE_HINT[account.provider] ?? "write access to what you build"}.
          {l.choices.length === 0 && <> <a href="#/settings/kubernetes">Add another {providerOf(account.provider).label} login</a> to pick one.</>}
        </p>
        <p role="status">{note}</p>
        {bad && <p className={shared.alert} data-tone="bad" role="alert">{bad}</p>}
      </>}
    </div>
  );
}

function GitRow({ account }: { account: Account }) {
  const q = useRepo(account.id);
  return (
    <div className={styles.block}>
      <h4>Code in Git</h4>
      {q.isPending && <p className={shared.hint} role="status">Loading…</p>}
      {q.isError && <p className={shared.alert} data-tone="bad" role="alert">{failure(q.error)}</p>}
      {q.data !== undefined && <GitForm key={q.data?.connected_at ?? "new"} account={account} repo={q.data} />}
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
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState(false);

  async function run(fn: () => Promise<string>) {
    setBusy(true);
    setNote("");
    setBad("");
    try { setNote(await fn()); } catch (e) { setBad(failure(e)); }
    setBusy(false);
  }
  const save = () => run(async () => {
    client.setQueryData(repoKey(account.id), await saveRepo(account.id, { url: url.trim(), branch: branch.trim(), folder: folder.trim(), ...(token ? { token } : {}) }));
    setToken("");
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
    return "";
  });

  return (
    <form onSubmit={e => { e.preventDefault(); void save(); }}>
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
      {bad && <p className={shared.alert} data-tone="bad" role="alert">{bad}</p>}
      {repo?.error && <p className={shared.alert} data-tone="bad" role="alert"><span><b>The last try failed.</b> {repo.error.message}</span></p>}
      {repo && (
        <p className={shared.hint}>
          {repo.last_commit ? <>Last commit <code>{repo.last_commit.sha.slice(0, 8)}</code> {ago(repo.last_commit.at, now)}: {repo.last_commit.message}</> : "No commit yet."}
          {repo.last_pull_at && ` Read ${ago(repo.last_pull_at, now)}.`}
        </p>
      )}
    </form>
  );
}
