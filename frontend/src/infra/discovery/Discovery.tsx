import { useEffect, useState } from "react";
import type { Account, Resource } from "../api";
import { useCoverage } from "./api";
import { useRunEnd } from "./codify";
import CodeView from "./CodeView";
import CoverageView from "./CoverageView";
import InventoryView from "./InventoryView";
import MapView from "./MapView";
import { plural, ScanFailed } from "./parts";
import ScanView from "./ScanView";
import SplitView from "./SplitView";
import base from "../Infra.module.css";

export type View = { name: "inventory"; type: string | null } | { name: "map" | "coverage" | "scan" | "split" | "code" };

/** `#/infra/inventory`, `#/infra/inventory/<type>`, `#/infra/map`, `#/infra/coverage`, `#/infra/scan`, `#/infra/split`, `#/infra/code`. */
export function viewOf(hash: string): View | null {
  const m = /^#\/infra\/(inventory|map|coverage|scan|split|code)(?:\/([^?]*))?$/.exec(hash);
  if (!m) return null;
  if (m[1] !== "inventory") return { name: m[1] as "map" | "coverage" | "scan" | "split" | "code" };
  try { return { name: "inventory", type: m[2] ? decodeURIComponent(m[2]) : null }; } catch { return { name: "inventory", type: null }; }
}

/** Reads that failed keep their older rows, so the lists must not pass for fresh. */
function Unread() {
  const missed = useCoverage("").data?.accounts.flatMap(a => a.services.filter(s => s.status === "failed" || s.status === "denied")).length ?? 0;
  return missed === 0 ? null : (
    <p className={base.alert} data-tone="warn" role="status"><span>{plural(missed, "read")} failed or {missed === 1 ? "was" : "were"} refused in the last scan, so some of what you see may be missing or older. <a href="#/infra/coverage">See which</a></span></p>
  );
}

export default function Discovery({ view, now, accounts, onCheckPath, onCanvas }: {
  view: View; now: Date; accounts: Account[]; onCheckPath(r: Resource): void; onCanvas(r: Resource): void;
}) {
  useRunEnd();
  const [openId, setOpenId] = useState<string | null>(null);
  const [from, setFrom] = useState<{ id: string; el: HTMLElement | null } | null>(null);
  const place = view.name === "inventory" ? `inventory ${view.type}` : view.name;
  useEffect(() => setOpenId(null), [place]);
  const open = (id: string) => { if (!openId) setFrom({ id, el: document.activeElement as HTMLElement | null }); setOpenId(id); };
  // The row or tile of what was opened; a click can leave the focus on the page itself, and a refresh can replace the element.
  const close = () => {
    setOpenId(null);
    setTimeout(() => (document.querySelector<HTMLElement>(`[data-res="${from?.id}"]`) ?? (from?.el?.isConnected ? from.el : null))?.focus(), 0);
  };
  const inspect = { now, accounts, openId, onOpen: open, onClose: close, onCheckPath, onCanvas };
  return (
    <>
      {view.name !== "scan" && accounts.filter(a => a.state === "failed" && a.error).map(a => <ScanFailed key={a.id} a={a} now={now} />)}
      {(view.name === "inventory" || view.name === "map" || view.name === "split" || view.name === "code") && <Unread />}
      {view.name === "inventory" && <InventoryView type={view.type} {...inspect} />}
      {view.name === "map" && <MapView {...inspect} />}
      {view.name === "coverage" && <CoverageView now={now} />}
      {view.name === "split" && <SplitView {...inspect} />}
      {view.name === "code" && <CodeView {...inspect} />}
      {view.name === "scan" && <ScanView accounts={accounts} now={now} />}
    </>
  );
}
