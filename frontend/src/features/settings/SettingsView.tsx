import { useEffect, useRef } from "react";
import type { KindInfo } from "../../api/types";
import { PinnedKindsSection } from "./PinnedKindsSection";
import { usePinnedKinds } from "./pinnedKinds";
import { StorageSaveNotices } from "./StorageSaveNotices";
import { AppsSection } from "./AppsSection";
import { AccountsSection } from "./AccountsSection";
import { ClustersSection } from "./ClustersSection";
import { EncryptionSection } from "./EncryptionSection";
import { AddressSection } from "./AddressSection";
import { MailAccountsSection } from "./MailAccountsSection";
import { ChannelsSection } from "./ChannelsSection";
import s from "./SettingsView.module.css";

export function SettingsView({ kinds, saveProblem = null, section, mailReturn }: {
  kinds: readonly KindInfo[] | undefined;
  saveProblem?: string | null;
  section?: "pinned-kinds" | "this-browser" | "address" | "mail-accounts" | "channels";
  /** What the provider's sign-in sent back in the address: `connected` (an account id) or `error` (a code). */
  mailReturn?: { connected?: string; error?: string };
}) {
  const root = useRef<HTMLDivElement>(null);
  const pinned = usePinnedKinds();
  useEffect(() => { if (section) root.current?.querySelector(`#${section}`)?.scrollIntoView?.({ block: "start" }); }, [section]);
  return <div className={s.viewport} ref={root}><div className={s.page}>
    <h1>Settings</h1>
    <AppsSection />
    <AccountsSection />
    <AddressSection />
    <MailAccountsSection ret={mailReturn} />
    <ChannelsSection />
    <ClustersSection />
    <EncryptionSection />
    <PinnedKindsSection kinds={kinds}/>
    <section id="this-browser" aria-labelledby="browser-heading" className={s.section}>
      <h2 id="browser-heading">This browser</h2>
      <p className={s.lede}>Tabs and pinned kinds are saved in this browser only, not shared with anyone.</p>
      {pinned.loadProblem && <div role="alert" className={s.problem}>{pinned.loadProblem} <button type="button" aria-label="Dismiss pinned kinds notice" onClick={pinned.dismissLoadProblem}>Dismiss</button></div>}
      <StorageSaveNotices workspaceProblem={saveProblem} className={s.problem}/>
    </section>
  </div></div>;
}
