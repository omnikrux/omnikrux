import { SettingsCard, SettingsPage, SettingsRow, SettingsSection } from "../features/settings/page";
import a from "../features/settings/appPages.module.css";

/** Monitoring has no settings of its own to edit here: this page says where each choice lives and links to it. */
export function MonitoringSettings() {
  return <SettingsPage title="Monitoring" hint="Where Monitoring choices are made.">
    <SettingsSection title="Install settings" hint="Chosen when you install or change tools.">
      <SettingsCard padded={false}>
        <SettingsRow title="Monitoring tools" hint="The review that opens when you install or change tools asks for these. Open a project in Monitoring and choose Open Monitoring tools on its page.">
          <a className={a.go} href="#/monitoring">Open Monitoring</a>
        </SettingsRow>
      </SettingsCard>
    </SettingsSection>
    <SettingsSection title="Status page" hint="One file for people outside, on a web host of your own.">
      <SettingsCard padded={false}>
        <SettingsRow title="Public status page" hint="Your website checks on a public page. An admin sets it up under Incidents, Status page.">
          <a className={a.go} href="#/monitoring/incidents">Open Incidents</a>
        </SettingsRow>
      </SettingsCard>
    </SettingsSection>
    <SettingsSection title="Alerts" hint="Where an alert or a reminder is sent.">
      <SettingsCard padded={false}>
        <SettingsRow title="Monitoring alerts" hint="They go to the contact points of Monitoring's own Alertmanager. Open Alerts and choose Contact points.">
          <a className={a.go} href="#/monitoring/alerts">Open Alerts</a>
        </SettingsRow>
        <SettingsRow title="Reminders from the other apps" hint="They go to the notification channels.">
          <a className={a.go} href="#/settings/channels">Open Channels</a>
        </SettingsRow>
      </SettingsCard>
    </SettingsSection>
  </SettingsPage>;
}
