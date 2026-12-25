import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMe } from "../api/session";
import { anyGrant, canDo } from "../api/useCan";
import { deleteEmpty, failure, getJson, postJson, putJson } from "../api/http";
import { ChangedNotice, GoneNotice, isChanged, isGone } from "../api/Changed";
import { CopyButton } from "../features/inspector/CopyButton";
import { ago } from "../features/shell/NoticeBell";
import { useConfirm } from "../features/shell/ReviewSheet";
import { composeCommand, useHubApps } from "../features/shell/hubApps";
import h from "../features/settings/HubSettings.module.css";
import c from "./Connect.module.css";
import { HelpTip } from "../features/chrome/HelpTip";
import { SettingsCard, SettingsField, SettingsSection } from "../features/settings/page";
import { pageStyles as pg } from "../features/settings/page/parts";
import x from "./Settings.module.css";
import { setup, type Client } from "../api/mcpSetup";

const CLIENTS: [Client, string][] = [["claude-code", "Claude Code"], ["codex", "Codex CLI"], ["vscode", "VS Code with Copilot"], ["other", "Other"]];
interface Conn { token_id: string; client: string; groups: string[]; version?: string }
interface Tok { id: string; name: string; expires_at: string; revoked_at: string | null; last_used_at: string | null; grants: { app: string }[]; asks_apply?: boolean; asks_delete?: boolean }
type Ask = ReturnType<typeof useConfirm>[0];

// What an agent can be given: a read switch per app, and one for preparing changes (X86 names them).
const APPS: [string, string][] = [["kubernetes", "Kubernetes"], ["monitoring", "Monitoring"], ["infra", "Cloud"], ["secops", "Security"], ["compliance", "Compliance"], ["email", "Email"], ["calendar", "Calendar"]];
/** Mail, calendar and changes start off, as the server gives them to a new agent. */
const STARTING = APPS.filter(([a]) => a !== "email" && a !== "calendar").map(([a]) => `read:${a}`);

/** A first question for the first app this person can read, so the agent is never sent to an app they do not have. */
const FIRST: Record<string, string> = { kubernetes: "which pods are failing?", monitoring: "which alerts are firing?", infra: "what cloud resources do I have?", secops: "what are the most serious security findings?", compliance: "which controls are failing?" };
export const firstQuestion = (grants: Parameters<typeof canDo>[0]) => { const a = APPS.find(([k]) => STARTING.includes(`read:${k}`) && canDo(grants, k, "viewer")); return `Using omnikrux, ${a ? FIRST[a[0]] : "what can you read for me?"}`; };

/** The new switches after one is flipped, in the form the server stores them. */
export function flipped(groups: string[], key: string, on: boolean): string[] {
  return [...new Set(on ? [...groups, key] : groups.filter(g => g !== key))].sort();
}

/** The warning before an agent may change things by itself (X172), in the brief's words. */
export const WITHOUT_ASKING = "This agent will change things in OmniKrux as you, without asking. You find every change in the audit log.";

/** Whether the agent asks before applying what it prepares, and before deleting (X172). Only the
 * person turns these, here in the browser; turning one off asks first. */
function Asks({ t, ask }: { t: Tok; ask: Ask }) {
  const qc = useQueryClient(), [problem, setProblem] = useState<unknown>(null), [busy, setBusy] = useState(false);
  const asksApply = t.asks_apply !== false, asksDelete = t.asks_delete !== false;
  async function save(apply: boolean, del: boolean, title: string | null) {
    if (title && !await ask({ title, text: WITHOUT_ASKING, confirmLabel: "Turn off asking", danger: true })) return;
    setBusy(true); setProblem(null);
    try { await putJson(`/api/hub/my-tokens/${encodeURIComponent(t.id)}/asks`, { apply, delete: del }); await qc.invalidateQueries({ queryKey: ["assistant", "agents"] }); }
    catch (e) { setProblem(e); }
    setBusy(false);
  }
  return <>
    <label className={c.sw}><input type="checkbox" checked={asksApply} disabled={busy} onChange={e => void save(e.target.checked, asksDelete, e.target.checked ? null : `Let ${t.name} apply changes without asking?`)} />Ask me before applying changes
      {!asksApply && <small>It applies what it prepares, as you. Kubernetes changes on production clusters or that could give rights, and changes that need an approval, still wait for you.</small>}</label>
    {!asksApply && <label className={c.sw}><input type="checkbox" checked={asksDelete} disabled={busy} onChange={e => void save(false, e.target.checked, e.target.checked ? null : `Let ${t.name} delete without asking?`)} />Ask me before deleting</label>}
    {!!problem && <p role="alert" className={h.err}>{failure(problem)}</p>}
  </>;
}

function Switches({ id, name, conn, viewer, t, ask }: { id: string; name: string; conn?: Conn; viewer: boolean; t: Tok; ask: Ask }) {
  const qc = useQueryClient(), [problem, setProblem] = useState<unknown>(null), [saving, setSaving] = useState(false);
  const [last, setLast] = useState<[string, boolean] | null>(null), set = useRef<HTMLFieldSetElement>(null);
  // A flip shows at once (`shown`) and the saves go out one after another, each on the stamp the one before returned.
  const [shown, setShown] = useState<string[] | null>(null), base = useRef(conn), pending = useRef(0), epoch = useRef(0), chain = useRef<Promise<void>>(Promise.resolve());
  if (!pending.current) base.current = conn;
  const groups = shown ?? conn?.groups ?? STARTING;
  const url = `/api/assistant/connections/${encodeURIComponent(id)}`;
  // The list goes out with the stamp of the list that was shown, so a colleague's switch is never silently undone.
  // When a save fails the ones queued behind it are dropped and the boxes go back to what is saved.
  function queue(key: string, on: boolean, from?: Conn) {
    pending.current++; setSaving(true);
    const mark = epoch.current;
    chain.current = chain.current.then(async () => {
      try {
        if (mark !== epoch.current) return;
        const at = from ?? base.current;
        base.current = await putJson<Conn>(url, { client: at?.client ?? name, groups: flipped(at?.groups ?? STARTING, key, on), version: at?.version ?? "none" });
      } catch (e) {
        epoch.current++; setProblem(e); setShown(null); // a 404 means someone else deleted it: the row goes away at the next read
      } finally {
        if (pending.current === 1) { setSaving(false); await qc.invalidateQueries({ queryKey: ["assistant", "connections"] }); if (pending.current === 1) setShown(null); } // still counted while it refetches, so a render cannot reset `base`
        pending.current--;
      }
    });
  }
  function flip(key: string, on: boolean) { setProblem(null); setLast([key, on]); setShown(s => flipped(s ?? groups, key, on)); queue(key, on); }
  async function fresh() {
    try { return (await getJson<Conn[]>("/api/assistant/connections")).find(q => q.token_id === id); }
    catch (e) { setProblem(new Error(`The saved switches could not be read, nothing was changed. ${failure(e)}`)); return null; }
  }
  async function loadSaved() { const now = await fresh(); if (now === null) return; setProblem(null); await qc.invalidateQueries({ queryKey: ["assistant", "connections"] }); set.current?.querySelector("input")?.focus(); }
  async function keepMine() {
    const now = await fresh(); if (now === null || !last) return;
    if (!now) { setShown(null); setProblem(new Error("This agent is no longer in the list, so nothing was changed. The list is refreshed.")); await qc.invalidateQueries({ queryKey: ["assistant", "connections"] }); return; }
    setProblem(null); setShown(flipped(now.groups, last[0], last[1])); queue(last[0], last[1], now); }
  const box = (key: string, label: string, off?: boolean, why?: string) => <label key={key} className={c.sw}>
    <input type="checkbox" checked={!off && groups.includes(key)} disabled={off} onChange={e => flip(key, e.target.checked)} />{label}{why && <small>{why}</small>}</label>;
  return <fieldset ref={set} className={c.set}><legend>What {name} may do</legend>
    {APPS.map(([a, l]) => box(`read:${a}`, `Read ${l}`))}
    {box("changes", "Prepare changes", viewer, viewer ? "Your role only reads, so an agent cannot prepare changes for you." : undefined)}
    {!viewer && groups.includes("changes") && <Asks t={t} ask={ask} />}
    <GoneNotice on={isGone(problem)} />
    {!!problem && !isChanged(problem) && !isGone(problem) && <p role="alert" className={h.err}>{failure(problem)}</p>}
    <ChangedNotice error={problem} busy={saving} onLoad={() => void loadSaved()} onKeep={() => void keepMine()} />
  </fieldset>;
}

/** The first way in: run the agent on the server inside OmniKrux, once the agent terminal container is on. */
function RunInside() {
  const apps = useHubApps(), me = useMe().data;
  // The agent terminal belongs to the administrators of OmniKrux: nobody else is shown a way to it.
  if (me && !anyGrant(me.grants, "agents")) return null;
  const running = apps.data?.apps.some((a) => a.id === "agents" && a.state === "running");
  const cmd = composeCommand("agents");
  return <SettingsCard>
    <div className={pg.row}>
      <div className={pg.label}><strong>Run it inside OmniKrux</strong>
        <p className={x.sub}>{running ? "Codex runs on the server, in a terminal only you can use, and so does a plain shell. Claude Code does not run there: use it on your own computer, connected below." : "The agent terminal is off. Turn it on next to your OmniKrux install with this command:"}</p>
        {!running && <code>{cmd}</code>}</div>
      {running ? <button type="button" className={pg.save} onClick={() => { location.hash = "#/agents"; }}>Open</button> : <CopyButton text={cmd} />}
    </div>
  </SettingsCard>;
}

export function Connect() {
  const qc = useQueryClient(), [ask, sheet] = useConfirm(), me = useMe().data;
  const viewer = !APPS.some(([a]) => canDo(me?.grants ?? [], a, "operator"));
  const list = useQuery({ queryKey: ["assistant", "agents"], queryFn: ({ signal }) => getJson<Tok[]>("/api/hub/my-tokens", signal), retry: false });
  // The switches the agent was given (X86): what it may read and whether it may prepare changes.
  const conns = useQuery({ queryKey: ["assistant", "connections"], queryFn: ({ signal }) => getJson<Conn[]>("/api/assistant/connections", signal), retry: false });
  const byToken = new Map((conns.data ?? []).map(c => [c.token_id, c]));
  const [client, setClient] = useState<Client>("claude-code"), [name, setName] = useState(""), [busy, setBusy] = useState(false);
  const [made, setMade] = useState<{ client: Client; token: string; id: string } | null>(null), [problem, setProblem] = useState<string | null>(null);
  const url = `${location.origin}/api/assistant/mcp`, first = firstQuestion(me?.grants ?? []);
  const mine = (list.data ?? []).filter(t => !t.revoked_at && new Date(t.expires_at).getTime() > Date.now() && t.grants.some(g => g.app === "assistant"));

  async function make() {
    setBusy(true); setProblem(null);
    try {
      // The token lives in this component's state only: it is not cached and cannot be read again.
      const out = await postJson<{ token: string; id: string }>("/api/hub/my-tokens", { name: name.trim(), expires_in_days: 90 });
      setMade({ client, token: out.token, id: out.id }); setName("");
      void qc.invalidateQueries({ queryKey: ["assistant", "agents"] });
      void qc.invalidateQueries({ queryKey: ["assistant", "connections"] });
    } catch (e) { setProblem(failure(e)); }
    setBusy(false);
  }
  async function remove(t: Tok) {
    if (!await ask({ title: `Remove ${t.name}?`, text: "The agent that uses it stops working at once.", confirmLabel: "Remove", danger: true })) return;
    setProblem(null);
    try {
      // The hub token goes first: a live token would get its default switches back on its next call.
      await deleteEmpty(`/api/hub/my-tokens/${encodeURIComponent(t.id)}`);
      // The setup on screen holds this token: it can never work now.
      setMade((m) => (m?.id === t.id ? null : m));
      await deleteEmpty(`/api/assistant/connections/${encodeURIComponent(t.id)}`);
    } catch (e) { setProblem(failure(e)); }
    void qc.invalidateQueries({ queryKey: ["assistant", "agents"] });
    void qc.invalidateQueries({ queryKey: ["assistant", "connections"] });
  }
  const guide = made && setup(made.client, url, made.token);

  return <SettingsSection id="as-connect" title="Connect your own agent" hint={<>Use an AI agent you already have, such as Claude Code or Codex. It keeps your role's limits. While it asks you before applying changes, what it prepares waits for your review here. Up to 10 agents. Check your AI provider's terms for how your plan may be used.</>}>
    <RunInside />
    <SettingsCard footer={guide ? undefined : <><span className={pg.status}>{list.isSuccess && mine.length === 0 ? "No agent is connected." : ""}</span><button type="submit" className={pg.save} form="as-connect-form" disabled={busy || !name.trim()}>{busy ? "Connecting…" : "Connect"}</button></>}>
      {guide ? <div role="status">
        <p><strong>Copy it now. The token is shown this once.</strong> {guide.where}</p>
        <pre className={h.mono} style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }} aria-label="Setup">{guide.text}</pre>
        <p className={h.sm}>Then start a new session of the agent and ask it a first question, for example: <q>{first}</q> <span style={{ display: "block", marginTop: 8 }}><CopyButton className={h.btn} text={first} label="Copy question" /></span></p>
        <div className={h.foot}><CopyButton className={h.btn} text={guide.text} label="Copy setup" /><button type="button" className={h.primary} onClick={() => setMade(null)}>Done</button></div>
      </div> : <><ol className={x.steps} aria-label="Connection steps"><li>Pick your agent and give this connection a name, then press Connect.</li><li>Copy the setup that appears. The token in it is shown once.</li><li>Paste it into the agent's settings or run the command it shows, on the computer where the agent runs.</li><li>Start a new session of the agent and ask it the first question.</li></ol><form id="as-connect-form" className={x.connectForm} noValidate onSubmit={e => { e.preventDefault(); void make(); }}>
        <fieldset className={x.seg} role="radiogroup"><legend>Agent <HelpTip label="About the agent sign-in">It signs in to your own account on your own computer. OmniKrux never sees that sign-in.</HelpTip></legend>
          {CLIENTS.map(([k, l]) => <label key={k}><input type="radio" name="as-client" checked={client === k} onChange={() => setClient(k)} /><span>{l}</span></label>)}</fieldset>
        <SettingsField label="Name" hint={name.trim() ? "The token is shown once, after you press Connect." : "Give the agent a name to connect it. The token is shown once."}><input required maxLength={80} value={name} onChange={e => setName(e.target.value)} placeholder="Laptop agent" /></SettingsField>
      </form></>}
      {problem && <p role="alert" className={h.err}>{problem}</p>}
    </SettingsCard>
    {list.isError ? <p role="alert" className={h.err}>The connections could not be read. {failure(list.error)}</p>
      : list.isPending ? <p className={h.sm} role="status">Reading your connections…</p>
      : mine.length > 0 && <SettingsCard padded={false}><ul className={x.agents} aria-label="Your connected agents">{mine.map(t => <li key={t.id} className={pg.row}>
        <div className={pg.label}>{t.name}<small>{byToken.get(t.id) ? `${byToken.get(t.id)!.client}. ` : ""}{t.last_used_at ? `Last used ${ago(t.last_used_at, Date.now())}.` : "Never used."}</small></div>
        <button type="button" className={h.btn} aria-label={`Remove ${t.name}`} onClick={() => void remove(t)}>Remove</button>
        {conns.isSuccess ? <Switches id={t.id} name={t.name} conn={byToken.get(t.id)} viewer={viewer} t={t} ask={ask} />
          : conns.isError ? <p role="alert" className={h.err}>The switches could not be read. <button type="button" className={h.btn} onClick={() => void conns.refetch()}>Retry</button></p>
          : <p className={h.sm} role="status">Reading the switches…</p>}</li>)}</ul></SettingsCard>}
    {sheet}
  </SettingsSection>;
}
