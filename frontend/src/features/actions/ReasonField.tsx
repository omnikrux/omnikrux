import type { KeyboardEvent } from "react";
import s from "./ReasonField.module.css";

/** Compliance mode's "why", kept in the audit record. The server refuses a blank one. */
export function ReasonField({ value, onChange, onEnter, disabled }: {
  value: string;
  onChange: (value: string) => void;
  onEnter?: () => void;
  disabled?: boolean;
}) {
  return (
    <label className={s.reason}>
      <span>Reason</span>
      <input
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
      <small>Compliance mode is on. The audit log keeps this.</small>
    </label>
  );
}
