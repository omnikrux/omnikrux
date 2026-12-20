import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { failure, getJson, putJson } from "../../../api/http";
import s from "../SettingsView.module.css";
import h from "../HubSettings.module.css";
import a from "./Access.module.css";
import { useReload } from "./data";

type Timeouts = { idle_minutes: number; absolute_hours: number; max_idle_minutes: number; max_absolute_hours: number };

export function SessionsSection({ admin }: { admin: boolean }) {
  const saved = useQuery({ queryKey: ["access", "sessions"], queryFn: () => getJson<Timeouts>("/api/hub/session-settings"), retry: false });
  return <section aria-labelledby="sessions-heading" className={s.section}>
    <div className={s.sh}><h2 id="sessions-heading">Session timeouts</h2></div>
    {saved.isError ? <p role="alert" className={h.err}>The session timeouts could not be read. {failure(saved.error)}</p>
      : !saved.data ? <p className={s.notice} role="status">Reading the session timeouts…</p>
      : <Form saved={saved.data} admin={admin} />}
  </section>;
}

function Form({ saved, admin }: { saved: Timeouts; admin: boolean }) {
  const [idle, setIdle] = useState(String(saved.idle_minutes));
  const [absolute, setAbsolute] = useState(String(saved.absolute_hours));
  const reload = useReload();
  const [state, setState] = useState<{ busy?: boolean; done?: boolean; problem?: string }>({});
  async function save() {
    setState({ busy: true });
    try {
      await putJson("/api/hub/session-settings", { idle_minutes: Number(idle), absolute_hours: Number(absolute) });
      await reload(); // or the old values come back when this tab is opened again
      setState({ done: true });
    } catch (e) { setState({ problem: failure(e) }); }
  }
  return <form className={`${a.card} ${a.timeouts}`} onSubmit={e => { e.preventDefault(); void save(); }} onChange={() => setState({})}>
    <label className={h.field}>Sign out after this many minutes of no use<input type="number" required min={5} max={saved.max_idle_minutes} disabled={!admin} value={idle} onChange={e => setIdle(e.target.value)} /></label>
    <label className={h.field}>Sign out after this many hours, used or not<input type="number" required min={1} max={saved.max_absolute_hours} disabled={!admin} value={absolute} onChange={e => setAbsolute(e.target.value)} /></label>
    {admin && <button type="submit" disabled={state.busy}>Save timeouts</button>}
    {state.done && <p role="status" className={h.sm}>Saved.</p>}
    {state.problem && <p role="alert" className={h.err}>{state.problem}</p>}
  </form>;
}
