import { SettingsNote } from "./SettingsNote";

/** Calendar's tab in Settings. Calendar keeps no settings of its own yet: it uses the hub's accounts and channels. */
export function CalendarSettings({ onOpenGeneral }: { onOpenGeneral(section?: "mail-accounts" | "channels"): void }) {
  const link = (text: string, section: "mail-accounts" | "channels") => <button type="button" onClick={() => onOpenGeneral(section)}>{text}</button>;
  return <SettingsNote title="Calendar">
    <p>Calendar uses the accounts below. {link("Notification channels", "channels")} for reminders are in General.</p>
  </SettingsNote>;
}
