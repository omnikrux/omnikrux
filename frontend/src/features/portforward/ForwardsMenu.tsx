import { useEffect, useId, useRef, useState } from "react";
import { failure } from "../../api/http";
import type { ForwardOut } from "../../api/types";
import { CopyButton } from "../inspector/CopyButton";
import { ProviderBadge, knownProvider } from "../territories/ProviderBadge";
import pc from "../territories/provider.module.css";
import { usePortForwards } from "./usePortForwards";
import s from "./ForwardsMenu.module.css";

function ForwardItem({
  forward,
  onStop,
  stopping,
  unknown,
}: {
  forward: ForwardOut;
  onStop: (id: string) => void;
  stopping: boolean;
  /** The last poll failed: what the list said is no longer known to be true. */
  unknown: boolean;
}) {
  const failed = !unknown && forward.state === "error";
  return (
    <li className={`${s.item} ${pc[knownProvider(forward.provider)]}`}>
      <div className={s.top}>
        <ProviderBadge provider={knownProvider(forward.provider)} />
        <span className={s.target}>{`${forward.cluster_name} / ${forward.namespace} / ${forward.name}`}</span>
      </div>
      <div className={s.addr}>
        <span className={s.ports}>{`localhost:${forward.local_port} → ${forward.remote_port}`}</span>
        <CopyButton text={forward.address} label="Copy address" className={s.btn} />
        <button type="button" className={`${s.btn} ${s.stop}`} onClick={() => onStop(forward.id)} disabled={stopping}>
          Stop
        </button>
      </div>
      <p className={s.state} data-state={unknown ? "unknown" : forward.state}>
        <span className={s.shape} data-shape={unknown ? "ring" : failed ? "diamond" : "dot"} aria-hidden="true" />
        {unknown
          ? "Status unknown"
          : failed
            ? (forward.message ?? "This port-forward failed without details. Stop it and start a new one.")
            : "Listening"}
      </p>
    </li>
  );
}

/**
 * The top bar's port-forwards: shown only while one exists. Each is listed with the cluster it
 * reaches, the address on this computer, why it failed if it did, and a way to stop it. The list is
 * read every 5 s; when a read fails it says the list may be out of date rather than pass it off as live.
 */
export function ForwardsMenu({ openRequest = 0, poll = true }: { openRequest?: number; poll?: boolean } = {}) {
  const { query, stop } = usePortForwards(poll);
  const [open, setOpen] = useState(false);
  const [stopping, setStopping] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const id = useId();
  const forwards = query.data ?? [];
  // The forwards live in the console: when it can't be reached they may be gone, so the last good
  // list is shown as unconfirmed rather than as live.
  const unknown = query.isError;

  // Escape and a click elsewhere close it.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  // Asked for from elsewhere (the command palette): open, with focus on the menu's button so
  // Escape and Tab work from there.
  const asked = useRef(openRequest);
  useEffect(() => {
    if (openRequest === asked.current) return;
    asked.current = openRequest;
    setOpen(true);
    button.current?.focus();
  }, [openRequest]);

  // The last one stopped: nothing left to show.
  useEffect(() => {
    if (forwards.length === 0) setOpen(false);
  }, [forwards.length]);

  if (forwards.length === 0) return null;

  const onStop = (forwardId: string) => {
    setStopping(forwardId);
    setError(null);
    stop(forwardId)
      .catch((err: unknown) => setError(failure(err)))
      .finally(() => setStopping(null));
  };
  const label = `${forwards.length} port-forward${forwards.length === 1 ? "" : "s"}`;
  return (
    <div
      ref={root}
      className={s.menu}
      onBlur={(e) => {
        // Tabbing out closes it; a click on something unfocusable is the mousedown handler's.
        if (open && e.relatedTarget instanceof Node && !e.currentTarget.contains(e.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          e.stopPropagation();
          setOpen(false);
          button.current?.focus();
        }
      }}
    >
      <button
        ref={button}
        type="button"
        className={s.trigger}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((o) => !o)}
      >
        {unknown ? <span className={s.unsure} aria-hidden="true" /> : <span className={s.pulse} data-pulse aria-hidden="true" />}
        {label}
        {unknown && <span className={s.unconfirmed} title={failure(query.error, "wait a moment")}>Not confirmed</span>}
      </button>
      {open && (
        <div id={id} role="group" aria-label="Port-forwards" className={s.panel}>
          {query.isError && (
            <p className={s.warn} role="status">
              {failure(query.error, "wait a moment")} This list may be out of date.
            </p>
          )}
          {error && <p className={s.warn} role="alert">{error}</p>}
          <ul className={s.list}>
            {forwards.map((f) => (
              <ForwardItem key={f.id} forward={f} onStop={onStop} stopping={stopping === f.id} unknown={unknown} />
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
