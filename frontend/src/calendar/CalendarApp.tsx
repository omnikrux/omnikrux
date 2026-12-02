import { useState } from "react";

export interface CalendarAppProps { onOpenSettings(section?: "mail-accounts" | "channels"): void }
export const TABS = ["Calendar", "Board", "Recurring checklists", "On-call and windows"] as const;

export default function CalendarApp({ onOpenSettings }: CalendarAppProps) {
  const [tab, setTab] = useState<(typeof TABS)[number]>("Calendar");
  return (
    <section aria-label="Calendar">
      <div role="tablist" aria-label="Calendar sections">
        {TABS.map(t => <button key={t} role="tab" type="button" aria-selected={t === tab} onClick={() => setTab(t)}>{t}</button>)}
      </div>
      <button type="button" onClick={() => onOpenSettings("mail-accounts")}>Manage accounts in Settings</button>
    </section>
  );
}
