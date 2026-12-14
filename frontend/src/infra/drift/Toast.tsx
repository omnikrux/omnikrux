import { useEffect, useRef } from "react";
import shared from "../Infra.module.css";
import styles from "./Drift.module.css";

/** What was just removed, with Undo. It stays until answered, so nobody races a timer. */
export default function Toast({ text, onUndo, onClose }: { text: string; onUndo(): void; onClose(): void }) {
  const undo = useRef<HTMLButtonElement>(null);
  useEffect(() => undo.current?.focus(), [text]);
  return (
    <div className={styles.toast} role="status" onKeyDown={e => { if (e.key === "Escape") onClose(); }}>
      <span>{text}</span>
      <button ref={undo} type="button" className={`${shared.btn} ${shared.btnSm}`} onClick={onUndo}>Undo</button>
      <button type="button" className={`${shared.btn} ${shared.btnSm} ${shared.btnGhost}`} onClick={onClose}>Dismiss</button>
    </div>
  );
}
