import { useEffect, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { deleteEmpty, failure, getJson, patchJson, postJson, putJson } from "../api/http";
import { useMe } from "../api/session";
import { canDo } from "../api/useCan";
import { ago } from "../features/shell/NoticeBell";
import { useConfirm } from "../features/shell/ReviewSheet";
import { usePeople } from "../features/settings/access/data";
import h from "../features/settings/HubSettings.module.css";
import v from "../features/settings/SettingsView.module.css";
import { tokens, useProviders, type ModelInfo, type Prov } from "./api";
import { Connect } from "./Connect";
import x from "./Settings.module.css";

const KINDS: [string, string][] = [["openai_compatible", "OpenAI compatible"], ["anthropic", "Anthropic"], ["ollama", "Ollama"], ["lmstudio", "LM Studio"], ["llamacpp", "llama.cpp"]];
interface Rules { personal_keys: boolean; team_instructions: string; retention_days: number }
interface Used { month: string; usage: { provider_id: string; person?: string; tokens: number; estimated: boolean }[] }
/** Where it runs: the server's `reach` (machine, network or remote) when it sends one, else from the address: a loopback address is this machine whatever the boxes say. */
export const whereIs = (p: { base_url: string; local: boolean; on_network: boolean; reach?: string }) => {
  if (p.reach) return p.reach === "machine" ? "This machine" : p.reach === "network" ? "Your own network" : "Remote service";
  const h = host(p.base_url).replace(/:\d+$/, "").replace(/^\[|\]$/g, "");
  return p.local || h === "localhost" || h === "::1" || h.startsWith("127.") ? "This machine" : p.on_network ? "Your own network" : "Remote service";
};
const host = (u: string) => { try { return new URL(u).host; } catch { return u; } };

export function AssistantSettings() {
  const me = useMe().data, admin = canDo(me?.grants ?? [], "assistant", "admin");
  const prov = useProviders();
  return <div>
    {prov.isError ? <p role="alert" className={h.err}>The providers could not be read. {failure(prov.error)}</p> : null}
    <Providers admin={admin} personalKeys={prov.data?.personal_keys ?? false} list={prov.data?.providers ?? []} loading={prov.isPending} />
    <Usage admin={admin} list={prov.data?.providers ?? []} />
    {admin && <Rules />}
    <Mine />
    <Connect />
  </div>;
}

function useDo() {
  const qc = useQueryClient(), [problem, setProblem] = useState<string | null>(null);
  const run = async (f: () => Promise<unknown>) => { setProblem(null); try { await f(); } catch (e) { setProblem(failure(e)); return false; } await qc.invalidateQueries({ queryKey: ["assistant"] }); return true; };
  return { run, problem, note: problem && <p role="alert" className={h.err}>{problem}</p> };
}

function Providers({ admin, personalKeys, list, loading }: { admin: boolean; personalKeys: boolean; list: Prov[]; loading: boolean }) {
  const [adding, setAdding] = useState(false);
  return <section className={v.section} aria-labelledby="as-prov">
    <div className={v.sh}><h2 id="as-prov">Providers</h2>{(admin || personalKeys) && !adding && <button type="button" className={`${h.btn} ${v.push}`} onClick={() => setAdding(true)}>Add a provider</button>}</div>
    <p className={v.lede}>A provider is where the assistant's questions go. Each one is checked when you add it, and says which models it found and what they can do.</p>
    {adding && <AddProvider admin={admin} personalKeys={personalKeys} onDone={() => setAdding(false)} />}
    {loading ? <p className={v.notice} role="status">Reading providers…</p> : list.length === 0 ? <p className={v.notice}>No provider yet. Add one to turn the assistant on.</p>
      : <div className={`${h.cards} ${x.cards}`}>{list.map(p => <ProviderCard key={p.id} p={p} admin={admin} />)}</div>}
  </section>;
}

const LOCAL: Record<string, string> = { ollama: "http://localhost:11434", lmstudio: "http://localhost:1234/v1", llamacpp: "http://localhost:8080/v1" };

function AddProvider({ admin, personalKeys, onDone }: { admin: boolean; personalKeys: boolean; onDone: () => void }) {
  const { run, note } = useDo();
  const [f, setF] = useState({ kind: "openai_compatible", name: "", base_url: "", key: "", scope: admin ? "team" : "personal", local: false, on_network: false });
  const set = (k: string, val: unknown) => setF(x => ({ ...x, [k]: val }));
  const [busy, setBusy] = useState(false);
  const [tried, setTried] = useState(false);
  const miss = { name: !f.name.trim(), base_url: !f.base_url.trim() };
  const submit = async () => { setTried(true); if (miss.name || miss.base_url) return; setBusy(true); const ok = await run(() => postJson("/api/assistant/providers", { ...f, key: f.key || undefined, cap_per: "everyone" })); setBusy(false); if (ok) onDone(); };
  return <form className={`${h.form} ${x.form}`} noValidate onSubmit={e => { e.preventDefault(); void submit(); }} aria-label="Add a provider">
    <label className={h.field}>Kind<select value={f.kind} onChange={e => setF(o => ({ ...o, kind: e.target.value, local: admin && o.scope === "team" && e.target.value in LOCAL, on_network: false }))}>{KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
    <label className={h.field}>Name<input required aria-describedby="as-name-help" aria-invalid={tried && miss.name} maxLength={80} value={f.name} onChange={e => set("name", e.target.value)} placeholder="Team model" />{tried && miss.name && <small id="as-name-help" className={x.bad}>Give it a name, so you can tell providers apart.</small>}</label>
    <label className={h.field}>Address<input required type="url" aria-describedby="as-url-help" aria-invalid={tried && miss.base_url} value={f.base_url} onChange={e => set("base_url", e.target.value)} placeholder={LOCAL[f.kind] ?? "https://api.example.com/v1"} />{tried && miss.base_url && <small id="as-url-help" className={x.bad}>Type the address of the server, for example {LOCAL[f.kind] ?? "https://api.example.com/v1"}.</small>}</label>
    <label className={h.field}>Key<input aria-label="Key" type="password" autoComplete="off" value={f.key} onChange={e => set("key", e.target.value)} /><small>Stored encrypted. Leave empty for a model that needs none.</small></label>
    {admin && personalKeys && <label className={h.field}>For<select value={f.scope} onChange={e => set("scope", e.target.value)}><option value="team">Everyone on the team</option><option value="personal">Only me</option></select></label>}
    {admin && f.scope === "team" && <><label className={h.keep}><span><input type="checkbox" checked={f.local} onChange={e => set("local", e.target.checked)} /> Runs on this machine</span><small>The server runs on the computer where OmniKrux runs.</small></label>
      <label className={h.keep}><span><input type="checkbox" checked={f.on_network} onChange={e => set("on_network", e.target.checked)} /> Runs on your own network</span><small>The server is another computer you control, on a network you trust.</small></label></>}
    {note}
    <div className={h.foot}><span /><button type="button" className={h.btn} onClick={onDone}>Cancel</button><button type="submit" className={h.primary} disabled={busy}>{busy ? "Checking…" : "Add and check"}</button></div>
  </form>;
}

function ProviderCard({ p, admin }: { p: Prov; admin: boolean }) {
  const { run, note } = useDo(), [ask, sheet] = useConfirm(), me = useMe().data?.user, people = usePeople(admin);
  const owner = p.owner && p.owner === me?.id ? "Only you" : `Personal, ${people.data?.users?.find(u => u.id === p.owner)?.name || "another person"}`;
  const mayEdit = p.scope === "team" ? admin : true;
  const [cap, setCap] = useState(p.cap_tokens?.toString() ?? ""), [per, setPer] = useState(p.cap_per);
  const bad = p.check_error;
  async function consent(on: boolean) {
    if (on && !await ask({ title: `Send mail and calendar data to ${p.name}?`, text: `${p.name} at ${host(p.base_url)} would receive the text of mail and calendar items the assistant reads for you: subjects, senders, times and the parts it quotes. ${p.local || p.on_network ? "It runs on your own machine or network." : "It is a remote service, so that data leaves your network."} You can turn this off again at any time.`, confirmLabel: `Send mail and calendar data to ${p.name}`, cancelLabel: "Keep it off" })) return;
    await run(() => putJson(`/api/assistant/providers/${encodeURIComponent(p.id)}/consent`, { given: on }));
  }
  return <article className={`${h.card} ${x.card}`} aria-label={p.name}>
    <div className={h.top}><div className={h.who}><strong>{p.name}</strong><span>{KINDS.find(k => k[0] === p.kind)?.[1] ?? p.kind} at {host(p.base_url)}</span></div>
      <span className={`${h.chip} ${bad ? h.bad : p.enabled ? h.ok : h.warn}`}>{bad ? "Not reachable" : p.enabled ? "On" : "Off"}</span></div>
    <p className={h.sm}>{p.scope === "team" ? "For the team" : owner}. {whereIs(p)}.{p.has_key ? ` Key ending ${p.key_last4}.` : " No key."}</p>
    <p className={h.sm} role="status">{bad ? `Check failed: ${bad}` : p.checked_at ? `Checked ${ago(p.checked_at, Date.now())}.` : "Not checked yet."}</p>
    {p.models.length > 0 && <ul className={h.chips} aria-label={`Models of ${p.name}`}>{p.models.map(m => <Model key={m.id} p={p} m={m} edit={mayEdit} />)}</ul>}
    {!bad && <label className={h.keep}><span><input type="checkbox" checked={p.mail_consent !== null} disabled={!mayEdit} onChange={e => void consent(e.target.checked)} /> Send mail and calendar data to {p.name}</span>
      {p.mail_consent && <small>Allowed by {p.mail_consent.by} {ago(p.mail_consent.at, Date.now())}.</small>}</label>}
    {mayEdit && p.scope === "team" && <form className={`${h.inline} ${x.wrap}`} onSubmit={e => { e.preventDefault(); void run(() => patchJson(`/api/assistant/providers/${encodeURIComponent(p.id)}`, cap ? { cap_tokens: Number(cap), cap_per: per } : { clear_cap: true, cap_per: per })); }}>
      <label className={h.field}>Monthly cap in tokens (optional)<input type="number" min={1} value={cap} onChange={e => setCap(e.target.value)} /></label>
      <label className={h.field}>Counted<select value={per} onChange={e => setPer(e.target.value as Prov["cap_per"])}><option value="everyone">For everyone together</option><option value="person">Per person</option></select></label>
      <button type="submit" className={h.btn}>Save cap</button></form>}
    {note}
    {mayEdit && <div className={h.foot}><span />
      <button type="button" className={h.btn} onClick={() => void run(() => postJson(`/api/assistant/providers/${encodeURIComponent(p.id)}/check`))}>Check again</button>
      <button type="button" className={h.btn} onClick={() => void run(() => patchJson(`/api/assistant/providers/${encodeURIComponent(p.id)}`, { enabled: !p.enabled }))}>{p.enabled ? "Turn off" : "Turn on"}</button>
      <button type="button" className={h.btn} onClick={async () => { if (await ask({ title: `Remove ${p.name}?`, text: "The assistant stops using it. Conversations stay.", confirmLabel: "Remove", danger: true })) await run(() => deleteEmpty(`/api/assistant/providers/${encodeURIComponent(p.id)}`)); }}>Remove</button></div>}
    {sheet}
  </article>;
}

const TOOLS: Record<string, string> = { native: "tools", prompted: "tools by prompt", none: "no tools" };
function Model({ p, m, edit }: { p: Prov; m: ModelInfo; edit: boolean }) {
  const { run } = useDo();
  return <li className={h.chip}>{m.id}: {TOOLS[m.tools]}{m.context ? `, ${tokens(m.context)} context` : ""}{m.overridden ? " (set by you)" : ""}
    {edit && <select aria-label={`Tools for ${m.id}`} value={m.tools} onChange={e => void run(() => putJson(`/api/assistant/providers/${encodeURIComponent(p.id)}/models/${encodeURIComponent(m.id)}/override`, { tools: e.target.value }))}>
      <option value="native">Native tools</option><option value="prompted">Tools by prompt</option><option value="none">No tools</option></select>}</li>;
}

function Usage({ admin, list }: { admin: boolean; list: Prov[] }) {
  const mine = useQuery({ queryKey: ["assistant", "usage"], queryFn: ({ signal }) => getJson<Used>("/api/assistant/usage", signal), retry: false });
  const all = useQuery({ queryKey: ["assistant", "usage-all"], enabled: admin, queryFn: ({ signal }) => getJson<Used>("/api/assistant/usage/all", signal), retry: false });
  const people = usePeople(admin);
  const name = (id: string) => list.find(p => p.id === id)?.name ?? id;
  const who = (id: string) => people.data?.users.find(u => u.id === id)?.name || id;
  const rows = (admin ? all.data : mine.data)?.usage ?? [];
  return <section className={v.section} aria-labelledby="as-use">
    <div className={v.sh}><h2 id="as-use">Usage this month</h2></div>
    {(admin ? all : mine).isError ? <p role="alert" className={h.err}>Usage could not be read.</p> : (admin ? all : mine).isPending ? <p className={v.notice} role="status">Reading the usage…</p> : rows.length === 0 ? <p className={v.notice}>Nothing used yet this month.</p>
      : <ul className={v.group}>{rows.map((r, i) => <li key={i} className={v.line}><div className={v.lab}>{name(r.provider_id)}{r.person && <small>{who(r.person)}</small>}</div><span className={v.val}>{r.estimated ? "about " : ""}{tokens(r.tokens)} tokens</span></li>)}</ul>}
  </section>;
}

function Rules() {
  const { run, note } = useDo();
  const rules = useQuery({ queryKey: ["assistant", "settings"], queryFn: ({ signal }) => getJson<Rules>("/api/assistant/settings", signal), retry: false });
  const [t, setT] = useState(""), [days, setDays] = useState("0"), [keys, setKeys] = useState(false), [saved, setSaved] = useState(false);
  useEffect(() => { if (rules.data) { setT(rules.data.team_instructions); setDays(String(rules.data.retention_days)); setKeys(rules.data.personal_keys); } }, [rules.data]);
  return <section className={v.section} aria-labelledby="as-rules">
    <div className={v.sh}><h2 id="as-rules">Rules for everyone</h2></div>
    {rules.isError ? <p role="alert" className={h.err}>The rules could not be read. {failure(rules.error)}</p> :
    <form className={h.form} onSubmit={async e => { e.preventDefault(); setSaved(await run(() => putJson("/api/assistant/settings", { personal_keys: keys, team_instructions: t, retention_days: Number(days) }))); }}>
      <label className={h.field}>Team instructions<textarea rows={4} maxLength={4000} value={t} onChange={e => { setT(e.target.value); setSaved(false); }} /><small>Added to every conversation. Up to 4,000 characters.</small></label>
      <label className={h.field}>Keep conversations for (days)<input type="number" min={0} max={365} value={days} onChange={e => { setDays(e.target.value); setSaved(false); }} /><small>0 keeps them until someone deletes them.</small></label>
      <label className={h.keep}><span><input type="checkbox" checked={keys} onChange={e => { setKeys(e.target.checked); setSaved(false); }} /> Let people add their own provider and key</span></label>
      {note}
      <div className={h.foot}><span role="status">{saved ? "Saved." : ""}</span><button type="submit" className={h.primary}>Save rules</button></div>
    </form>}
  </section>;
}

function Mine(): ReactNode {
  const { run, note } = useDo();
  const me = useQuery({ queryKey: ["assistant", "me"], queryFn: ({ signal }) => getJson<{ instructions: string }>("/api/assistant/me", signal), retry: false });
  const [t, setT] = useState(""), [saved, setSaved] = useState(false);
  useEffect(() => { if (me.data) setT(me.data.instructions); }, [me.data]);
  return <section className={v.section} aria-labelledby="as-me">
    <div className={v.sh}><h2 id="as-me">Your instructions</h2></div>
    <form className={h.form} onSubmit={async e => { e.preventDefault(); setSaved(await run(() => putJson("/api/assistant/me", { instructions: t }))); }}>
      <label className={h.field}>How should the assistant work with you?<textarea rows={3} maxLength={2000} value={t} onChange={e => { setT(e.target.value); setSaved(false); }} /><small>Only your conversations use this.</small></label>
      {note}
      <div className={h.foot}><span role="status">{saved ? "Saved." : ""}</span><button type="submit" className={h.primary}>Save</button></div>
    </form>
  </section>;
}
