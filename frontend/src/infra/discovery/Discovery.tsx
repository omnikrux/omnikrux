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

export type SortKey = "name" | "state" | "created" | "ownership" | "owner";
export type View =
  | { name: "inventory"; type: string | null; sort?: SortKey; dir?: "desc" }
  | { name: "map"; group?: string; focus?: string }
  | { name: "coverage" | "scan" | "split" | "code" };
const SORTS: readonly string[] = ["name", "state", "created", "ownership", "owner"];

/** The inventory's own address, keeping the sort in it. */
export const inventoryHash = (type: string | null, sort?: SortKey, dir?: "desc") =>
  `#/infra/inventory${type ? `/${encodeURIComponent(type)}` : ""}${sort ? `?sort=${sort}${dir ? "&dir=desc" : ""}` : ""}`;
export const mapHash = (group?: string, focus?: string) => {
  const q = new URLSearchParams();
  if (group) q.set("group", group);
  if (focus) q.set("focus", focus);
  return `#/infra/map${q.size ? `?${q}` : ""}`;
};

/** `#/infra/inventory`, `#/infra/inventory/<type>?sort=name&dir=desc`, `#/infra/map?group=<name>&focus=<id>`, `#/infra/coverage`, `#/infra/scan`, `#/infra/split`, `#/infra/code`. */
export function viewOf(hash: string): View | null {
  const m = /^#\/infra\/(inventory|map|coverage|scan|split|code)(?:\/([^?]*))?(?:\?(.*))?$/.exec(hash);
  if (!m) return null;
  const q = new URLSearchParams(m[3]);
  if (m[1] === "map") return { name: "map", ...(q.get("group") ? { group: q.get("group")! } : {}), ...(q.get("focus") ? { focus: q.get("focus")! } : {}) };
  if (m[1] !== "inventory") return { name: m[1] as "coverage" | "scan" | "split" | "code" };
  const sort = SORTS.includes(q.get("sort") ?? "") ? { sort: q.get("sort") as SortKey, ...(q.get("dir") === "desc" ? { dir: "desc" as const } : {}) } : {};
  try { return { name: "inventory", type: m[2] ? decodeURIComponent(m[2]) : null, ...sort }; } catch { return { name: "inventory", type: null, ...sort }; }
}

/** Reads that failed keep their older rows, so the lists must not pass for fresh. */
export const useMissedReads = () => useCoverage("").data?.accounts.flatMap(a => (a.services ?? []).filter(s => s.status === "failed" || s.status === "denied")).length ?? 0;

function Unread() {
  const missed = useMissedReads();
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
  // "Show on map" keeps the resource it points at open; any other move closes the panel.
  useEffect(() => setOpenId(id => (view.name === "map" && view.focus === id ? id : null)), [place]); // eslint-disable-line react-hooks/exhaustive-deps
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
      {view.name === "inventory" && <InventoryView type={view.type} sort={view.sort} dir={view.dir} {...inspect} />}
      {view.name === "map" && <MapView group={view.group} focus={view.focus} {...inspect} />}
      {view.name === "coverage" && <CoverageView now={now} />}
      {view.name === "split" && <SplitView {...inspect} />}
      {view.name === "code" && <CodeView {...inspect} />}
      {view.name === "scan" && <ScanView accounts={accounts} now={now} />}
    </>
  );
}
