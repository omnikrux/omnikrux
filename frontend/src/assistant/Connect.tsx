import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMe } from "../api/session";
import { canDo } from "../api/useCan";
import { deleteEmpty, failure, getJson, postJson, putJson } from "../api/http";
import { CopyButton } from "../features/inspector/CopyButton";
import { ago } from "../features/shell/NoticeBell";
import { useConfirm } from "../features/shell/ReviewSheet";
import h from "../features/settings/HubSettings.module.css";
import c from "./Connect.module.css";
import x from "./Settings.module.css";
import v from "../features/settings/SettingsView.module.css";

type Client = "claude-code" | "codex" | "vscode" | "other";
const CLIENTS: [Client, string][] = [["claude-code", "Claude Code"], ["codex", "Codex CLI"], ["vscode", "VS Code with Copilot"], ["other", "Other"]];
interface Conn { token_id: string; client: string; groups: string[] }
interface Tok { id: string; name: string; expires_at: string; revoked_at: string | null; last_used_at: string | null; grants: { app: string }[] }

/** The setup for one client with the address and token filled in, and the one line on where it goes. */
export function setup(client: Client, url: string, token: string): { where: string; text: string } {
  switch (client) {
    case "claude-code": return { where: "Run this in a terminal on the computer where you use Claude Code.", text: `claude mcp add --transport http omnikrux ${url} --header "Authorization: Bearer ${token}"` };
    case "codex": return { where: "Add the entry to ~/.codex/config.toml, and set the variable in the shell that starts Codex.", text: `[mcp_servers.omnikrux]\nurl = "${url}"\nbearer_token_env_var = "OMNIKRUX_TOKEN"\n\n# in your shell:\nexport OMNIKRUX_TOKEN=${token}` };
    case "vscode": return { where: "Save this as .vscode/mcp.json in your project, then start the server in Copilot agent mode.", text: JSON.stringify({ servers: { omnikrux: { type: "http", url, headers: { Authorization: `Bearer ${token}` } } } }, null, 2) };
    default: return { where: "Any MCP client that speaks streamable HTTP takes the address and this header.", text: `${url}\nAuthorization: Bearer ${token}` };
  }
}

// What an agent can be given: a read switch per app, and one for preparing changes (X86 names them).
const APPS: [string, string][] = [["kubernetes", "Kubernetes"], ["monitoring", "Monitoring"], ["infra", "Cloud"], ["secops", "Security"], ["compliance", "Compliance"], ["email", "Email"], ["calendar", "Calendar"]];
/** Mail, calendar and changes start off, as the server gives them to a new agent. */
const STARTING = APPS.filter(([a]) => a !== "email" && a !== "calendar").map(([a]) => `read:${a}`);

/** The new switches after one is flipped, in the form the server stores them. */
export function flipped(groups: string[], key: string, on: boolean): string[] {
  return [...new Set(on ? [...groups, key] : groups.filter(g => g !== key))].sort();
}

function Switches({ id, name, conn, viewer }: { id: string; name: string; conn?: Conn; viewer: boolean }) {
  const qc = useQueryClient(), [problem, setProblem] = useState<string | null>(null), [busy, setBusy] = useState(false);
  const groups = conn?.groups ?? STARTING;
  async function flip(key: string, on: boolean) {
    setBusy(true); setProblem(null);
    try {
      await putJson(`/api/assistant/connections/${encodeURIComponent(id)}`, { client: conn?.client ?? name, groups: flipped(groups, key, on) });
      await qc.invalidateQueries({ queryKey: ["assistant", "connections"] });
    } catch (e) { setProblem(failure(e)); }
    setBusy(false);
  }
  const box = (key: string, label: string, off?: boolean, why?: string) => <label key={key} className={c.sw}>
    <input type="checkbox" checked={!off && groups.includes(key)} disabled={busy || off} onChange={e => void flip(key, e.target.checked)} />{label}{why && <small>{why}</small>}</label>;
  return <fieldset className={c.set}><legend>What {name} may do</legend>
    {APPS.map(([a, l]) => box(`read:${a}`, `Read ${l}`))}
    {box("changes", "Prepare changes", viewer, viewer ? "Your role only reads, so an agent cannot prepare changes for you." : undefined)}
    {problem && <p role="alert" className={h.err}>{problem}</p>}
  </fieldset>;
}

export function Connect() {
  const qc = useQueryClient(), [ask, sheet] = useConfirm(), me = useMe().data;
  const viewer = !APPS.some(([a]) => canDo(me?.grants ?? [], a, "operator"));
  const list = useQuery({ queryKey: ["assistant", "agents"], queryFn: ({ signal }) => getJson<Tok[]>("/api/hub/my-tokens", signal), retry: false });
  // The switches the agent was given (X86): what it may read and whether it may prepare changes.
  const conns = useQuery({ queryKey: ["assistant", "connections"], queryFn: ({ signal }) => getJson<Conn[]>("/api/assistant/connections", signal), retry: false });
  const byToken = new Map((conns.data ?? []).map(c => [c.token_id, c]));
  const [client, setClient] = useState<Client>("claude-code"), [name, setName] = useState(""), [busy, setBusy] = useState(false);
  const [made, setMade] = useState<{ client: Client; token: string } | null>(null), [problem, setProblem] = useState<string | null>(null);
  const url = `${location.origin}/api/assistant/mcp`;
  const mine = (list.data ?? []).filter(t => !t.revoked_at && new Date(t.expires_at).getTime() > Date.now() && t.grants.some(g => g.app === "assistant"));

  async function make() {
    setBusy(true); setProblem(null);
    try {
      // The token lives in this component's state only: it is not cached and cannot be read again.
      const out = await postJson<{ token: string }>("/api/hub/my-tokens", { name: name.trim(), expires_in_days: 90 });
      setMade({ client, token: out.token }); setName("");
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
      await deleteEmpty(`/api/assistant/connections/${encodeURIComponent(t.id)}`);
    } catch (e) { setProblem(failure(e)); }
    void qc.invalidateQueries({ queryKey: ["assistant", "agents"] });
    void qc.invalidateQueries({ queryKey: ["assistant", "connections"] });
  }
  const guide = made && setup(made.client, url, made.token);

  return <section className={v.section} aria-labelledby="as-connect">
    <div className={v.sh}><h2 id="as-connect">Connect your own agent</h2></div>
    <p className={v.lede}>Connect an AI agent you already use, such as Claude Code, Codex or VS Code with Copilot. It signs in to your own account on your own computer; OmniKrux never sees that sign-in. Check your AI provider's terms for how your plan may be used. What the agent prepares waits for you in the assistant window, and you review and apply it there. An agent never holds more than your own role in the Assistant, and you can connect up to 10.</p>
    {guide ? <div className={h.status} role="status">
      <p><strong>Copy it now. The token is shown this once.</strong> {guide.where}</p>
      <pre className={h.mono} style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }} aria-label="Setup">{guide.text}</pre>
      <div className={h.foot}><CopyButton className={h.btn} text={guide.text} label="Copy setup" /><button type="button" className={h.primary} onClick={() => setMade(null)}>Done</button></div>
    </div> : <form className={`${h.inline} ${x.row}`} noValidate onSubmit={e => { e.preventDefault(); void make(); }}>
      <label className={h.field}>Client<select value={client} onChange={e => setClient(e.target.value as Client)}>{CLIENTS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
      <label className={h.field}>Name<input required maxLength={80} value={name} onChange={e => setName(e.target.value)} placeholder="Laptop Claude Code" aria-describedby="as-agent-help" /></label>
      <button type="submit" className={h.primary} disabled={busy || !name.trim()}>{busy ? "Connecting…" : "Connect"}</button>
      <small id="as-agent-help" className={x.help}>{name.trim() ? "The token is shown once, after you press Connect." : "Give the agent a name to connect it."}</small>
    </form>}
    {problem && <p role="alert" className={h.err}>{problem}</p>}
    {list.isError ? <p role="alert" className={h.err}>The connections could not be read. {failure(list.error)}</p>
      : list.isPending ? <p className={v.notice} role="status">Reading your connections…</p>
      : mine.length === 0 ? <p className={v.notice}>No agent is connected.</p>
      : <ul className={v.group} aria-label="Your connected agents">{mine.map(t => <li key={t.id} className={v.line}>
        <div className={v.lab}>{t.name}<small>{byToken.get(t.id) ? `${byToken.get(t.id)!.client}. ` : ""}{t.last_used_at ? `Last used ${ago(t.last_used_at, Date.now())}.` : "Never used."}</small></div>
        <button type="button" className={h.btn} aria-label={`Remove ${t.name}`} onClick={() => void remove(t)}>Remove</button>
        {conns.isSuccess ? <Switches id={t.id} name={t.name} conn={byToken.get(t.id)} viewer={viewer} />
          : conns.isError ? <p role="alert" className={h.err}>The switches could not be read. <button type="button" className={h.btn} onClick={() => void conns.refetch()}>Retry</button></p>
          : <p className={v.notice} role="status">Reading the switches…</p>}</li>)}</ul>}
    {sheet}
  </section>;
}
