import { lazy, Suspense, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { Territory } from "../territories/model";
import { ProductionChip } from "../actions/ClusterLock";
import { ProviderBadge } from "../territories/ProviderBadge";
import { capsOf } from "./shortcuts";
import k from "./key.module.css";
import s from "./TopBar.module.css";

// Opened on a tap: not part of the startup.
const MoreClusters = lazy(() => import("./MoreClusters"));

/** What a scope token needs: the cluster plus its live state and failing count. */
export type ScopeCluster = Pick<Territory, "cluster" | "state" | "message" | "failing" | "discoveryFailed"> & { /** What the failing count counts, plural: "releases". */ noun?: string };

function tokenStatus(c: ScopeCluster): string | undefined {
  if (c.state === "error") return c.message ?? "This cluster reported an error without details";
  if (c.state === "syncing" && c.message) return c.message;
  // Absent: the cluster lacks this kind, or (Ruling R36) couldn't read its API group.
  if (c.state === "absent") return c.discoveryFailed ?? c.message ?? undefined;
  if (c.state === "unknown") return "Not checked yet";
  if (c.state !== "ready") return "Connecting…";
  return undefined;
}

function tokenTitle(c: ScopeCluster): string | undefined {
  const account = c.cluster.source === "cloud" ? c.cluster.cloud?.account_name : undefined;
  return [account, tokenStatus(c)].filter(Boolean).join("\n") || undefined;
}

/** The box's name while it opens the command palette (a dialog); an app's own box names itself. */
const PALETTE_LABEL = "Commands and kinds";

export function TopBar({
  clusters,
  forwards,
  bell,
  account,
  onAudit,
  auditOpen = false,
  onPalette, onHelp, appName, crumb, nav, onAppSettings,
  hint = "pods, deploy, svc, helm…", label = PALETTE_LABEL, prompt = capsOf("kinds")[0], keys = "Control+K :",
}: {
  clusters: ScopeCluster[];
  appName?: string;
  /** Where you are inside the app, drawn after its name: "Kubernetes / Pods · dev". Left out where it would only repeat the name. */
  crumb?: string;
  /** Opens this app's tab in Settings; without it there is no button. */
  onAppSettings?: () => void;
  nav?: { back:()=>void; forward:()=>void; canBack:boolean; canForward:boolean };
  /** The port-forwards control, drawn while any forward exists. */
  forwards?: ReactNode;
  /** The notices bell. */
  bell?: ReactNode;
  /** Who is signed in, with the way to sign out. */
  account?: ReactNode;
  /** Opens the audit log view; without it there is no button. */
  onAudit?: () => void;
  auditOpen?: boolean;
  /** Opens the list of all keys; without it there is no help button. */
  onHelp?: () => void;
  /** Opens the command palette (in Monitoring, its Find); without it the box is a quiet placeholder. */
  onPalette?: () => void;
  /** The box's words, its name, the key drawn before them and its aria-keyshortcuts (an app's own box). */
  hint?: string;
  label?: string;
  prompt?: string;
  keys?: string;
}) {
  // Up to four chips; the ones that do not fit the room become "+N", which lists them.
  const room = useRef<HTMLDivElement>(null);
  const [fit, setFit] = useState(4);
  const plus = useRef<HTMLButtonElement>(null);
  const [more, setMore] = useState<{ top: number; left: number } | null>(null);
  useLayoutEffect(() => {
    const el = room.current;
    if (el && el.scrollWidth > el.clientWidth && fit > 1) setFit(fit - 1);
  });
  // A new width or a new list starts again from four chips.
  useLayoutEffect(() => {
    setFit(4);
    const el = room.current;
    if (!el || !window.ResizeObserver) return;
    let w = el.clientWidth;
    const watch = new ResizeObserver(() => { if (el.clientWidth !== w) { w = el.clientWidth; setFit(4); } });
    watch.observe(el);
    return () => watch.disconnect();
  }, [clusters.length]);
  const shownClusters = clusters.slice(0, fit);
  const hidden = clusters.slice(fit);
  const production = clusters.filter((c) => c.cluster.environment === "production").map((c) => c.cluster.name);
  return (
    <header className={s.top} data-page-keys>
      <div className={s.title}>{appName ?? "OmniKrux"}{crumb && <><span className={s.sep} aria-hidden="true"> / </span><span className={s.crumb}>{crumb}</span></>}</div>
      {production.length > 0 && <ProductionChip title={production.join(", ")} />}
      {nav && <><button className={`okx-btn okx-btn--ghost okx-btn--sm ${s.wide}`} aria-label="Back" title="Back (Alt ←)" disabled={!nav.canBack} onClick={nav.back}>←</button><button className={`okx-btn okx-btn--ghost okx-btn--sm ${s.wide}`} aria-label="Forward" title="Forward (Alt →)" disabled={!nav.canForward} onClick={nav.forward}>→</button></>}
      {clusters.length > 0 && (
        // One cluster is named by the breadcrumb: its chip stays for screen readers (state, failing count) but is not drawn.
        <div className={s.scope} ref={room} data-quiet={clusters.length === 1 || undefined}>
          <span className={s.lbl}>Showing</span>
          {shownClusters.map((c) => (
            <span
              key={c.cluster.id}
              className={`${s.tok} ${fit === 1 ? s.last : ""}`}
              data-testid="scope-token"
              data-state={c.state}
              title={tokenTitle(c)}
            >
              <ProviderBadge provider={c.cluster.provider} />
              <span className={s.name}>{c.cluster.name}</span>
              {c.failing > 0 && (
                <span className={s.cnt} title={`${c.failing} failing ${c.noun ?? ""}`.trim()}>
                  {c.failing}
                  <span className={s.sr}> failing{c.noun ? ` ${c.noun}` : ""}</span>
                </span>
              )}
            </span>
          ))}
          {hidden.length > 0 && <button type="button" ref={plus} className={`${s.tok} ${s.more}`} aria-expanded={more !== null} onClick={(e) => { const r = e.currentTarget.getBoundingClientRect(); setMore(more ? null : { top: r.bottom + 6, left: r.left }); }}>+{hidden.length}<span className={s.sr}> more clusters in view</span></button>}
        </div>
      )}
      {more && <Suspense fallback={null}><MoreClusters at={more} clusters={hidden} except={plus.current} onClose={(back) => { setMore(null); if (back) plus.current?.focus(); }} /></Suspense>}
      {onPalette ? (
        <button
          type="button"
          className={`${s.cmd} ${s.live}`}
          aria-label={label}
          aria-haspopup={label === PALETTE_LABEL ? "dialog" : undefined}
          aria-keyshortcuts={keys}
          onClick={onPalette}
        >
          <b className={s.prompt} aria-hidden="true">{prompt}</b>
          <span className={s.hint}>{hint}</span>
          <span className={s.word} aria-hidden="true">Search</span>
          <span className={`${k.k} ${s.cap}`} aria-hidden="true">{capsOf("palette")[0]}</span>
        </button>
      ) : hint ? (
        <div className={s.cmd} aria-hidden="true">
          {hint}
        </div>
      ) : (
        // No pill to push the right group over.
        <span className={s.spacer} />
      )}
      {onHelp && (
        <button type="button" className="okx-btn okx-btn--ghost okx-btn--icon" aria-label="Keyboard keys" title="Keyboard keys" onClick={onHelp}>
          <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="1.8" /><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 .9-1 1.7M12 17h.01" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" /></svg>
        </button>
      )}
      <div className={s.tools}>
        {forwards}
        {onAudit && (
          <button type="button" className="okx-btn okx-btn--ghost okx-btn--sm" aria-pressed={auditOpen} onClick={onAudit}>
            Audit log
          </button>
        )}
        {onAppSettings && <button type="button" className={`okx-btn okx-btn--ghost okx-btn--sm ${s.wide}`} aria-label={`${appName} settings`} onClick={onAppSettings}>Settings</button>}
        {bell}
        {account}
      </div>
    </header>
  );
}
