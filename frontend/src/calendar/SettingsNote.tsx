import type { ReactNode } from "react";

/** A short settings page for an app that has nothing of its own to set yet: what it uses, and where that is set. */
export function SettingsNote({ title, children }: { title: string; children: ReactNode }) {
  return <section aria-label={title} style={{ maxWidth: "70ch", lineHeight: 1.5 }}>
    <h2 style={{ margin: "0 0 8px", fontSize: 18, fontWeight: 600 }}>{title}</h2>
    {children}
  </section>;
}
