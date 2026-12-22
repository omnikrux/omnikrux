import type { CliLogin } from "../../api/types";
import { CLOUD_PROVIDERS } from "./cloudProviders";
import s from "./CloudSettings.module.css";

export function loginWords(login: CliLogin): string {
  const { cli } = CLOUD_PROVIDERS[login.provider];
  if (login.note) return login.note;
  if (login.state === "found") return `${cli} login found`;
  if (login.state === "unreadable") return `The ${cli} login couldn't be read.`;
  return `No ${cli} login yet.`;
}

export function LoginsSection({ logins }: { logins: CliLogin[] }) {
  if (!logins.length) return null;
  return <><ul className={s.logins} aria-label="CLI logins">
    {logins.map(login => (
      <li key={login.provider} data-state={login.state}>
        <span className={s.loginDot} aria-hidden="true" />
        {loginWords(login)}
      </li>
    ))}
  </ul>
  {logins.some(l => l.state === "missing" && !l.note) && <p className={s.muted}>To use a login, share its folder with OmniKrux.</p>}</>;
}
