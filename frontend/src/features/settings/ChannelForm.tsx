import { useState } from "react";
import { HowToGet } from "./page/HowToGet";
import { CHANNEL, GUIDE } from "./howto";
import { useQuery } from "@tanstack/react-query";
import { addChannel, getAccounts, patchChannel, testDraftChannel, words, type Channel, type ChannelBody, type ChannelKind, type ChannelResult } from "./api/hubAccounts";
import { GoneNotice, isGone } from "../../api/Changed";
import s from "./HubSettings.module.css";

type Kind = Exclude<ChannelKind, "omnikrux">;
export const KIND_NAMES: Record<ChannelKind, string> = { omnikrux: "In app", email: "Email", slack: "Slack", teams: "Teams", ntfy: "ntfy", webhook: "Webhook", discord: "Discord", mattermost: "Mattermost", telegram: "Telegram", matrix: "Matrix" };
interface Field { key: string; label: string; secret?: boolean; optional?: boolean; hint?: string; placeholder?: string }
const FIELDS: Record<Kind, Field[]> = {
  email: [{ key: "to", label: "Send to" }],
  slack: [{ key: "webhook_url", label: "Slack webhook URL", secret: true, placeholder: "https://hooks.slack.com/services/…" }],
  teams: [{ key: "webhook_url", label: "Teams webhook URL", secret: true }],
  ntfy: [{ key: "server", label: "ntfy server", optional: true, placeholder: "https://ntfy.sh" }, { key: "topic", label: "Topic" }, { key: "token", label: "Access token (optional)", secret: true, optional: true }],
  webhook: [{ key: "url", label: "Webhook URL", secret: true }, { key: "bearer_token", label: "Bearer token (optional)", secret: true, optional: true }],
  discord: [{ key: "webhook_url", label: "Discord webhook URL", secret: true, placeholder: "https://discord.com/api/webhooks/…" }],
  mattermost: [{ key: "webhook_url", label: "Mattermost webhook URL", secret: true }],
  telegram: [{ key: "chat_id", label: "Chat id", placeholder: "-1001234567890 or @yourchannel" }, { key: "token", label: "Bot token", secret: true }],
  matrix: [{ key: "server", label: "Matrix server", placeholder: "https://matrix.example.com" }, { key: "room", label: "Room id", placeholder: "!abcdef:example.com" }, { key: "token", label: "Access token", secret: true }],
};

const NTFY_DEFAULT = { server: "https://ntfy.sh" };

/** Add a channel, or change one: a secret left empty keeps the stored value. */
export function ChannelForm({ channel, onDone }: { channel?: Channel; onDone: () => void }) {
  const [kind, setKind] = useState<Kind>((channel?.kind as Kind) ?? "slack");
  const [name, setName] = useState(channel?.name ?? "");
  const [values, setValues] = useState<Record<string, string>>(channel?.settings ?? {});
  const [account, setAccount] = useState(channel?.settings.account_id ?? "");
  const [removed, setRemoved] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ChannelResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [gone, setGone] = useState(false);
  const accounts = useQuery({ queryKey: ["hub", "accounts"], queryFn: getAccounts, retry: false, enabled: kind === "email" });
  const senders = (accounts.data ?? []).filter(a => a.needs.includes("mail.send"));

  const body = (): ChannelBody => {
    const settings: Record<string, string> = {}, secrets: Record<string, string> = {};
    for (const f of FIELDS[kind]) {
      const v = (values[f.key] ?? "").trim();
      // An empty secret keeps the stored one; "Remove it" sends "" to clear it. An empty optional setting is not sent.
      if (f.secret) { if (v) secrets[f.key] = v; else if (removed[f.key]) secrets[f.key] = ""; } else if (v || !f.optional) settings[f.key] = v;
    }
    if (kind === "email") settings.account_id = account;
    return { kind, name: name.trim(), settings, secrets };
  };
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setError(null); setBusy(true);
    try {
      const b = body();
      if (channel) {
        // Only what changed goes out, so a colleague's change to another setting is kept; an emptied optional setting goes as "".
        const was = channel.settings, settings: Record<string, string> = {};
        for (const f of FIELDS[kind]) if (!f.secret) { const v = (values[f.key] ?? "").trim(); if (v !== (was[f.key] ?? "")) settings[f.key] = v; }
        if (kind === "email" && account !== (was.account_id ?? "")) settings.account_id = account;
        await patchChannel(channel.id, { ...(b.name !== channel.name ? { name: b.name } : {}), settings, secrets: b.secrets });
      } else await addChannel(b);
      onDone();
    } catch (err) { setGone(!!channel && isGone(err)); setError(words(err)); } finally { setBusy(false); }
  }
  async function test() {
    setError(null); setResult(null); setBusy(true);
    try { setResult(await testDraftChannel(body())); } catch (err) { setError(words(err)); } finally { setBusy(false); }
  }
  const set = (key: string, v: string) => setValues(old => ({ ...old, [key]: v }));

  return <form className={s.form} onSubmit={save} onChange={() => { setError(null); setResult(null); }}>
    <GoneNotice on={gone} onClose={onDone} />
    {error && !gone && <p className={s.err} role="alert">{error}</p>}
    <label className={s.field}>Kind
      <select value={kind} disabled={!!channel} onChange={e => { setKind(e.target.value as Kind); setValues(e.target.value === "ntfy" ? NTFY_DEFAULT : {}); setResult(null); }}>
        {(Object.keys(FIELDS) as Kind[]).map(k => <option key={k} value={k}>{KIND_NAMES[k]}</option>)}
      </select>
    </label>
    <HowToGet key={kind} id={`channel-${kind}`} steps={CHANNEL[kind]} docs={GUIDE + "accounts-and-notifications#channels"} />
    <label className={s.field}>Name<input value={name} required maxLength={60} onChange={e => setName(e.target.value)} placeholder={kind === "slack" ? "For example, #it-alerts" : "A name for this channel"} /></label>
    {kind === "email" && <label className={s.field}>Send through
      <select value={account} required onChange={e => setAccount(e.target.value)}>
        <option value="">Choose an account</option>
        {senders.map(a => <option key={a.id} value={a.id}>{a.address}</option>)}
      </select>
      {accounts.isSuccess && senders.length === 0 && <small>No connected account can send mail yet. Connect one under Mail and calendar accounts.</small>}
    </label>}
    {FIELDS[kind].map(f => {
      const stored = !!channel?.secret_set[f.key];
      return <label key={f.key} className={s.field}>{f.label}
        <input className={f.secret ? s.mono : undefined} type={f.secret ? "password" : "text"} required={!f.optional && !(f.secret && stored)} autoComplete="off"
          value={values[f.key] ?? ""} onChange={e => set(f.key, e.target.value)} placeholder={f.secret && stored ? "Set. Leave empty to keep it" : f.placeholder} />
        {f.secret && stored && f.optional ? <small><label><input type="checkbox" checked={!!removed[f.key]} onChange={e => setRemoved(old => ({ ...old, [f.key]: e.target.checked }))} /> Remove the stored value</label></small> : f.secret && stored && <small>Set</small>}
      </label>;
    })}
    {result && <p className={result.ok ? s.sm : s.err} role={result.ok ? "status" : "alert"}>{result.ok ? "Test delivered." : `Test failed. ${result.message ?? ""}`}</p>}
    <div className={s.foot}>
      <button type="submit" className={s.primary} disabled={busy}>{channel ? "Save channel" : "Add channel"}</button>
      {!channel && <button type="button" className={s.btn} disabled={busy} onClick={() => void test()}>Send test</button>}
    </div>
  </form>;
}
