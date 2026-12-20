import { SettingsNote } from "./SettingsNote";

/**
 * Monitoring's tab in Settings. Install settings (namespace, retention, storage, resources) are set in the
 * install review each time tools are installed or changed, so they are never shown here as stored values.
 */
export function MonitoringSettings() {
  return <SettingsNote title="Install settings">
    <p>Install settings are chosen in the review that opens when you install or change tools. Open a project in <a href="#/monitoring">Monitoring</a> and choose Open Monitoring tools on its page.</p>
    <p>Where do alerts go? Monitoring alerts go to the contact points of its own Alertmanager: <a href="#/monitoring/alerts">open Alerts</a> and choose Contact points. Reminders from the other apps go to the notification channels: <a href="#/settings/channels">open Channels</a>.</p>
  </SettingsNote>;
}
