// The incident settings (Admin): which alerts open one, who is told and how long it waits before
// the next person, and the page for everybody. Says so when Calendar has nobody on call now.

import { useEffect, useState } from "react";
import { failure } from "../../api/http";
import { addDays, agendaParts, startOfDay, useAgenda } from "../../features/today/today";
import { useInstalled } from "../../features/shell/installedApps";
import { useChannelChoices, useIncidentSettings, useSaveSettings, type IncidentSettings as Settings } from "./api";
import { NOBODY_TOLD } from "./words";
import v from "../alerts/silences/Silences.module.css";
import s from "./Incidents.module.css";

const OPEN_FOR: { id: Settings["open_for"]; label: string }[] = [
  { id: "critical", label: "Critical alerts" }, { id: "warning", label: "Warning and critical alerts" }, { id: "none", label: "No alerts, only by hand" },
];

function NobodyOnCall() {
  const installed = useInstalled().has("calendar");
  const [now] = useState(() => new Date());
  const agenda = useAgenda(startOfDay(now), addDays(now, 2));
  const answered = agenda.data?.apps.find((a) => a.id === "calendar" && a.state === "answered");
  if (!installed || !answered || agendaParts(agenda.data!.apps, now).onCallNow.length > 0) return null;
  return <p className={v.problem} role="status">Nobody is on call now, so nobody would be told. Set the rota in <a className={s.link} href="#/calendar/on-call">On call</a>.</p>;
}

export function IncidentSettings() {
  const read = useIncidentSettings();
  const channels = useChannelChoices(true);
  const save = useSaveSettings();
  const [draft, setDraft] = useState<Settings | null>(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => { if (read.data && !draft) setDraft(read.data); }, [read.data, draft]);
  if (!draft) {
    return read.isError
      ? <div className={v.note} role="alert"><p>The settings couldn't be read. {failure(read.error, "try again")}</p><div><button type="button" className={v.small} onClick={() => void read.refetch()}>Try again</button></div></div>
      : <p className={v.empty} role="status">Loading…</p>;
  }
  const set = (patch: Partial<Settings>) => { setSaved(false); setDraft({ ...draft, ...patch }); };
  const wait = Number.isInteger(draft.wait_minutes) && draft.wait_minutes >= 1 && draft.wait_minutes <= 60;
  return (
    <form className={v.form} aria-label="Incident settings" onSubmit={(e) => {
      e.preventDefault();
      if (wait && !save.isPending) save.mutate(draft, { onSuccess: (d) => { setDraft(d); setSaved(true); } });
    }}>
      <label className={v.field}>
        <span className={v.label}>Open an incident for</span>
        <select className={v.input} value={draft.open_for} onChange={(e) => set({ open_for: e.target.value as Settings["open_for"] })}>
          {OPEN_FOR.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
        </select>
      </label>
      <label className={v.field}>
        <span className={v.label}>Tell the person on call by</span>
        <select className={v.input} value={draft.channel_id ?? ""} onChange={(e) => set({ channel_id: e.target.value || null })}>
          <option value="">Nobody is told</option>
          {draft.channel_id && !(channels.data?.channels ?? []).some((c) => c.id === draft.channel_id) && <option value={draft.channel_id}>{channels.isPending ? "Reading channels" : "Channel no longer in Settings"}</option>}
          {(channels.data?.channels ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        {draft.channel_id === null && <span className={v.hint}>{NOBODY_TOLD}</span>}
        {channels.isError && <span className={v.fieldError} role="alert">The channels couldn't be read. {failure(channels.error, "try again")}</span>}
      </label>
      {draft.channel_id !== null && <NobodyOnCall />}
      <label className={v.field}>
        <span className={v.label}>Minutes before the next person is told</span>
        <input className={`${v.input} ${s.numeric}`} type="number" min={1} max={60} value={Number.isNaN(draft.wait_minutes) ? "" : draft.wait_minutes}
          aria-invalid={!wait || undefined} onChange={(e) => set({ wait_minutes: e.target.valueAsNumber })} />
        {!wait && <span className={v.fieldError}>Use a whole number from 1 to 60.</span>}
      </label>
      <label className={s.check}>
        <input type="checkbox" checked={draft.everybody} onChange={(e) => set({ everybody: e.target.checked })} />
        <span>Show open incidents to everybody who signs in (title, state, how bad, since, until, who has it and how it ended) <a className={s.link} href="#/incidents">Open the page</a></span>
      </label>
      {save.isError && <p className={v.formError} role="alert">{save.error.message}</p>}
      <div className={v.actions}>
        {saved && <span className={v.keyHint} role="status">Saved.</span>}
        <button type="submit" className={v.primary} aria-disabled={!wait || save.isPending || undefined}>{save.isPending ? "Saving…" : "Save settings"}</button>
      </div>
    </form>
  );
}
