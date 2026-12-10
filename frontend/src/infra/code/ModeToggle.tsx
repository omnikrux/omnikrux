import { setMode, useMode, type Mode } from "./mode";
import styles from "./Code.module.css";

const MODES: [Mode, string][] = [["interactive", "Interactive"], ["code", "Code"]];

export default function ModeToggle({ value, onChange = setMode, label = "Mode" }: { value?: Mode; onChange?(m: Mode): void; label?: string }) {
  const own = useMode();
  const mode = value ?? own;
  return (
    <span className={styles.toggle} role="group" aria-label={label}>
      {MODES.map(([id, text]) => <button key={id} type="button" aria-pressed={mode === id} onClick={() => onChange(id)}>{text}</button>)}
    </span>
  );
}
