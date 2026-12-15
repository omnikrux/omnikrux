import type { ReactNode } from "react";
import { AREAS, type AreaId, type ScanView } from "./model";
import { Empty, Head } from "./parts";
import s from "./Secops.module.css";

export type Page = "overview" | "findings" | "images" | "image" | "code" | "where" | "pipelines" | "repos" | "connections" | "settings" | "clusters" | "exposure" | "identity" | AreaId;
const MAIN: [Page, string][] = [["overview", "Overview"], ["findings", "Findings"], ["images", "Images"], ["code", "Code"], ["clusters", "Clusters"], ["exposure", "Exposure"], ["identity", "Identity"], ["pipelines", "Pipelines"], ["repos", "Repositories"], ["connections", "Connections"]];

type Props = {
  page: Page; onPage: (p: Page) => void; scan: ScanView; counts: { findings: number | null; repos: number | null; clusters: string | null };
  canScan: boolean; onScan: () => void; admin: boolean; children: ReactNode;
};

export function Layout({ page, onPage, scan, counts, canScan, onScan, admin, children }: Props) {
  const running = scan.state === "running";
  const item = (p: Page, label: string, extra?: ReactNode) => (
    <button key={p} className={s.nav} aria-current={page === p || (p === "images" && page === "image") ? "page" : undefined} onClick={() => onPage(p)}>{label}{extra}</button>
  );
  return (
    <div className={s.app}>
      <header className={s.top}><h1>Security</h1><button className="okx-btn okx-btn--sm" style={{ marginLeft: "auto" }} aria-current={page === "where" ? "page" : undefined} onClick={() => onPage("where")}>Where is it running?</button></header>
      <div className={s.body}>
        <nav className={`${s.island} ${s.menu}`} aria-label="Security areas">
          <button className={`okx-btn okx-btn--primary ${s.scanbtn}`} disabled={!canScan || running} onClick={onScan}>{running ? "Scanning..." : "Scan now"}</button>
          {MAIN.map(([p, l]) => item(p, l, p === "findings" && counts.findings !== null ? <b>{counts.findings}</b> : p === "repos" && counts.repos !== null ? <b>{counts.repos}</b> : p === "clusters" ? <b>{counts.clusters ?? "Not set up"}</b> : undefined))}
          {admin && item("settings", "Settings")}
          <div className={s.grp}>Areas to set up</div>
          {(Object.keys(AREAS) as AreaId[]).map(a => item(a, AREAS[a][0], <b>Not set up</b>))}
          <div className={s.scanline}>
            {running ? <><b aria-live="polite">{scan.total ? `Scanning repo ${Math.min(scan.done + 1, scan.total)} of ${scan.total}` : "Scanning"}</b><progress aria-label="Scan progress" value={scan.done} max={scan.total} style={{ width: "100%" }} /></>
              : <><b>{scan.last ? `Last scan ${scan.last}` : "Not scanned yet"}</b>Scans every day. {scan.repos} {scan.repos === 1 ? "repo" : "repos"} read.</>}
          </div>
        </nav>
        <main className={`${s.island} ${s.main}`}>{children}</main>
      </div>
    </div>
  );
}

/** A later area: how to set it up, never numbers. */
export function NotSetUp({ area }: { area: AreaId }) {
  const [name, text] = AREAS[area];
  return (
    <>
      <Head title={name} />
      <Empty title={`${name} is not set up`}>{text} It is added in a later step of Security.</Empty>
    </>
  );
}
