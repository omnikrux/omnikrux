// When a server counts as a problem: minutes of silence and the share of disk, memory, processor
// and the temperature that is too much. Empty keeps the default.

import { useState } from "react";
import { useChangeServer, type Limits, type Server } from "./api";
import v from "../alerts/silences/Silences.module.css";

const FIELDS: [keyof Limits, string][] = [
  ["silent_minutes", "Minutes without a report"],
  ["disk", "Disk full, %"],
  ["memory", "Memory used, %"],
  ["cpu", "Processor busy, %"],
  ["temperature", "Temperature, °C"],
];

export function ServerLimits({ server, done }: { server: Server; done(): void }) {
  const change = useChangeServer();
  const [text, setText] = useState<Record<string, string>>(() => Object.fromEntries(FIELDS.map(([k]) => [k, server.limits[k]?.toString() ?? ""])));
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const limits = Object.fromEntries(FIELDS.map(([k]) => [k, text[k]!.trim() === "" ? null : Number(text[k])])) as unknown as Limits;
    if (Object.values(limits).some((n) => n !== null && !Number.isFinite(n))) return;
    change.mutate({ id: server.id, body: { name: server.name, limits, paused: server.paused } }, { onSuccess: done });
  };
  return (
    <form className={v.form} onSubmit={submit} aria-label="Limits">
      <h3 className={v.formTitle}>Limits</h3>
      {FIELDS.map(([k, label]) => (
        <label key={k} className={v.field}>
          <span className={v.label}>{label}</span>
          <input className={v.input} inputMode="decimal" value={text[k]} onChange={(e) => setText({ ...text, [k]: e.target.value })} />
        </label>
      ))}
      {change.error && <p className={v.formError} role="alert">{change.error.message}</p>}
      <div className={v.actions}>
        <button type="submit" className={v.primary}>Save limits</button>
        <button type="button" className={v.secondary} onClick={done}>Cancel</button>
      </div>
    </form>
  );
}
