import { useState } from "react";
import { failure } from "../api/http";
import { isLocked } from "./api";
import css from "./Agents.module.css";

/** Runs an action and says in words if it fails; a locked terminal asks for the password again through the status. */
export function useDo() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async <T,>(fn: () => Promise<T>): Promise<T | undefined> => {
    setBusy(true); setError(null);
    try { return await fn(); } catch (e) { setError(isLocked(e) ? "The terminal is locked. Enter your password." : failure(e)); } finally { setBusy(false); }
  };
  return { busy, error, setError, run };
}

export const Err = ({ text }: { text: string | null }) => (text ? <p className={css.error} role="alert">{text}</p> : null);
