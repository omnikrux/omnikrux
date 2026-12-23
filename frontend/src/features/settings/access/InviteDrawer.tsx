import { useState } from "react";
import { failure, postJson } from "../../../api/http";
import { CopyButton } from "../../inspector/CopyButton";
import h from "../HubSettings.module.css";
import a from "./Access.module.css";
import { useInstalled } from "../../shell/installedApps";
import { Drawer } from "../Drawer";
import { useReload, useScopes, useSso } from "./data";
import { GrantPicker, Summary } from "./GrantPicker";
import { emptyChoice, PRESETS, specs, type Choice, type MadeInvite } from "./model";

const until = (iso: string) => new Date(iso).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

/** The one-time link, shown once. */
export function LinkResult({ made, words, onClose }: { made: MadeInvite; words: string; onClose(): void }) {
  return <div className={a.form}>
    <p role="status">{words}</p>
    <div className={h.copy}><input readOnly aria-label="Invite link" value={made.link} onFocus={e => e.currentTarget.select()} /><CopyButton text={made.link} className={h.primary} label="Copy link" /></div>
    <p className={h.sm}>The link works once, until {until(made.invite.expires_at)}. Send it over a channel you trust. OmniKrux shows it only now; cancel it on this page if it goes to the wrong person.</p>
    <div className={h.foot}><button type="button" className={h.btn} onClick={onClose}>Done</button></div>
  </div>;
}

/** Invite a person who signs in with a password and an authenticator. With single sign-on on, people come through the provider instead. */
export function InviteDrawer({ onClose, onGrant }: { onClose(): void; onGrant(): void }) {
  const sso = useSso();
  const scopes = useScopes();
  const reload = useReload();
  const { has } = useInstalled();
  const [f, setF] = useState({ email: "", name: "" });
  const [preset, setPreset] = useState<string>("look");
  const [choice, setChoice] = useState<Choice>(emptyChoice);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [made, setMade] = useState<MadeInvite | null>(null);

  const custom = preset === "custom";
  const grants = custom ? specs(choice) : PRESETS.find(p => p.id === preset)!.grants;

  async function create() {
    setBusy(true);
    setProblem(null);
    try {
      setMade(await postJson<MadeInvite>("/api/hub/invites", { email: f.email.trim(), name: f.name.trim(), grants }));
      await reload();
    } catch (e) { setProblem(failure(e)); }
    setBusy(false);
  }

  if (sso.data?.configured) return <Drawer title="Invite a person" onClose={onClose}>
    <div className={a.form}>
      <p>Single sign-on is on, so people sign in with {sso.data.label ?? "your provider"}. Give their SSO group a grant, or give them one after their first sign-in.</p>
      <div className={h.foot}><button type="button" className={h.btn} onClick={onClose}>Cancel</button><button type="button" className={h.primary} onClick={onGrant}>Add grant instead</button></div>
    </div>
  </Drawer>;

  return <Drawer title="Invite a person" onClose={onClose}>
    {made ? <LinkResult made={made} words={`Invite for ${made.invite.name} is ready.`} onClose={onClose} /> :
    <form className={a.form} onSubmit={e => { e.preventDefault(); void create(); }}>
      <label className={h.field}>Email<input type="email" required maxLength={254} autoComplete="off" value={f.email} onChange={e => setF({ ...f, email: e.target.value })} /><small>They sign in with this address.</small></label>
      <label className={h.field}>Name<input required maxLength={120} autoComplete="off" value={f.name} onChange={e => setF({ ...f, name: e.target.value })} /></label>
      <fieldset className={a.roles}>
        <legend>What they can do</legend>
        {PRESETS.map(p => <label key={p.id} className={a.role}>
          <input type="radio" name="invite-role" checked={preset === p.id} onChange={() => setPreset(p.id)} />
          <span><b>{p.name}</b><small>{p.words}</small>{preset === p.id && <small className={a.reach}>{p.reach(has)}</small>}</span>
        </label>)}
        <label className={a.role}>
          <input type="radio" name="invite-role" checked={custom} onChange={() => setPreset("custom")} />
          <span><b>Choose per app instead</b><small>One app or one cluster. Add more grants later on this page.</small></span>
        </label>
      </fieldset>
      {custom && <><GrantPicker value={choice} onChange={setChoice} scopes={scopes} /><Summary subject={f.name.trim() || "They"} value={choice} scopes={scopes} /></>}
      <div className={h.status}>
        <b>How they sign in</b>
        <p className={h.sm}>Single sign-on is off. The invite is a link that works once and for 48 hours. With it they set a password and add an authenticator app before they get in. Single sign-on is still the better way for a team: set it up on this page and people come through your provider.</p>
      </div>
      {problem && <p role="alert" className={h.err}>{problem}</p>}
      <div className={`${h.foot} ${a.stick}`}>
        <button type="button" className={h.btn} onClick={onClose}>Cancel</button>
        <button type="submit" className={h.primary} disabled={busy || grants.length === 0}>{busy ? "Creating…" : "Create invite link"}</button>
      </div>
    </form>}
  </Drawer>;
}
