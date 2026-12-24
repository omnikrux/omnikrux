import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { failure, getJson, putJson } from "../../../api/http";
import s from "../SettingsView.module.css";
import h from "../HubSettings.module.css";
import { SaveFooter, SettingsCard, SettingsField } from "../page";
import { useReload } from "./data";
import { Stale } from "./Stale";

type Timeouts = { idle_minutes: number; absolute_hours: number; max_idle_minutes: number; max_absolute_hours: number };

/** The two timeouts, as the content of a SettingsSection on the Sign-in and sessions page. */
export function SessionsSection({ admin }: { admin: boolean }) {
  const saved = useQuery({ queryKey: ["access", "sessions"], queryFn: () => getJson<Timeouts>("/api/hub/session-settings"), retry: false });
  return saved.isLoadingError ? <p role="alert" className={h.err}>The session timeouts could not be read. {failure(saved.error)}</p>
    : !saved.data ? <p className={s.notice} role="status">Reading the session timeouts…</p>
    : <><Stale q={saved} /><Form saved={saved.data} admin={admin} /></>;
}

function Form({ saved, admin }: { saved: Timeouts; admin: boolean }) {
  // What this form was opened with: only a value changed from it is sent, so a colleague's other value is never put back.
  const [opened, setOpened] = useState({ idle_minutes: saved.idle_minutes, absolute_hours: saved.absolute_hours });
  const [idle, setIdle] = useState(String(saved.idle_minutes));
  const [absolute, setAbsolute] = useState(String(saved.absolute_hours));
  const reload = useReload();
  const [state, setState] = useState<{ busy?: boolean; done?: boolean; problem?: string }>({});
  const dirty = idle !== String(opened.idle_minutes) || absolute !== String(opened.absolute_hours);
  async function save() {
    const i = Number(idle), a = Number(absolute);
    if (!Number.isInteger(i) || i < 5 || i > saved.max_idle_minutes) return setState({ problem: `Sign out when not used for: enter a whole number of minutes between 5 and ${saved.max_idle_minutes}.` });
    if (!Number.isInteger(a) || a < 1 || a > saved.max_absolute_hours) return setState({ problem: `Always sign out after: enter a whole number of hours between 1 and ${saved.max_absolute_hours}.` });
    setState({ busy: true });
    try {
      const body = { ...(idle !== String(opened.idle_minutes) ? { idle_minutes: i } : {}), ...(absolute !== String(opened.absolute_hours) ? { absolute_hours: a } : {}) };
      const now = await putJson<Pick<Timeouts, "idle_minutes" | "absolute_hours">>("/api/hub/session-settings", body);
      await reload(); // or the old values come back when this tab is opened again
      setOpened(now); setIdle(String(now.idle_minutes)); setAbsolute(String(now.absolute_hours)); // what is really saved now
      setState({ done: true });
    } catch (e) { setState({ problem: failure(e) }); }
  }
  return <form noValidate data-unsaved={dirty || undefined} onSubmit={e => { e.preventDefault(); void save(); }} onChange={() => setState({})}>
    <SettingsCard footer={admin ? <SaveFooter label="Save timeouts" dirty={dirty} busy={state.busy} done={state.done} problem={state.problem} /> : undefined}>
      <SettingsField label="Sign out when not used for" unit="minutes" hint={`Between 5 and ${saved.max_idle_minutes}.`}>
        <input type="number" required min={5} max={saved.max_idle_minutes} disabled={!admin} value={idle} onChange={e => setIdle(e.target.value)} />
      </SettingsField>
      <SettingsField label="Always sign out after" unit="hours" hint={`Used or not. Between 1 and ${saved.max_absolute_hours}.`}>
        <input type="number" required min={1} max={saved.max_absolute_hours} disabled={!admin} value={absolute} onChange={e => setAbsolute(e.target.value)} />
      </SettingsField>
    </SettingsCard>
  </form>;
}
