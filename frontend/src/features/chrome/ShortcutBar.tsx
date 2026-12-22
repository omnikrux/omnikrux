import { registerDialogRoot } from "./dialogLifecycle";
import { Fragment, useContext, useEffect, useRef, type KeyboardEvent } from "react";
import { SignedIn, SignedInGrants } from "../../api/session";
import { canDo } from "../../api/useCan";
import { barFor, capsOf, keysFor, pressed, type KeyboardZone, type ShortcutGroup } from "./shortcuts";
import k from "./key.module.css";
import s from "./ShortcutBar.module.css";

function Keys({ keys }: { keys: readonly string[] }) {
  return (
    <>
      {keys.map((key) => (
        <span key={key} className={k.k}>{key}</span>
      ))}
    </>
  );
}

export function AllShortcuts({ groups, onClose }: { groups: readonly ShortcutGroup[]; onClose: () => void }) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const release = registerDialogRoot(dialogRef.current!);
    const back = document.activeElement;
    closeRef.current?.focus();
    return () => {
      if (back instanceof HTMLElement && back.isConnected) back.focus();
      release();
    };
  }, []);
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape" || pressed("help", e)) {
      e.preventDefault();
      onClose();
    }
    if (e.key === "Tab") e.preventDefault(); // one button: focus stays on it
  };
  return (
    <div className={s.backdrop} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div ref={dialogRef} role="dialog" aria-modal="true" aria-label="All shortcuts" tabIndex={-1} className={s.sheet} onKeyDown={onKey}>
        <div className={s.sheetHead}>
          <h2 className={s.title}>Keyboard shortcuts</h2>
          <button ref={closeRef} type="button" className={s.close} onClick={onClose}>
            Close<span className={k.k} aria-hidden="true">Esc</span>
          </button>
        </div>
        <div className={s.groups}>
          {groups.map(([group, rows]) => (
            // Dashboards' long lines get two columns' room (Monitoring only).
            <section key={group} className={rows[0]?.scope === "dashboard" ? `${s.group} ${s.wide}` : s.group} aria-label={group}>
              <h3 className={s.groupTitle}>{group}</h3>
              <dl className={s.list}>
                {rows.map((x) => (
                  <Fragment key={x.id}>
                    <dt><Keys keys={keysFor(x)} /></dt>
                    <dd>{x.label}</dd>
                  </Fragment>
                ))}
              </dl>
            </section>
          ))}
        </div>
      </div>
    </div>
  );
}

/**
 * The key strip along the bottom and the "?" sheet, both for the kind on screen: `s` reads "shell"
 * on pods and "scale" on deployments, as the registry says.
 */
export function ShortcutBar({ kind, zone = "table", onOpen }: { kind?: string; zone?: KeyboardZone; onOpen: () => void }) {
  const user = useContext(SignedIn);
  const grants = useContext(SignedInGrants);
  const readOnly = user !== null && !grants.some((g) => canDo([g], "kubernetes", "operator", { cluster: g.scope?.cluster ?? undefined, namespace: g.scope?.namespace ?? undefined, environment: g.scope?.environment ?? undefined }));
  return (
    <nav className={s.keys} aria-label={`Keyboard shortcuts: ${zone}`} data-page-keys>
      <ul className={s.strip}>
        {barFor(kind, zone, undefined, readOnly).map((x) => (
          <li key={x.id} className={s.item}>
            <Keys keys={x.keys} /> {x.text}
          </li>
        ))}
      </ul>
      {/* Outside the scrolling strip, so it stays reachable when the keys overflow. */}
      <button type="button" className={s.more} aria-haspopup="dialog" onClick={onOpen}>
        <span className={k.k}>{capsOf("help")[0]}</span> all shortcuts
      </button>
    </nav>
  );
}
