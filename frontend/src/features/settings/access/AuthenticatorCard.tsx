import { useState } from "react";
import { failure, postJson, putJson } from "../../../api/http";
import { useSignedIn } from "../../../api/session";
import { KeyBlock, type Key } from "../../signin/KeyBlock";
import h from "../HubSettings.module.css";
import a from "./Access.module.css";
import { useReload } from "./data";

/** Offered to a break-glass administrator without an authenticator app; compliance mode makes one required. */
export function AuthenticatorCard() {
  const me = useSignedIn();
  const [key, setKey] = useState<Key | null>(null);
  const [code, setCode] = useState("");
  const [state, setState] = useState<{ busy?: boolean; problem?: string }>({});
  const reload = useReload();
  if (me?.method !== "break_glass" || me.totp !== false) return null;
  async function run(step: () => Promise<unknown>) {
    setState({ busy: true });
    try { await step(); setState({}); } catch (e) { setState({ problem: failure(e) }); }
  }
  return <div className={`${a.card} ${a.timeouts} ${a.warn}`} role="note">
    <div className={a.wide}><span className="okx-badge okx-badge--warning">Recommended</span><p style={{ margin: "6px 0 0" }}>Your administrator account signs in with a password only. Add an authenticator app so a sign-in also needs its code.</p></div>
    {!key ? <button type="button" className={h.btn} disabled={state.busy} onClick={() => void run(async () => setKey(await postJson<Key>("/api/hub/me/totp/new")))}>Add an authenticator</button>
      : <form className={a.form} onSubmit={e => { e.preventDefault(); void run(async () => { await putJson("/api/hub/me/totp", { totp_key: key.totp_key, code }); await reload(); }); }}>
        <KeyBlock k={key} />
        <label className={h.field}>6-digit code from the app<input required inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} value={code} onChange={e => setCode(e.target.value)} /></label>
        <button type="submit" className={h.primary} disabled={state.busy}>Add authenticator</button>
      </form>}
    {state.problem && <p role="alert" className={h.err}>{state.problem}</p>}
  </div>;
}
