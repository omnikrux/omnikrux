import type { ReactNode } from "react";
import { useInstalled } from "../features/shell/installedApps";

/** A link into another app: gone when that app is not installed (the hub's list unknown counts as installed). */
export function OpenIn({ app, href, className, children }: { app: string; href: string; className?: string; children: ReactNode }) {
  return useInstalled().has(app) ? <a className={className} href={href}>{children}</a> : null;
}
