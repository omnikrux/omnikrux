import { createContext, useContext } from "react";
import { useQuery } from "@tanstack/react-query";
import { getJson } from "./http";

export type Role = "admin" | "operator" | "viewer" | "auditor" | "member";
export type Scope = { cluster?: string; namespace?: string; environment?: string };
export type Grant = { role: Role; app: string; scope: Scope | null };
export type Me = {
  setup: "needed" | "done";
  user: null | { id: string; kind: "user" | "token"; name: string; email: string | null; method: "sso" | "break_glass" | "password" | "token"; actor: string; totp?: boolean; password?: boolean };
  grants: Grant[];
  sso: { configured: boolean; provider: string | null; label: string | null };
};

/** Who the gate says is signed in; the app below reads it so it asks for nothing itself. Null outside the gate. */
export const SignedIn = createContext<Me["user"]>(null);
export const useSignedIn = () => useContext(SignedIn);
/** The signed-in person's grants, kept current by the gate (empty outside it). */
export const SignedInGrants = createContext<Grant[]>([]);

export const ME_KEY = ["hub", "me"] as const;

export function useMe() {
  return useQuery({ queryKey: ME_KEY, queryFn: () => getJson<Me>("/api/hub/me"), retry: false });
}
