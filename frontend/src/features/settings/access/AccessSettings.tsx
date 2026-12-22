/** Your account, and who can do what on this console. Loaded only when one of these pages opens, in its own chunk. */
import { useMe } from "../../../api/session";
import { useCan } from "../../../api/useCan";
import s from "../SettingsView.module.css";
import { ComplianceSection } from "./ComplianceSection";
import { DirectoryCard } from "./DirectoryCard";
import { refusal } from "./model";
import { MyAccount } from "./MyAccount";
import { PeopleSection } from "./PeopleSection";
import { SessionsSection } from "./SessionsSection";
import { SsoCard } from "./SsoCard";
import { TokensSection } from "./TokensSection";

type Page = "account" | "people" | "tokens" | "sessions" | "sign-in" | "compliance";

export default function AccessSettings({ page }: { page: Page }) {
  const admin = useCan("omnikrux", "admin");
  const me = useMe().data;
  if (page === "account") return <MyAccount />;
  // Shown before the page, so a read-only form never looks like it lost a Save button.
  return <>
    {me && !admin && <p className={s.notice} role="note">{refusal(me.grants, "omnikrux", "admin", "Changes here need")} Ask an administrator.</p>}
    <Section page={page} admin={admin} />
  </>;
}

function Section({ page, admin }: { page: Exclude<Page, "account">; admin: boolean }) {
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
