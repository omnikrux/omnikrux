import { SettingsNote } from "./SettingsNote";

/**
 * Monitoring's tab in Settings. Install settings (namespace, retention, storage, resources) are set in the
 * install review each time tools are installed or changed, so they are never shown here as stored values.
 */
export function MonitoringSettings({ onOpenGeneral }: { onOpenGeneral(section?: "mail-accounts" | "channels"): void }) {
  return <SettingsNote title="Monitoring">
    <p>Install settings are chosen in the review that opens when you install or change tools. Open Monitoring, then Tools, to start one.</p>
    <p>Notification channels are shared with the other apps: <button type="button" onClick={() => onOpenGeneral("channels")}>Notification channels</button> are in General.</p>
  </SettingsNote>;
}
