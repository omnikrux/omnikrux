import { useState } from "react";
import { failure } from "../../api/http";
import styles from "../Calendar.module.css";
import css from "./OnCall.module.css";

/** A whole number from 0 to 366 as `[ - ] 25 [ + ]`, with Save and Cancel. Blur does not save. */
export default function Stepper({ label, value, onSave, onClose }: { label: string; value: number | null; onSave(v: number): Promise<void>; onClose(): void }) {
  const [text, setText] = useState(value === null ? "" : String(value));
  const [error, setError] = useState<string | null>(null);
  const num = Number(text);
  const step = (n: number) => { setError(null); setText(String(Math.min(366, Math.max(0, (Number.isInteger(num) && text.trim() ? num : value ?? 0) + n)))); };
  const save = async () => {
    if (!/^\d+$/.test(text.trim()) || Number(text) > 366) return setError(`${label} is a whole number from 0 to 366.`);
    try { if (Number(text) !== value) await onSave(Number(text)); onClose(); } catch (err) { setError(failure(err)); }
  };
  const err = `${label.replace(/\s/g, "-")}-err`;
  return (
    <div className={css.stepWrap}>
      <div className={css.stepper} data-invalid={error ? true : undefined}>
        <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label={`Less ${label.toLowerCase()}`} onClick={() => step(-1)}>−</button>
        <input type="text" inputMode="numeric" aria-label={label} aria-invalid={error ? true : undefined} aria-describedby={error ? err : undefined} value={text} autoFocus onFocus={e => e.currentTarget.select()}
          onChange={e => { setText(e.target.value); setError(null); }}
          onKeyDown={e => {
            if (e.key === "ArrowUp" || e.key === "ArrowDown") { e.preventDefault(); step((e.key === "ArrowUp" ? 1 : -1) * (e.shiftKey ? 5 : 1)); }
            else if (e.key === "Enter") { e.preventDefault(); void save(); }
            else if (e.key === "Escape") { e.stopPropagation(); onClose(); }
          }} />
        <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label={`More ${label.toLowerCase()}`} onClick={() => step(1)}>+</button>
      </div>
      <span className={styles.hint}>0 to 366</span>
      {error && <p id={err} className={styles.err} role="alert">{error}</p>}
      <div className={css.stepActs}>
        <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} onClick={() => void save()}>Save</button>
        <button type="button" className={`${styles.btn} ${styles.btnGhost}`} onClick={onClose}>Cancel</button>
      </div>
    </div>
  );
}
