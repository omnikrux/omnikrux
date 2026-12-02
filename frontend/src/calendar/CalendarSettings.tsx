import { AppNote } from "../apps/AppNote";

/** Calendar's tab in Settings. Calendar keeps no settings of its own yet: it uses the hub's accounts and channels. */
export function CalendarSettings({ onOpenGeneral }: { onOpenGeneral(section?: "mail-accounts" | "channels"): void }) {
  const link = (text: string, section: "mail-accounts" | "channels") => <button type="button" onClick={() => onOpenGeneral(section)}>{text}</button>;
  return <AppNote title="Calendar">
    <p>Calendar uses accounts and channels that all apps share, so they are set in General.</p>
    <p>{link("Mail and calendar accounts", "mail-accounts")} are in General. {link("Notification channels", "channels")} for reminders are there too.</p>
  </AppNote>;
}
