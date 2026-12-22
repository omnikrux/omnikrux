import type { ReactNode } from "react";
import type { ScanView } from "./model";
import { PageTabs, type TabGroup, type TabPage } from "../design/PageTabs";
import s from "./Secops.module.css";

export type Page = "overview" | "findings" | "images" | "image" | "code" | "where" | "pipelines" | "repos" | "connections" | "settings" | "clusters" | "exposure" | "identity" | "siem" | "detections";

type Props = {
  page: Page; scan: ScanView; counts: { findings: number | null; repos: number | null; clusters: string | null };
  read?: { read: number; total: number }; canScan: boolean; why?: string | null; onScan: () => void; admin: boolean; children: ReactNode;
};

export function Layout({ page, scan, counts, read, canScan, why, onScan, admin, children }: Props) {
  const running = scan.state === "running";
  const link = (id: Page, label: string, count?: ReactNode): TabPage => ({ id, label, href: `#/secops/${id}`, count });
  const groups: TabGroup[] = [
    { name: "Overview", pages: [link("overview", "Overview")] },
    { name: "Findings", pages: [link("findings", "Findings", counts.findings ?? undefined), link("exposure", "Exposure"), link("identity", "Identity")] },
    { name: "Assets", pages: [link("images", "Images"), link("code", "Code"), link("clusters", "Clusters", counts.clusters ?? "Not set up"), link("repos", "Repositories", counts.repos ?? undefined), link("pipelines", "Pipelines"), link("where", "Where is it running?")] },
    { name: "Detections", pages: [link("detections", "Detections"), link("siem", "SIEM")] },
    { name: "Setup", pages: [link("connections", "Connections"), ...(admin ? [link("settings", "Settings")] : [])] },
  ];
  const tools = <>
    <div className={s.scanline} role="status">
      {running ? <><b aria-live="polite">{scan.total ? `Scanning repo ${Math.min(scan.done + 1, scan.total)} of ${scan.total}` : "Scanning"}</b><progress aria-label="Scan progress" value={scan.done} max={scan.total} /></>
        : <><b>{scan.failed ? "The last scan failed" : scan.last ? `Last scan ${scan.last}` : read && read.read > 0 ? "No repository scan yet" : "Not scanned yet"}</b>{read ? `${read.read} of ${read.total} ${read.total === 1 ? "source" : "sources"} read` : ""}</>}
    </div>
    <button className="okx-btn okx-btn--primary" disabled={!canScan || running} onClick={onScan}>{running ? "Scanning..." : "Scan now"}</button>
  </>;
  return (
    <div className={s.app}>
      <h1 className={s.sr}>Security</h1>
      <div className={s.body}>
        <PageTabs label="Security areas" current={page === "image" ? "images" : page} groups={groups} tools={tools} />
        {!canScan && !running && why && <p className={s.tiny} role="note">{why}</p>}
        <main className={`${s.island} ${s.main}`}>{children}</main>
      </div>
    </div>
  );
}
