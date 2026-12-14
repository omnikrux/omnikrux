import { useQueryClient } from "@tanstack/react-query";
import { useSignedIn } from "../../api/session";
import { signOut } from "../../api/signOut";

/** Who is signed in, and the way out. Draws nothing until the hub says who you are. */
export function AccountMenu() {
  const client = useQueryClient();
  const user = useSignedIn();
  if (!user) return null;
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 13 }}>
      <span style={{ maxWidth: "min(24ch, 40vw)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={[user.name, user.email].filter(Boolean).join("\n")}>{user.name}</span>
      <button type="button" className="okx-btn okx-btn--ghost okx-btn--sm" onClick={() => signOut(client).catch(() => {})}>Sign out</button>
    </span>
  );
}
