import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { deleteEmpty, failure, getJson, patchJson, postJson, putJson } from "../api/http";
import { useMe } from "../api/session";
import { ChangedNotice, isChanged } from "../api/Changed";
import { canDo } from "../api/useCan";
import { ago } from "../features/shell/NoticeBell";
import { useConfirm } from "../features/shell/ReviewSheet";
import { ContextMenu, menuAnchor, type MenuAnchor } from "../features/chrome/ContextMenu";
import { Drawer } from "../features/settings/Drawer";
import { SaveFooter, SettingsCard, SettingsField, SettingsPage, SettingsRow, SettingsSection } from "../features/settings/page";
import { pageStyles as pg } from "../features/settings/page/parts";
import { usePeople } from "../features/settings/access/data";
import h from "../features/settings/HubSettings.module.css";
import { tokens, useProviders, type ModelInfo, type Prov } from "./api";
import { takeSignIn } from "./callback";
import { Connect } from "./Connect";
import x from "./Settings.module.css";

/** The kinds a provider can be: what the tile says, and where it usually runs. */
const WEB: [string, string, string, string][] = [["anthropic", "Anthropic", "Claude models", "A"], ["openai_compatible", "OpenAI compatible", "OpenAI and services that speak the same way", "O"]];
const SELF: [string, string, string, string][] = [["ollama", "Ollama", "Usually port 11434", "Ol"], ["lmstudio", "LM Studio", "Usually port 1234", "LM"], ["llamacpp", "llama.cpp", "Usually port 8080", "ll"]];
const OWN: [string, string, string, string][] = [["chatgpt", "ChatGPT plan", "Answers use your own ChatGPT plan", "C"]];
const KINDS: [string, string][] = [...OWN, ...WEB, ...SELF].map(([k, l]) => [k, l]);
const USAGE = "https://chatgpt.com/settings/usage";
/** Sign-in with ChatGPT only works when this page was opened on the same computer. */
const onThisComputer = () => ["localhost", "127.0.0.1"].includes(location.hostname);
interface Rules { personal_keys: boolean; team_instructions: string; retention_days: number; version?: string | null; oldest_chat?: string | null }
interface Used { month: string; usage: { provider_id: string; person?: string; tokens: number; estimated: boolean; cost_micros?: number; unpriced_tokens?: number }[] }
/** Millionths of a dollar as a person reads them; always "about": a price is typed and some tokens are guessed. */
const dollars = (micros: number) => micros > 0 && micros < 5000 ? "under $0.01" : `about $${(micros / 1e6).toFixed(2)}`;
/** Where it runs: the server's `reach` (machine, network or remote) when it sends one, else from the address: a loopback address is this machine whatever the boxes say. */
export const whereIs = (p: { base_url: string; local: boolean; on_network: boolean; reach?: string }) => {
  if (p.reach) return p.reach === "machine" ? "This machine" : p.reach === "network" ? "Your own network" : "Remote service";
  const h = host(p.base_url).replace(/:\d+$/, "").replace(/^\[|\]$/g, "");
  return p.local || h === "localhost" || h === "::1" || h.startsWith("127.") ? "This machine" : p.on_network ? "Your own network" : "Remote service";
};
const host = (u: string) => { try { return new URL(u).host; } catch { return u; } };


/** How to set each kind up, in order: where the key comes from, which address to type. */
export const STEPS: Record<string, string[]> = {
  anthropic: ["Sign in to the Anthropic Console and open API keys.", "Create a key and copy it.", "Paste it in Key below. The address is already right.", "Press Add and check. The models appear once the check passes."],
  openai_compatible: ["Open the service's page for API keys (for OpenAI, platform.openai.com, API keys) and create one.", "Type the service's address in Address, ending in /v1, for example https://api.openai.com/v1.", "Paste the key in Key. A model on your own network may need none.", "Press Add and check."],
  ollama: ["Install Ollama and pull a model that can use tools, for example: ollama pull qwen3.", "Set the context length to 16k: in the Ollama app open Settings and move Context length to 16k, or start the server with OLLAMA_CONTEXT_LENGTH=16384. 16k is enough; a very large value fills memory.", "Leave the address as it is when Ollama runs on the computer where OmniKrux runs.", "Press Add and check. Models loaded with a too large or too small context get a note."],
  lmstudio: ["In LM Studio open the Developer tab and start the local server.", "Load a model that can use tools and set its context length to 16k.", "Leave the address as it is when LM Studio runs on the computer where OmniKrux runs.", "Press Add and check."],
  llamacpp: ["Start llama-server with a model that can use tools, with --jinja and -c 16384.", "Leave the address as it is when it runs on the computer where OmniKrux runs, or type its address and port.", "Press Add and check."],
};
export function Steps({ kind }: { kind: string }) {
  const rows = STEPS[kind];
  return rows ? <ol className={x.steps} aria-label="Setup steps">{rows.map(t => <li key={t}>{t}</li>)}</ol> : null;
}

export function AssistantSettings() {
  const me = useMe().data, admin = canDo(me?.grants ?? [], "assistant", "admin");
  const prov = useProviders(), list = prov.data?.providers ?? [], personalKeys = prov.data?.personal_keys ?? false;
  const [adding, setAdding] = useState<string | null>(null);
  const mayAdd = admin || personalKeys;
  const { back, welcome } = useSignInBack();
  const empty = prov.isSuccess && list.length === 0;
  return <>
    <SettingsPage title="OmniKrux assistant" hint="Where the assistant's answers come from, what it may keep, and how it works with you."
      action={!empty && mayAdd && !prov.isPending ? <button type="button" className={h.btn} onClick={() => setAdding("")}>Add a provider</button> : undefined}>
      {back && <p role="alert" className={h.err}>{back}</p>}
      {prov.isError ? <p role="alert" className={h.err}>The providers could not be read. {failure(prov.error)}</p> : null}
      {prov.isPending ? <p className={h.sm} role="status">Reading providers…</p>
        : empty ? <SettingsSection title="Turn the OmniKrux assistant on" hint="Pick what answers its questions. OmniKrux checks it and lists the models it finds.">
          {mayAdd ? <SettingsCard><Pick onPick={setAdding} admin={admin} own={personalKeys} /></SettingsCard>
            : <SettingsCard><p className={h.sm}>No provider is set up yet. Ask an administrator to add one.</p></SettingsCard>}
        </SettingsSection>
        : prov.isSuccess ? <SettingsSection title="Providers" hint={admin ? "What answers the assistant's questions." : "What answers the assistant's questions. Ask an administrator to change the team's providers."}><SettingsCard padded={false}>{list.map(q => <ProviderRows key={q.id} p={q} admin={admin} />)}</SettingsCard></SettingsSection> : null}
      {!empty && !prov.isPending && <Usage admin={admin} list={list} />}
      {admin && <Rules />}
    </SettingsPage>
    <h2 className={x.part}>Only for you</h2>
    <Mine />
    <Connect />
    {adding !== null && <Drawer title={adding ? `Add ${NAME_OF[adding] ?? "a provider"}` : "Add a provider"} onClose={() => setAdding(null)}>{adding === "chatgpt" ? <ChatGpt onBack={() => setAdding("")} onKey={() => setAdding("openai_compatible")} onDone={() => setAdding(null)} /> : adding ? <AddProvider key={adding} admin={admin} personalKeys={personalKeys} first={adding} onBack={() => setAdding("")} onDone={() => setAdding(null)} /> : <Pick onPick={setAdding} onLeave={() => setAdding(null)} admin={admin} own={personalKeys} />}</Drawer>}
    {welcome}
  </>;
}

/** The two groups of tiles, and where a person with a subscription is sent. */
function Pick({ onPick, onLeave, admin, own }: { onPick: (kind: string) => void; onLeave?: () => void; admin: boolean; own: boolean }) {
  const tiles = (rows: typeof WEB) => <div className={x.tiles}>{rows.map(([k, l, s, a]) => <button key={k} type="button" className={x.tile} onClick={() => onPick(k)}><span className={x.av} aria-hidden>{a}</span><span><b>{l}</b><small>{s}</small></span></button>)}</div>;
  const toConnect = () => { onLeave?.(); setTimeout(() => { const at = document.getElementById("as-connect"); at?.scrollIntoView?.({ block: "start" }); at?.querySelector<HTMLElement>("input[type=radio]:checked, input[type=radio]")?.focus(); }, 60); };
  return <div className={x.pick}>
    {own && <div><h4 className={x.group}>Your own subscription <span>only you can use it</span></h4>{tiles(OWN)}</div>}
    <div><h4 className={x.group}>A service on the internet <span>needs a key from that service</span></h4>{tiles(WEB)}
      <p className={x.sub}>Have a Claude subscription? Anthropic lets it sign in only to its own tools, such as Claude Code. Connect that tool to OmniKrux instead. <button type="button" className={x.link} onClick={toConnect}>Connect your own agent</button></p></div>
    <div><h4 className={x.group}>A model you run yourself <span>{admin ? "questions stay on your network" : "only an administrator can add one on your own network"}</span></h4>{tiles(SELF)}</div>
  </div>;
}

function useDo() {
  const qc = useQueryClient(), [problem, setProblem] = useState<string | null>(null);
  const run = async (f: () => Promise<unknown>) => { setProblem(null); try { await f(); } catch (e) { setProblem(failure(e)); return false; } await qc.invalidateQueries({ queryKey: ["assistant"] }); return true; };
  return { run, problem, note: problem && <p role="alert" className={h.err}>{problem}</p> };
}

const LOCAL: Record<string, string> = { ollama: "http://host.docker.internal:11434", lmstudio: "http://host.docker.internal:1234/v1", llamacpp: "http://host.docker.internal:8080/v1" };
// The adapter adds /v1/messages itself.
const HOSTED: Record<string, string> = { anthropic: "https://api.anthropic.com" };
const NAME_OF = Object.fromEntries(KINDS) as Record<string, string>;
type Reach = "machine" | "network" | "internet";

function AddProvider({ admin, personalKeys, first, onBack, onDone }: { admin: boolean; personalKeys: boolean; first: string; onBack: () => void; onDone: () => void }) {
  const { run, note } = useDo();
  const [f, setF] = useState({ kind: first, name: NAME_OF[first] ?? "", base_url: LOCAL[first] ?? HOSTED[first] ?? "", key: "", scope: admin ? "team" : "personal", reach: (first in LOCAL ? "machine" : "internet") as Reach });
  const set = (k: string, val: unknown) => setF(o => ({ ...o, [k]: val }));
  const [busy, setBusy] = useState(false), [tried, setTried] = useState(false);
  const miss = { name: !f.name.trim(), base_url: !f.base_url.trim() };
  const web = !(f.kind in LOCAL);
  const submit = async () => {
    setTried(true); if (miss.name || miss.base_url) return;
    const { reach, ...rest } = f;
    setBusy(true);
    const ok = await run(() => postJson("/api/assistant/providers", { ...rest, key: f.key || undefined, cap_per: "everyone", local: admin && reach === "machine", on_network: admin && reach !== "internet" }));
    setBusy(false); if (ok) onDone();
  };
  const where: [Reach, string, string][] = [["machine", "On this machine", "The computer where OmniKrux runs."], ["network", "On your own network", "Another computer you control, on a network you trust."], ...(web ? [["internet", "A service on the internet", "Run by another company. Questions leave your network."] as [Reach, string, string]] : [])];
  return <form className={x.drawerForm} noValidate onSubmit={e => { e.preventDefault(); void submit(); }} aria-label="Add a provider">
    <button type="button" className={x.back} onClick={onBack}>Choose another kind</button>
    <Steps kind={f.kind} />
    <label className={h.field}>Name<input required aria-describedby="as-name-help" aria-invalid={tried && miss.name} maxLength={80} value={f.name} onChange={e => set("name", e.target.value)} /><small id="as-name-help" className={tried && miss.name ? x.bad : undefined}>{tried && miss.name ? "Give it a name, so you can tell providers apart." : "What people see when they choose a model."}</small></label>
    <label className={h.field}>Address<input required type="url" aria-describedby="as-url-help" aria-invalid={tried && miss.base_url} value={f.base_url} onChange={e => set("base_url", e.target.value)} placeholder={LOCAL[f.kind] ?? HOSTED[f.kind] ?? "https://api.example.com/v1"} /><small id="as-url-help" className={tried && miss.base_url ? x.bad : undefined}>{tried && miss.base_url ? `Type the address of the server, for example ${LOCAL[f.kind] ?? HOSTED[f.kind] ?? "https://api.example.com/v1"}.` : web ? "Where the service answers." : "host.docker.internal is the computer OmniKrux runs on, seen from Docker."}</small></label>
    <label className={h.field}>Key<input type="password" autoComplete="off" value={f.key} onChange={e => set("key", e.target.value)} /><small>Leave it empty if the model needs none. Stored encrypted.</small></label>
    {admin && personalKeys && <label className={h.field}>For<select value={f.scope} onChange={e => set("scope", e.target.value)}><option value="team">Everyone on the team</option><option value="personal">Only me</option></select></label>}
    {!admin && !web && <p role="note" className={h.sm}>A model on this machine or your network has to be added by an administrator. Ask one to add it, or choose a service on the internet.</p>}
    {admin && <fieldset className={x.where}><legend>Where it runs</legend>
      {where.map(([k, l, s]) => <label key={k} className={x.opt}><input type="radio" name="as-where" checked={f.reach === k} onChange={() => set("reach", k)} /><span><b>{l}</b><small>{s}</small></span></label>)}</fieldset>}
    {note}
    <div className={`${h.foot} ${x.drawerFoot}`}><span /><button type="button" className={h.btn} onClick={onDone}>Cancel</button><button type="submit" className={h.primary} disabled={busy}>{busy ? "Checking…" : "Add and check"}</button></div>
  </form>;
}

/** Takes what OpenAI sent back out of the page load and finishes the sign-in. */
function useSignInBack() {
  const qc = useQueryClient(), [ask, sheet] = useConfirm(), [back, setBack] = useState<string | null>(null);
  useEffect(() => {
    const v = takeSignIn(); if (!v) return;
    postJson<{ created?: boolean }>("/api/assistant/chatgpt/finish", v).then(async r => {
      await qc.invalidateQueries({ queryKey: ["assistant"] });
      if (r?.created) await ask({ title: "You're using your ChatGPT plan", text: "Answers now use your ChatGPT plan. Your questions and the data the assistant reads for you go to OpenAI. ChatGPT credits can be spent here too: you set or stop that in ChatGPT, Settings, Usage.", confirmLabel: "Got it", cancelLabel: "Close" });
    }, e => setBack(failure(e)));
  }, [qc, ask]);
  return { back, welcome: sheet };
}

/** Starts the sign-in at OpenAI, for a new provider or to sign in again on a row. */
function useStart(provider_id?: string) {
  const [busy, setBusy] = useState(false), [problem, setProblem] = useState<string | null>(null);
  const go = async () => { setBusy(true); setProblem(null); try { const r = await postJson<{ authorize_url: string }>("/api/assistant/chatgpt/start", provider_id ? { provider_id } : {}); location.assign(r.authorize_url); } catch (e) { setProblem(failure(e)); setBusy(false); } };
  return { go, busy, note: problem && <p role="alert" className={h.err}>{problem}</p> };
}

function ChatGpt({ onBack, onKey, onDone }: { onBack: () => void; onKey: () => void; onDone: () => void }) {
  const { go, busy, note } = useStart(), here = onThisComputer();
  return <div className={x.drawerForm} role="group" aria-label="Add your ChatGPT plan">
    <button type="button" className={x.back} onClick={onBack}>Choose another kind</button>
    <ul className={x.steps} aria-label="What to know">
      <li>Answers use your ChatGPT plan.</li>
      <li>Your questions and the data the assistant reads for you go to OpenAI.</li>
      <li>ChatGPT credits can be spent here too. You set or stop that in ChatGPT, Settings, Usage.</li>
      <li>Only you can use it.</li>
    </ul>
    {!here && <p role="note" className={h.sm}>Signing in with ChatGPT works when OmniKrux runs on your own computer and you open it there. On a shared server, use an API key. <button type="button" className={x.link} onClick={onKey}>Add an OpenAI key instead</button></p>}
    {note}
    <div className={`${h.foot} ${x.drawerFoot}`}><span /><button type="button" className={h.btn} onClick={onDone}>Cancel</button><button type="button" className={h.primary} disabled={!here || busy} onClick={() => void go()}>{busy ? "Opening ChatGPT…" : "Continue with ChatGPT"}</button></div>
  </div>;
}

function ProviderRows({ p, admin }: { p: Prov; admin: boolean }) {
  const { run, note } = useDo(), [ask, sheet] = useConfirm(), me = useMe().data?.user, people = usePeople(admin);
  const [menu, setMenu] = useState<MenuAnchor | null>(null);
  const owner = p.owner && p.owner === me?.id ? "Only you" : `Personal, ${people.data?.users?.find(u => u.id === p.owner)?.name || "another person"}`;
  const mayEdit = p.scope === "team" ? admin : true;
  const [cap, setCap] = useState(p.cap_tokens?.toString() ?? ""), [per, setPer] = useState(p.cap_per);
  const [capSaved, setCapSaved] = useState(false), capDirty = cap !== (p.cap_tokens?.toString() ?? "") || per !== p.cap_per;
  const gpt = p.kind === "chatgpt", again = useStart(p.id);
  const bad = p.check_error, api = `/api/assistant/providers/${encodeURIComponent(p.id)}`;
  // Ollama only: what is loaded in memory now and whether its context is off (asked live, not stored).
  const loaded = useQuery({ queryKey: ["assistant", "loaded", p.id], enabled: p.kind === "ollama" && !bad && p.enabled, queryFn: ({ signal }) => getJson<{ notes: Record<string, string> }>(`${api}/loaded`, signal), retry: false });
  async function consent(on: boolean) {
    if (on && !await ask({ title: `Send mail and calendar data to ${p.name}?`, text: `${p.name} at ${host(p.base_url)} would receive the text of mail and calendar items the assistant reads for you: subjects, senders, times and the parts it quotes. ${p.local || p.on_network ? "It runs on your own machine or network." : "It is a remote service, so that data leaves your network."} You can turn this off again at any time.`, confirmLabel: `Send mail and calendar data to ${p.name}`, cancelLabel: "Keep it off" })) return;
    await run(() => putJson(`${api}/consent`, { given: on }));
  }
  async function remove() { if (await ask({ title: `Remove ${p.name}?`, text: gpt ? "The OmniKrux assistant stops using your ChatGPT plan and asks OpenAI to end its access. Conversations stay. You can also remove access in ChatGPT's settings." : "The OmniKrux assistant stops using it. Conversations stay.", confirmLabel: "Remove", danger: true })) await run(() => deleteEmpty(api)); }
  return <section className={x.prov} aria-label={p.name}>
    <SettingsRow title={<>{p.name} <span className={`${h.chip} ${bad ? h.bad : p.enabled ? h.ok : h.warn}`}>{bad ? "Not reachable" : p.enabled ? "On" : "Off"}</span></>}
      hint={<>{gpt ? "Signed in with ChatGPT. " : `${NAME_OF[p.kind] ?? p.kind} at ${host(p.base_url)}. `}{p.scope === "team" ? "For the team" : owner}. {gpt ? "Remote service" : whereIs(p)}.{gpt ? "" : p.has_key ? ` Key ending ${p.key_last4}.` : " No key."}
        <span role="status" className={bad ? x.bad : undefined}>{bad ? `Check failed: ${bad}` : p.checked_at ? `Checked ${ago(p.checked_at, Date.now())}.` : "Not checked yet."}</span></>}>
      {mayEdit && <>{gpt && <a className={h.btn} href={USAGE} target="_blank" rel="noreferrer noopener">Manage usage</a>}
        {gpt && (bad || again.busy) && <button type="button" className={h.btn} disabled={again.busy || !onThisComputer()} onClick={() => void again.go()}>Sign in again</button>}
        <button type="button" className={h.btn} onClick={() => void run(() => postJson(`${api}/check`))}>Check again</button>
        <button type="button" className={`${h.btn} ${x.more}`} aria-label={`More for ${p.name}`} aria-haspopup="menu" onClick={e => setMenu(menu ? null : menuAnchor(e.currentTarget))}>⋯</button></>}
    </SettingsRow>
    {p.models.map(m => <Model key={m.id} p={p} m={m} edit={mayEdit} priced={!gpt && m.price_in !== undefined /* an older Assistant has no price route */} note={loaded.data?.notes[m.id]} />)}
    {(!bad || p.mail_consent) && <SettingsRow title="May read mail and calendar" hint={<>The text it quotes goes to {p.name}.{p.mail_consent && ` Allowed by ${p.mail_consent.by} ${ago(p.mail_consent.at, Date.now())}.`}</>}>
      <input type="checkbox" role="switch" className="okx-switch" aria-label={`May read mail and calendar for ${p.name}`} checked={p.mail_consent !== null} disabled={!mayEdit} onChange={e => void consent(e.target.checked)} /></SettingsRow>}
    {mayEdit && p.scope === "team" && <form onSubmit={e => { e.preventDefault(); void run(() => patchJson(api, cap ? { cap_tokens: Number(cap), cap_per: per } : { clear_cap: true, cap_per: per })).then(ok => setCapSaved(ok)); }}>
      <SettingsRow title="Monthly limit" hint="Empty means no limit.">
        <span className={pg.unit}><input type="number" min={1} className={x.num} aria-label={`Monthly limit in tokens for ${p.name}`} value={cap} onChange={e => { setCap(e.target.value); setCapSaved(false); }} />tokens</span>
        <select className={x.sel} aria-label={`Counted for ${p.name}`} value={per} onChange={e => { setPer(e.target.value as Prov["cap_per"]); setCapSaved(false); }}><option value="everyone">For everyone together</option><option value="person">Per person</option></select>
        <button type="submit" className={h.btn} disabled={!capDirty}>Save limit</button>{capSaved && !capDirty && <span className={`${pg.status} okx-saved`} role="status">Saved.</span>}</SettingsRow></form>}
    {note && <div className={x.note}>{note}</div>}
    {again.note && <div className={x.note}>{again.note}</div>}
    {menu && <ContextMenu anchor={menu} label={`More for ${p.name}`} onClose={() => setMenu(null)} items={[
      ...(admin && !gpt ? ([["machine", "Runs on this machine", { local: true, on_network: true }], ["network", "Runs on your own network", { local: false, on_network: true }], ["internet", "Is a service on the internet", { local: false, on_network: false }]] as const).filter(([id]) => id !== "machine" || p.kind in LOCAL).map(([id, label, body]) => ({ id, label, onSelect: () => void run(() => patchJson(api, body)) })) : []),
      { id: "toggle", label: p.enabled ? "Turn off" : "Turn on", onSelect: () => void run(() => patchJson(api, { enabled: !p.enabled })) },
      { id: "remove", label: "Remove", danger: true, onSelect: () => void remove() }]} />}
    {sheet}
  </section>;
}

const TOOLS: Record<string, string> = { native: "Uses tools", prompted: "Uses tools by prompt", none: "No tools" };
const shown = (v?: number | null) => v == null ? "" : String(v);
const priceOf = (m: ModelInfo) => m.price_in == null || m.price_out == null ? "No price, so its cost is not counted" : `$${m.price_in} in, $${m.price_out} out per million tokens`;
function Model({ p, m, edit, priced, note }: { p: Prov; m: ModelInfo; edit: boolean; priced: boolean; note?: string }) {
  const { run, note: problem } = useDo(), url = `/api/assistant/providers/${encodeURIComponent(p.id)}/models/${encodeURIComponent(m.id)}`;
  const [pin, setIn] = useState(shown(m.price_in)), [pout, setOut] = useState(shown(m.price_out));
  const dirty = pin !== shown(m.price_in) || pout !== shown(m.price_out), num = (v: string) => v === "" ? null : Number(v);
  return <><SettingsRow title={m.id} hint={`${TOOLS[m.tools]}${m.context ? `. ${tokens(m.context)} context` : ""}${m.overridden ? ". Set by you" : ""}.${priced ? ` ${priceOf(m)}.` : ""}${note ? ` ${note}` : ""}`}>
    {edit && <select className={x.sel} aria-label={`Tools for ${m.id}`} value={m.tools} onChange={e => void run(() => putJson(`${url}/override`, { tools: e.target.value }))}>
      <option value="native">Native tools</option><option value="prompted">Tools by prompt</option><option value="none">No tools</option></select>}
    {edit && priced && <form className={x.price} onSubmit={e => { e.preventDefault(); void run(() => putJson(`${url}/price`, { price_in: num(pin), price_out: num(pout) })); }}>
      <span className={pg.unit}>$<input type="number" min={0} max={10000} step="any" className={x.num} aria-label={`Price in, US dollars per million tokens, for ${m.id}`} placeholder="in" value={pin} onChange={e => setIn(e.target.value)} /></span>
      <span className={pg.unit}>$<input type="number" min={0} max={10000} step="any" className={x.num} aria-label={`Price out, US dollars per million tokens, for ${m.id}`} placeholder="out" value={pout} onChange={e => setOut(e.target.value)} /></span>
      <button type="submit" className={h.btn} disabled={!dirty}>Save price</button></form>}</SettingsRow>{problem}</>;
}

function Usage({ admin, list }: { admin: boolean; list: Prov[] }) {
  const mine = useQuery({ queryKey: ["assistant", "usage"], queryFn: ({ signal }) => getJson<Used>("/api/assistant/usage", signal), retry: false });
  const all = useQuery({ queryKey: ["assistant", "usage-all"], enabled: admin, queryFn: ({ signal }) => getJson<Used>("/api/assistant/usage/all", signal), retry: false });
  const people = usePeople(admin);
  const name = (id: string) => list.find(q => q.id === id)?.name ?? id;
  const who = (id: string) => people.data?.users.find(u => u.id === id)?.name || id;
  const q = admin ? all : mine, rows = q.data?.usage ?? [];
  if (!q.isPending && !q.isError && rows.length === 0) return <p className={h.sm} role="status">Usage this month: nothing used yet. It is counted per provider and person.</p>;
  return <SettingsSection title="Usage this month" hint="Counted per provider and person.">
    <SettingsCard padded={false}>{q.isError ? <p role="alert" className={`${h.err} ${x.pad}`}>Usage could not be read.</p> : q.isPending ? <p className={`${h.sm} ${x.pad}`} role="status">Reading the usage…</p> : rows.length === 0 ? <p className={`${h.sm} ${x.pad}`}>Nothing used yet this month.</p>
      : rows.map((r, i) => {
        const unpriced = r.unpriced_tokens ?? r.tokens, priced = unpriced < r.tokens;
        const hint = [r.person && who(r.person), unpriced > 0 && `${unpriced.toLocaleString("en-US")} tokens had no price`].filter(Boolean).join(". ");
        return <SettingsRow key={i} title={name(r.provider_id)} hint={hint || undefined}>{r.estimated ? "about " : ""}{tokens(r.tokens)} tokens{priced && <>, {dollars(r.cost_micros ?? 0)}</>}</SettingsRow>;
      })}</SettingsCard>
  </SettingsSection>;
}

function Rules() {
  const rules = useQuery({ queryKey: ["assistant", "settings"], queryFn: ({ signal }) => getJson<Rules>("/api/assistant/settings", signal), retry: false });
  const qc = useQueryClient();
  // What the form was opened with: values and stamp. A refresh in the background never moves them or the typed text.
  const [opened, setOpened] = useState<Rules | null>(null);
  const [t, setT] = useState(""), [days, setDays] = useState("0"), [keys, setKeys] = useState(false), [saved, setSaved] = useState(false), [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<unknown>(null);
  const first = useRef<HTMLTextAreaElement>(null);
  const start = (r: Rules) => { setOpened(r); setT(r.team_instructions); setDays(String(r.retention_days)); setKeys(r.personal_keys); };
  useEffect(() => { if (rules.data && !opened) start(rules.data); }, [rules.data, opened]);
  const d = opened, dirty = !!d && (t !== d.team_instructions || days !== String(d.retention_days) || keys !== d.personal_keys);
  const edit = (f: () => void) => { f(); setSaved(false); };
  const [ask, sheet] = useConfirm();
  async function put(base: Rules, from: Rules) {
    const n = Number(days), old = base.oldest_chat;
    // A shorter time deletes stored conversations: 0 all of them, a lower number those already older.
    // A server that does not say how old the oldest is gets the question too.
    const deletes = days !== String(from.retention_days) && (n === 0 || (n < base.retention_days && old !== null && (old === undefined || Date.now() - Date.parse(old) >= n * 86_400_000)));
    if (deletes && !await ask({
      title: "Delete stored conversations?",
      text: n === 0 ? "Every stored conversation of everyone is deleted and cannot come back. New chats are not saved."
        : `Every conversation of everyone with nothing new for ${n} ${n === 1 ? "day" : "days"} is deleted and cannot come back.`,
      confirmLabel: "Delete and save", danger: true,
    })) return;
    // Only what changed goes out; the text carries the stamp it was opened with.
    const body: Record<string, unknown> = {};
    if (t !== from.team_instructions) { body.team_instructions = t; body.version = base.version; }
    if (days !== String(from.retention_days)) body.retention_days = Number(days);
    if (keys !== from.personal_keys) body.personal_keys = keys;
    setBusy(true); setProblem(null); setSaved(false);
    try { const now = await putJson<Rules>("/api/assistant/settings", body); setOpened(now); setDays(String(now.retention_days)); setKeys(now.personal_keys); if (!('team_instructions' in body)) setT(now.team_instructions); setSaved(true); void qc.invalidateQueries({ queryKey: ["assistant"] }); }
    catch (e) { setProblem(e); }
    setBusy(false);
  }
  async function fresh() {
    try { return await getJson<Rules>("/api/assistant/settings"); }
    catch (e) { setProblem(new Error(`The saved rules could not be read, nothing was changed. ${failure(e)}`)); return null; }
  }
  async function loadSaved() { const now = await fresh(); if (!now) return; start(now); setProblem(null); setSaved(false); first.current?.focus(); }
  // Mine over theirs: only what I changed against what I opened goes out, with the fresh stamp.
  async function keepMine() { const now = await fresh(); if (!now || !d) return; await put(now, d); }
  return <SettingsSection title="Rules for everyone" hint="They apply to every conversation of every person.">
    {rules.isError ? <p role="alert" className={h.err}>The rules could not be read. {failure(rules.error)}</p> :
    <form onSubmit={e => { e.preventDefault(); if (d) void put(d, d); }}>
      <SettingsCard footer={<SaveFooter label="Save rules" dirty={dirty} busy={busy} done={saved} />}>
        <SettingsField label="Team instructions" hint="Added to every conversation. Up to 4,000 characters."><textarea ref={first} rows={4} maxLength={4000} value={t} onChange={e => edit(() => setT(e.target.value))} /></SettingsField>
        <SettingsField label="Keep conversations" unit="days" hint="0 keeps nothing: new chats are not saved, and every stored conversation of everyone is deleted."><input type="number" min={0} max={365} value={days} onChange={e => edit(() => setDays(e.target.value))} /></SettingsField>
        <div className={x.switchRow}><div><b>People may add their own provider</b><small>They use their own key, only for themselves.</small></div>
          <input type="checkbox" role="switch" className="okx-switch" aria-label="People may add their own provider" checked={keys} onChange={e => edit(() => setKeys(e.target.checked))} /></div>
        {!!problem && !isChanged(problem) && <p role="alert" className={h.err}>{failure(problem)}</p>}
        <ChangedNotice error={problem} busy={busy} onLoad={() => void loadSaved()} onKeep={() => void keepMine()} />
      </SettingsCard>
    </form>}
    {sheet}
  </SettingsSection>;
}

function Mine() {
  const { run, note } = useDo();
  const me = useQuery({ queryKey: ["assistant", "me"], queryFn: ({ signal }) => getJson<{ instructions: string }>("/api/assistant/me", signal), retry: false });
  const [t, setT] = useState(""), [saved, setSaved] = useState(false), [busy, setBusy] = useState(false);
  useEffect(() => { if (me.data) setT(me.data.instructions); }, [me.data]);
  const dirty = !!me.data && t !== me.data.instructions;
  return <SettingsSection title="Your instructions" hint="Only your conversations use these.">
    <form onSubmit={async e => { e.preventDefault(); setBusy(true); setSaved(await run(() => putJson("/api/assistant/me", { instructions: t }))); setBusy(false); }}>
      <SettingsCard footer={<SaveFooter label="Save instructions" dirty={dirty} busy={busy} done={saved} />}>
        <SettingsField label="How should the OmniKrux assistant work with you?"><textarea rows={3} maxLength={2000} placeholder="Answer in short sentences. Show the command before you explain it." value={t} onChange={e => { setT(e.target.value); setSaved(false); }} /></SettingsField>
        {note}
      </SettingsCard>
    </form>
  </SettingsSection>;
}
