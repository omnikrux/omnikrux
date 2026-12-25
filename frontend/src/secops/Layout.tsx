import type { ReactNode } from "react";
import { useInstalled } from "../features/shell/installedApps";
import type { ScanView } from "./model";
import { PageTabs, type TabGroup, type TabPage } from "../design/PageTabs";
import s from "./Secops.module.css";

export type Page = "overview" | "findings" | "images" | "image" | "code" | "where" | "pipelines" | "repos" | "connections" | "settings" | "clusters" | "exposure" | "identity" | "siem" | "detections";

type Props = {
  page: Page; scan: ScanView; counts: { findings: number | null; repos: number | null; clusters: string | null };
  canScan: boolean; why?: string | null; onScan: () => void; admin: boolean; children: ReactNode;
};

export function Layout({ page, scan, counts, canScan, why, onScan, admin, children }: Props) {
  const kube = useInstalled().has("kubernetes");
  const running = scan.state === "running";
  const link = (id: Page, label: string, count?: ReactNode): TabPage => ({ id, label, href: `#/secops/${id}`, count });
  const groups: TabGroup[] = [
    { name: "Overview", pages: [link("overview", "Overview")] },
    { name: "Findings", pages: [link("findings", "Findings", counts.findings ?? undefined), link("exposure", "Exposure"), link("identity", "Identity")] },
    { name: "Assets", pages: [link("images", "Images"), link("code", "Code"), ...(kube || counts.clusters ? [link("clusters", "Clusters", counts.clusters ?? "Not set up")] : []), link("repos", "Repositories", counts.repos ?? undefined), link("pipelines", "Pipelines"), link("where", "Where is it running?")] },
    { name: "Detections", pages: [link("detections", "Detections"), link("siem", "SIEM")] },
    { name: "Setup", pages: [link("connections", "Connections"), ...(admin ? [link("settings", "Settings")] : [])] },
  ];
  const tools = <>
    <div className={s.scanline} id="scan-state" role="status">
      {running ? <><b aria-live="polite">{scan.total ? `Scanning repo ${Math.min(scan.done + 1, scan.total)} of ${scan.total}` : "Scanning"}</b><progress aria-label="Scan progress" value={scan.done} max={scan.total} /></>
        : <>{(scan.failed || scan.last || canScan || !why) && <b>{scan.failed ? "The last scan failed" : scan.last ? `Last scan ${scan.last}` : "Not scanned yet"}</b>}{!canScan && why && <span id="scan-why">{why}</span>}</>}
    </div>
    <button className="okx-btn okx-btn--primary" style={{ whiteSpace: "nowrap" }} aria-describedby={!canScan && why ? "scan-state scan-why" : "scan-state"} title={!canScan && why ? why : undefined} disabled={!canScan || running} onClick={onScan}>{running ? "Scanning..." : "Scan now"}</button>
  </>;
  return (
    <div className={s.app}>
      <h1 className={s.sr}>Security</h1>
      <div className={s.body}>
        <PageTabs label="Security areas" current={page === "image" ? "images" : page} groups={groups} tools={tools} />
        <main className={`${s.island} ${s.main}`}>{children}</main>
      </div>
    </div>
  );
}
