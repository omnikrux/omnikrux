import { registerDialogRoot } from "./dialogLifecycle";
import { Fragment, useEffect, useRef, type KeyboardEvent } from "react";
import type { AppId } from "../shell/workspace";
import { keysFor, pressed } from "./shortcuts";
import { allGroups } from "./shortcutGroups";
import k from "./key.module.css";
import s from "./ShortcutBar.module.css";
import { Keys } from "./ShortcutBar";

export function AllShortcuts({ kind, app, installed, onClose }: { kind?: string; app?: AppId; installed?: readonly string[]; onClose: () => void }) {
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
    <div className={`okx-scrim ${s.backdrop}`} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div ref={dialogRef} role="dialog" aria-modal="true" aria-label="All shortcuts" tabIndex={-1} className={s.sheet} onKeyDown={onKey}>
        <div className={s.sheetHead}>
          <h2 className={s.title}>Keyboard shortcuts</h2>
          <button ref={closeRef} type="button" className={s.close} onClick={onClose}>
            Close<span className={k.k} aria-hidden="true">Esc</span>
          </button>
        </div>
        <div className={s.groups}>
          {allGroups(kind, app, installed).map(([group, rows]) => (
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

