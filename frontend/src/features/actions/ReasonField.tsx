import { useId, type KeyboardEvent, type ReactNode } from "react";
import s from "./ReasonField.module.css";

/** The "why" of a change (compliance mode) or of an unlock, kept in the audit record. The server refuses a blank one. */
export function ReasonField({ value, onChange, onEnter, disabled, action, hint = "Compliance mode is on. The audit log keeps this." }: {
  value: string;
  onChange: (value: string) => void;
  onEnter?: () => void;
  disabled?: boolean;
  /** A button that belongs beside the input. */
  action?: ReactNode;
  hint?: string;
}) {
  const id = useId();
  return (
    <div className={s.reason}>
      <label htmlFor={id}>Reason</label>
      <div>
        <input
          id={id}
          value={value}
          maxLength={500}
          autoFocus
          disabled={disabled}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e: KeyboardEvent<HTMLInputElement>) => {
            // Keys typed here never reach the table's shortcuts; a held Enter never confirms.
            if (e.key !== "Escape" && e.key !== "Tab") e.stopPropagation();
            if (e.key === "Enter" && !e.repeat) {
              e.preventDefault();
              onEnter?.();
            }
          }}
        />
        {action}
      </div>
      <small>{hint}</small>
    </div>
  );
}
