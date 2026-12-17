import { lazy, Suspense, useContext, useState } from "react";
import { SignedInGrants, useMe, useSignedIn } from "../../../api/session";
import type { Section } from "../../chrome/AccountDrawer";
import { roleWords } from "../../chrome/AccountMenu";
import s from "../SettingsView.module.css";
import { AuthenticatorCard } from "./AuthenticatorCard";

const AccountDrawer = lazy(() => import("../../chrome/AccountDrawer"));

/** The signed-in person: the same password, authenticator and sessions drawers as the account menu. */
export function MyAccount() {
  const user = useSignedIn();
  const grants = useContext(SignedInGrants);
  const provider = useMe().data?.sso?.label;
  const [drawer, setDrawer] = useState<Section | null>(null);
  if (!user) return null;
  return <section id="my-account" aria-labelledby="my-account-heading" className={s.section}>
    <div className={s.sh}><h2 id="my-account-heading">My account</h2></div>
    <ul className={s.group}>
      <li className={s.line}><span className={s.lab}>{user.name}<small>{user.email ? `${user.email}. ` : ""}{roleWords(grants)}</small></span></li>
      {(user.password || user.method === "sso") && <li className={s.line}>
        <span className={s.lab}>Password and authenticator{!user.password && <small>You sign in with {provider ?? "single sign-on"}. Change your password there.</small>}</span>
        {user.password && <button type="button" onClick={() => setDrawer("password")}>Change</button>}
      </li>}
      <li className={s.line}><span className={s.lab}>Sessions<small>Where you are signed in.</small></span><button type="button" onClick={() => setDrawer("sessions")}>Show my sessions</button></li>
    </ul>
    <AuthenticatorCard />
    {drawer && <Suspense fallback={null}><AccountDrawer section={drawer} onClose={() => setDrawer(null)} /></Suspense>}
  </section>;
}
