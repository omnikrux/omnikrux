import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { getOpenLinks } from "../../features/settings/api/hubAccounts";
import { SettingsField } from "../../features/settings/page";
import h from "../../features/settings/HubSettings.module.css";
import a from "../../features/settings/appPages.module.css";
import c from "./links.module.css";

/** The hub's switch and address, shared by both link screens. An older hub without the switch reads as off. */
export function useOpenLinks() {
  return useQuery({ queryKey: ["hub", "open-links"], queryFn: getOpenLinks, retry: false });
}

/** Where a secret opens, from the address people use to reach OmniKrux. */
export const linkUrl = (address: string, path: string) => `${address.replace(/\/+$/, "")}${path}`;

export const when = (iso: string) => new Date(iso).toLocaleString([], { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
export const day = (iso: string) => new Date(iso).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });

/** Why links cannot be made now, and who can change that. Null when they can. */
export function OffNote({ q }: { q: ReturnType<typeof useOpenLinks> }) {
  if (q.isPending) return <p className={a.note}>Loading…</p>;
  if (q.isError) return <p className={a.note} role="alert">Could not read whether links without sign-in are allowed: {failure(q.error)} <button type="button" className={a.link} onClick={() => void q.refetch()}>Retry</button></p>;
  if (q.data.on) return null;
  return <p className={a.note} role="status">Links without sign-in are turned off, so no link opens. An OmniKrux Admin can turn them on in Settings, <a href="#/settings/address">Address and secret key</a>.</p>;
}

/** A new address, shown this once with a copy button. */
export function Shown({ url, label }: { url: string; label: string }) {
  const [copy, setCopy] = useState<"" | "done" | "failed">("");
  async function copyIt() {
    try { await navigator.clipboard.writeText(url); setCopy("done"); } catch { setCopy("failed"); }
  }
  return <div>
    <div className={c.shown}>
      <SettingsField label={label}>
        <input className={c.mono} readOnly value={url} spellCheck={false} onFocus={e => e.target.select()} />
      </SettingsField>
      <button type="button" className={h.btn} onClick={() => void copyIt()}>{copy === "done" ? "Copied" : "Copy"}</button>
    </div>
    <p className={a.note}>Copy it now: it is shown only this once. Anyone who has it can read what it shows.</p>
    <span className={`${a.note} ${a.live}`} role="status">{copy === "failed" ? "This browser did not allow copying. Select the address and copy it." : ""}</span>
  </div>;
}
