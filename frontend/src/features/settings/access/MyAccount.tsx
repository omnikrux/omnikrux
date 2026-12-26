import { lazy, Suspense, useContext, useState } from "react";
import { SignedInGrants, useMe, useSignedIn } from "../../../api/session";
import type { Section } from "../../chrome/AccountDrawer";
import { roleWords } from "../../chrome/AccountMenu";
import { SettingsCard, SettingsPage, SettingsRow, SettingsSection } from "../page";
import { AuthenticatorCard } from "./AuthenticatorCard";
import { ReadTokens } from "./ReadTokens";

const AccountDrawer = lazy(() => import("../../chrome/AccountDrawer"));

/** The signed-in person: the same password, authenticator and sessions drawers as the account menu. */
export function MyAccount() {
  const user = useSignedIn();
  const grants = useContext(SignedInGrants);
  const provider = useMe().data?.sso?.label;
  const [drawer, setDrawer] = useState<Section | null>(null);
  if (!user) return null;
  return <div id="my-account">
    <SettingsPage title="My account" hint="Who you are signed in as, and the ways you sign in.">
      <SettingsSection title="Sign-in" hint="Your name and role, how you sign in, and the sessions you have open.">
        <SettingsCard padded={false}>
          <SettingsRow title={user.name} hint={`${user.email ? `${user.email}. ` : ""}${roleWords(grants)}`} />
          {(user.password || user.method === "sso") && <SettingsRow title={user.password ? "Password" : "Single sign-on"} hint={!user.password && `You sign in with ${provider ?? "single sign-on"}. Change your password there.`}>
            {user.password && <button type="button" onClick={() => setDrawer("password")}>Change</button>}
          </SettingsRow>}
          <SettingsRow title="Sessions" hint="Where you are signed in."><button type="button" onClick={() => setDrawer("sessions")}>Show my sessions</button></SettingsRow>
        </SettingsCard>
        <AuthenticatorCard />
      </SettingsSection>
      <ReadTokens />
    </SettingsPage>
    {drawer && <Suspense fallback={null}><AccountDrawer section={drawer} onClose={() => setDrawer(null)} /></Suspense>}
  </div>;
}
