import type { ReactNode } from "react";
import s from "./page.module.css";

/** The head of a Settings page: the title, one muted sentence and, at the right, one action. */
export function SettingsPage({ title, hint, action, children }: { title: string; hint?: ReactNode; action?: ReactNode; children?: ReactNode }) {
  return <>
    <header className={s.head}><div><h2>{title}</h2>{hint && <p>{hint}</p>}</div>{action && <div className={s.action}>{action}</div>}</header>
    {children}
  </>;
}

/** A part of a page: what it is on the left, its card on the right (one column on a narrow screen). */
export function SettingsSection({ title, hint, children, id }: { title: string; hint?: ReactNode; children: ReactNode; id?: string }) {
  return <section className={s.section} id={id} aria-label={title}>
    <div><h3>{title}</h3>{hint && <p>{hint}</p>}</div>
    <div className={s.body}>{children}</div>
  </section>;
}

/** The card. `padded` (the default) wraps the body in the card's padding; pass false when the children are SettingsRows or a table. */
export function SettingsCard({ children, footer, padded = true }: { children: ReactNode; footer?: ReactNode; padded?: boolean }) {
  return <div className={s.card}>{padded ? <div className={s.pad}>{children}</div> : children}{footer && <div className={s.footer}>{footer}</div>}</div>;
}

/** The footer of a card that saves: status text left, one primary Save right. Save is on only when something changed. */
export function SaveFooter({ label, name, dirty, busy, done, problem }: { label: string; name?: string; dirty: boolean; busy?: boolean; done?: boolean; problem?: string | null }) {
  return <>
    {problem ? <span className={s.status} data-problem role="alert">{problem}</span> : done && !dirty ? <span className={`${s.status} okx-saved`} role="status">Saved.</span> : <span className={s.status} />}
    <button type="submit" className={s.save} aria-label={name} disabled={!dirty || busy}>{busy ? "Saving…" : label}</button>
  </>;
}

/** One setting inside a card: label and hint left, the control right, a hairline between rows. */
export function SettingsRow({ title, hint, children }: { title: ReactNode; hint?: ReactNode; children?: ReactNode }) {
  return <div className={s.row}><div className={s.label}>{title}{hint && <small>{hint}</small>}</div>{children && <div className={s.control}>{children}</div>}</div>;
}

/** A label with its control and hint, for the padded part of a card. Use `unit` for a number: "60 minutes". */
export function SettingsField({ label, hint, unit, children }: { label: ReactNode; hint?: ReactNode; unit?: string; children: ReactNode }) {
  return <label className={s.field}>{label}{unit ? <span className={s.unit}>{children}{unit}</span> : children}{hint && <small>{hint}</small>}</label>;
}

export { s as pageStyles };
