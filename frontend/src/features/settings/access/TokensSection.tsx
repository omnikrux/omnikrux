import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { deleteEmpty, failure, getJson, postJson } from "../../../api/http";
import s from "../SettingsView.module.css";
import h from "../HubSettings.module.css";
import a from "./Access.module.css";
import { RowMenu, SettingsCard, SettingsPage, pageStyles as ps } from "../page";
import { clock } from "../ChannelsSection";
import { CopyButton } from "../../inspector/CopyButton";
import { Drawer } from "../Drawer";
import { useConfirm } from "../../shell/ReviewSheet";
import { useCompliance, useReload, useScopes } from "./data";
import { Chips, GrantPicker } from "./GrantPicker";
import { emptyChoice, specs, type Choice, type Held } from "./model";
import { madeBy } from "../../people/OwnerPicker";

type Token = { id: string; name: string; created_by: string; created_at: string; expires_at: string; revoked_at: string | null; last_used_at: string | null; read_only?: boolean; grants: Held[] };

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });

const state = (t: Token) => t.revoked_at ? ["Revoked", h.bad] : new Date(t.expires_at).getTime() <= Date.now() ? ["Expired", h.warn] : ["Active", h.ok];

export function TokensSection({ admin }: { admin: boolean }) {
  const tokens = useQuery({ queryKey: ["access", "tokens"], queryFn: () => getJson<Token[]>("/api/hub/tokens"), retry: false });
  const scopes = useScopes();
  const reload = useReload();
  const [creating, setCreating] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [showRevoked, setShowRevoked] = useState(false);
  const revokedCount = tokens.data?.filter(t => t.revoked_at).length ?? 0;

  const [ask, sheet] = useConfirm();

  async function revoke(t: Token) {
    if (!await ask({ title: `Revoke ${t.name}?`, text: "Whatever uses it stops working at once.", confirmLabel: "Revoke", danger: true })) return;
    setProblem(null);
    try { await deleteEmpty(`/api/hub/tokens/${encodeURIComponent(t.id)}`); } catch (e) { setProblem(failure(e)); }
    await reload();
  }

  return <SettingsPage title="Service tokens" hint="Keys for a script or a pipeline that calls OmniKrux. A token can never do more than the person who made it."
    action={admin && (tokens.data ? tokens.data.length > 0 : tokens.isError) ? <button type="button" className={h.primary} onClick={() => setCreating(true)}>Create token</button> : undefined}>
    {tokens.isError ? <p role="alert" className={h.err}>Service tokens could not be read. {failure(tokens.error)}</p>
      : !tokens.data ? <p className={s.notice} role="status">Reading service tokens…</p>
      : <SettingsCard padded={false}>
        {tokens.data.length === 0 && <div className={ps.empty}>
          <p>No service tokens yet. A token lets a script or a pipeline call OmniKrux without a person signing in.</p>
          {admin && <button type="button" className={h.primary} onClick={() => setCreating(true)}>Create token</button>}
        </div>}
        {tokens.data.filter(t => showRevoked || !t.revoked_at).map(t => {
          const [words, tone] = state(t);
          return <div key={t.id} className={ps.row}>
            <div className={ps.label}>{t.name}<small>Made by {madeBy(t.created_by)}. {words === "Expired" ? "Expired" : "Expires"} {day(t.expires_at)}. {t.last_used_at ? `Last used ${clock(t.last_used_at)}.` : "Never used."}</small><Chips grants={t.grants} names={scopes.names} /></div>
            <span className={ps.control}>
              {t.read_only && <span className={h.chip}>Read only</span>}
              <span className={`${h.chip} ${tone}`}>{words}</span>
              {admin && words === "Active" && <RowMenu name={t.name} items={[{ id: "revoke", label: "Revoke", danger: true, onSelect: () => void revoke(t) }]} />}
            </span>
          </div>;
        })}
      </SettingsCard>}
    {revokedCount > 0 && <button type="button" onClick={() => setShowRevoked(v => !v)}>{showRevoked ? "Hide revoked tokens" : `Show revoked (${revokedCount})`}</button>}
    {problem && <p role="alert" className={h.err}>{problem}</p>}
    {creating && <CreateToken scopes={scopes} onClose={() => setCreating(false)} />}
    {sheet}
  </SettingsPage>;
}

function CreateToken({ scopes, onClose }: { scopes: ReturnType<typeof useScopes>; onClose(): void }) {
  const reload = useReload();
  const [name, setName] = useState("");
  const [days, setDays] = useState(90);
  const strict = useCompliance().data?.on; // compliance mode allows 90 days at most
  const [choices, setChoices] = useState<Choice[]>([emptyChoice()]);
  const [busy, setBusy] = useState(false);
  const [token, setToken] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const grants = choices.map(specs);

  async function create() {
    setBusy(true);
    setProblem(null);
    try {
      // The secret lives only in this drawer's state: it is not cached and cannot be read again.
      setToken((await postJson<{ token: string }>("/api/hub/tokens", { name: name.trim(), expires_in_days: days, grants: grants.flat() })).token);
      await reload();
    } catch (e) { setProblem(failure(e)); }
    setBusy(false);
  }

  if (token) return <Drawer key="shown" keep title="Copy the token now" hint="It is shown this once. If you lose it, revoke it and create another." onClose={onClose}>
    <div className={a.form}>
      <div className={h.copy}><input readOnly aria-label="Token" value={token} onFocus={e => e.target.select()} /><CopyButton className={h.btn} text={token} /></div>
      <p className={h.sm}>Send it as the header <span className={h.mono}>Authorization: Bearer</span> followed by the token.</p>
      <div className={h.foot}><span /><button type="button" className={h.primary} onClick={onClose}>Done</button></div>
    </div>
  </Drawer>;

  return <Drawer title="Create token" hint="A token can never do more than you can." onClose={onClose}>
    <form className={a.form} onSubmit={e => { e.preventDefault(); void create(); }}>
      <label className={h.field}>Name<input required maxLength={80} value={name} onChange={e => setName(e.target.value)} placeholder="deploy pipeline" /></label>
      <label className={h.field}>Expires after<select value={days} onChange={e => setDays(Number(e.target.value))}>{(strict ? [30, 90] : [30, 90, 180, 366]).map(d => <option key={d} value={d}>{d} days</option>)}</select></label>
      {choices.map((choice, i) => <div key={i} className={a.form}>
        <GrantPicker value={choice} scopes={scopes} label={choices.length > 1 ? ` of grant ${i + 1}` : ""} onChange={next => setChoices(choices.map((c, j) => j === i ? next : c))} />
        {choices.length > 1 && <button type="button" className={h.btn} onClick={() => setChoices(choices.filter((_, j) => j !== i))}>Remove grant {i + 1}</button>}
      </div>)}
      <button type="button" className={h.btn} onClick={() => setChoices([...choices, emptyChoice()])}>Add another grant</button>
      {problem && <p role="alert" className={h.err}>{problem}</p>}
      <div className={`${h.foot} ${a.stick}`}><span /><button type="button" className={h.btn} onClick={onClose}>Cancel</button>
        <button type="submit" className={h.primary} disabled={busy || !name.trim() || grants.some(g => g.length === 0)}>{busy ? "Creating…" : "Create token"}</button></div>
    </form>
  </Drawer>;
}
