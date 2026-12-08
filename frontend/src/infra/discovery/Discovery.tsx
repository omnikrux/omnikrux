import { useEffect, useState } from "react";
import { ago, type Account, type Resource } from "../api";
import CoverageView from "./CoverageView";
import InventoryView from "./InventoryView";
import MapView from "./MapView";
import ScanView from "./ScanView";
import base from "../Infra.module.css";

export type View = { name: "inventory"; type: string | null } | { name: "map" | "coverage" | "scan" };

/** `#/infra/inventory`, `#/infra/inventory/<type>`, `#/infra/map`, `#/infra/coverage`, `#/infra/scan`. */
export function viewOf(hash: string): View | null {
  const m = /^#\/infra\/(inventory|map|coverage|scan)(?:\/([^?]*))?$/.exec(hash);
  if (!m) return null;
  if (m[1] !== "inventory") return { name: m[1] as "map" | "coverage" | "scan" };
  try { return { name: "inventory", type: m[2] ? decodeURIComponent(m[2]) : null }; } catch { return { name: "inventory", type: null }; }
}

export default function Discovery({ view, now, accounts, onCheckPath, onCanvas }: {
  view: View; now: Date; accounts: Account[]; onCheckPath(r: Resource): void; onCanvas(r: Resource): void;
}) {
  const [openId, setOpenId] = useState<string | null>(null);
  const [opener, setOpener] = useState<HTMLElement | null>(null);
  const place = view.name === "inventory" ? `inventory ${view.type}` : view.name;
  useEffect(() => setOpenId(null), [place]);
  const open = (id: string) => { if (!openId) setOpener(document.activeElement as HTMLElement | null); setOpenId(id); };
  const close = () => { setOpenId(null); setTimeout(() => opener?.isConnected && opener.focus(), 0); };
  const inspect = { now, accounts, openId, onOpen: open, onClose: close, onCheckPath, onCanvas };
  return (
    <>
      {view.name !== "scan" && accounts.filter(a => a.state === "failed" && a.error).map(a => (
        <p key={a.id} className={base.alert} data-tone="warn" role="alert"><span><b>{a.name} could not be scanned.</b> {a.error!.message} {a.updated_at ? `What you see of it was read ${ago(a.updated_at, now)}.` : "Nothing was read from it yet."}</span></p>
      ))}
      {view.name === "inventory" && <InventoryView type={view.type} {...inspect} />}
      {view.name === "map" && <MapView {...inspect} />}
      {view.name === "coverage" && <CoverageView now={now} />}
      {view.name === "scan" && <ScanView accounts={accounts} now={now} />}
    </>
  );
}
