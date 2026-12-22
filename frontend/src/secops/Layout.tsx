import type { ReactNode } from "react";
import type { ScanView } from "./model";
import s from "./Secops.module.css";

export type Page = "overview" | "findings" | "images" | "image" | "code" | "where" | "pipelines" | "repos" | "connections" | "settings" | "clusters" | "exposure" | "identity" | "siem" | "detections";
const MAIN: [Page, string][] = [["overview", "Overview"], ["findings", "Findings"], ["images", "Images"], ["code", "Code"], ["clusters", "Clusters"], ["exposure", "Exposure"], ["identity", "Identity"], ["detections", "Detections"], ["siem", "SIEM"], ["pipelines", "Pipelines"], ["repos", "Repositories"], ["connections", "Connections"]];

type Props = {
  page: Page; onPage: (p: Page) => void; scan: ScanView; counts: { findings: number | null; repos: number | null; clusters: string | null };
  read?: { read: number; total: number }; canScan: boolean; why?: string | null; onScan: () => void; admin: boolean; children: ReactNode;
};

export function Layout({ page, onPage, scan, counts, read, canScan, why, onScan, admin, children }: Props) {
  const running = scan.state === "running";
  const item = (p: Page, label: string, extra?: ReactNode) => (
    <button key={p} className="okx-menu__item" aria-current={page === p || (p === "images" && page === "image") ? "page" : undefined} onClick={() => onPage(p)}>{label}{extra}</button>
  );
  return (
    <div className={s.app}>
      <header className={s.top}><h1>Security</h1><button className="okx-btn okx-btn--sm" style={{ marginLeft: "auto" }} aria-current={page === "where" ? "page" : undefined} onClick={() => onPage("where")}>Where is it running?</button></header>
      <div className={s.body}>
        <nav className={`${s.island} ${s.menu} okx-menu`} aria-label="Security areas">
          <button className={`okx-btn okx-btn--primary ${s.scanbtn}`} disabled={!canScan || running} title={!canScan && why ? why : undefined} onClick={onScan}>{running ? "Scanning..." : "Scan now"}</button>
          {!canScan && !running && why && <small className={s.tiny} role="note">{why}</small>}
          <div className="okx-menu__group okx-menu__group--bare">
          {MAIN.map(([p, l]) => item(p, l, p === "findings" && counts.findings !== null ? <b className="okx-menu__count">{counts.findings}</b> : p === "repos" && counts.repos !== null ? <b className="okx-menu__count">{counts.repos}</b> : p === "clusters" ? <b className="okx-menu__count">{counts.clusters ?? "Not set up"}</b> : undefined))}
          {admin && item("settings", "Settings")}
          </div>
          <div className={s.scanline}>
            {running ? <><b aria-live="polite">{scan.total ? `Scanning repo ${Math.min(scan.done + 1, scan.total)} of ${scan.total}` : "Scanning"}</b><progress aria-label="Scan progress" value={scan.done} max={scan.total} style={{ width: "100%" }} /></>
              : <><b>{scan.failed ? "The last scan failed" : scan.last ? `Last scan ${scan.last}` : read && read.read > 0 ? "No repository scan yet" : "Not scanned yet"}</b>Scans every day.{read ? ` ${read.read} of ${read.total} ${read.total === 1 ? "source" : "sources"} read.` : ""}</>}
          </div>
        </nav>
        <main className={`${s.island} ${s.main}`}>{children}</main>
      </div>
    </div>
  );
}
