/** Who can do what on this console. Loaded only for people who may see it, in its own chunk. */
import { useCan } from "../../../api/useCan";
import s from "../SettingsView.module.css";
import { AuthenticatorCard } from "./AuthenticatorCard";
import { ComplianceSection } from "./ComplianceSection";
import { DirectoryCard } from "./DirectoryCard";
import { PeopleSection } from "./PeopleSection";
import { SessionsSection } from "./SessionsSection";
import { SsoCard } from "./SsoCard";
import { TokensSection } from "./TokensSection";

export default function AccessSettings() {
  const admin = useCan("omnikrux", "admin");
  return <>
    <section id="people" aria-labelledby="people-heading" className={s.section}>
      <div className={s.sh}><h2 id="people-heading">People and roles</h2></div>
      <SsoCard admin={admin} />
      <DirectoryCard admin={admin} />
      <AuthenticatorCard />
      <PeopleSection admin={admin} />
    </section>
    <TokensSection admin={admin} />
    <SessionsSection admin={admin} />
    <ComplianceSection admin={admin} />
  </>;
}
