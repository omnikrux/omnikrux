/** Your account, and who can do what on this console. Loaded only when one of these pages opens, in its own chunk. */
import type { ReactNode } from "react";
import { useMe } from "../../../api/session";
import { useCan } from "../../../api/useCan";
import s from "../SettingsView.module.css";
import { ComplianceSection } from "./ComplianceSection";
import { DirectoryCard } from "./DirectoryCard";
import { refusal } from "./model";
import { MyAccount } from "./MyAccount";
import { PeopleSection } from "./PeopleSection";
import { SessionsSection } from "./SessionsSection";
import { SettingsPage, SettingsSection } from "../page";
import { SsoCard } from "./SsoCard";
import { TokensSection } from "./TokensSection";

type Page = "account" | "people" | "tokens" | "sign-in" | "compliance";

export default function AccessSettings({ page }: { page: Page }) {
  const admin = useCan("omnikrux", "admin");
  const me = useMe().data;
  if (page === "account") return <MyAccount />;
  // Shown before the page, so a read-only form never looks like it lost a Save button.
  const note = me && !admin ? <p className={s.notice} role="note">{refusal(me.grants, "omnikrux", "admin", "Changes here need")} Ask an administrator.</p> : null;
  return page === "sign-in" ? <SignIn note={note} admin={admin} /> : <>{note}<Section page={page} admin={admin} /></>;
}

function Section({ page, admin }: { page: Exclude<Page, "account" | "sign-in">; admin: boolean }) {
  if (page === "tokens") return <TokensSection admin={admin} />;
  if (page === "compliance") return <ComplianceSection admin={admin} />;
  return <section id="people" aria-labelledby="people-heading" className={s.section}>
    <div className={s.sh}><h2 id="people-heading">People and roles</h2></div>
    <PeopleSection admin={admin} />
  </section>;
}

function SignIn({ note, admin }: { note: ReactNode; admin: boolean }) {
  return <SettingsPage title="Sign-in and sessions" hint="How people prove who they are, and how long they stay signed in.">
    {note}
    <SettingsSection title="Single sign-on" hint="People sign in with the account they already have at your company."><SsoCard admin={admin} /></SettingsSection>
    <DirectoryCard admin={admin} />
    <SettingsSection title="Session timeouts" hint="A shorter time is safer on shared computers."><SessionsSection admin={admin} /></SettingsSection>
  </SettingsPage>;
}
