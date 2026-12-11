import type { QueryClient } from "@tanstack/react-query";
import { fail } from "./http";
import { ME_KEY } from "./session";

/** Signs out, then asks for me again so the gate shows the sign-in screen. */
export async function signOut(client: QueryClient): Promise<void> {
  const res = await fetch("/api/hub/signout", { method: "POST" });
  if (!res.ok) return fail(res);
  await client.invalidateQueries({ queryKey: ME_KEY });
}
