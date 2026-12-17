/** Your account, and who can do what on this console. Loaded only when one of these pages opens, in its own chunk. */
import { useCan } from "../../../api/useCan";
import s from "../SettingsView.module.css";
import { ComplianceSection } from "./ComplianceSection";
import { DirectoryCard } from "./DirectoryCard";
import { MyAccount } from "./MyAccount";
import { PeopleSection } from "./PeopleSection";
import { SessionsSection } from "./SessionsSection";
import { SsoCard } from "./SsoCard";
import { TokensSection } from "./TokensSection";

export default function AccessSettings({ page }: { page: "account" | "people" | "tokens" | "sessions" | "sign-in" | "compliance" }) {
  const admin = useCan("omnikrux", "admin");
  if (page === "account") return <MyAccount />;
  if (page === "tokens") return <TokensSection admin={admin} />;
  if (page === "sessions") return <SessionsSection admin={admin} />;
  if (page === "compliance") return <ComplianceSection admin={admin} />;
  if (page === "people") return <section id="people" aria-labelledby="people-heading" className={s.section}>
    <div className={s.sh}><h2 id="people-heading">People and roles</h2></div>
    <PeopleSection admin={admin} />
  </section>;
  return <section id="sign-in" aria-labelledby="sign-in-heading" className={s.section}>
    <div className={s.sh}><h2 id="sign-in-heading">Sign-in and single sign-on</h2></div>
    <SsoCard admin={admin} />
    <DirectoryCard admin={admin} />
  </section>;
}
