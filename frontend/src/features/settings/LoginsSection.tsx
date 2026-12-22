import type { CliLogin } from "../../api/types";
import { CLOUD_PROVIDERS } from "./cloudProviders";
import h from "./HubSettings.module.css";
import { SettingsCard, SettingsSection, pageStyles as ps } from "./page";

export function loginWords(login: CliLogin): string {
  const { cli } = CLOUD_PROVIDERS[login.provider];
  if (login.note) return login.note;
  if (login.state === "found") return `${cli} login found`;
  if (login.state === "unreadable") return `The ${cli} login couldn't be read.`;
  return `No ${cli} login yet.`;
}

export function LoginsSection({ logins }: { logins: CliLogin[] }) {
  if (!logins.length) return null;
  const missing = logins.some(l => l.state === "missing" && !l.note);
  return <SettingsSection title="Command line logins" hint={missing ? "OmniKrux can use a login you already made with a cloud's command line tool, once you share that tool's folder with OmniKrux." : "Logins made with a cloud's command line tool, which OmniKrux can use."}>
    <SettingsCard padded={false}>
      <div role="list" aria-label="CLI logins">
        {logins.map(login => <div role="listitem" key={login.provider} data-state={login.state} className={ps.row}>
          <div className={ps.label}>{loginWords(login)}</div>
          <span className={ps.control}><span className={`${h.chip} ${login.state === "found" ? h.ok : login.state === "unreadable" ? h.warn : ""}`}>{login.state === "found" ? "Found" : login.state === "unreadable" ? "Unreadable" : "Not found"}</span></span>
        </div>)}
      </div>
    </SettingsCard>
  </SettingsSection>;
}
