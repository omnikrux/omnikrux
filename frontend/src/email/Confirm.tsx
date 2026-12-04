import { Dialog } from "./Dialog";
import s from "./EmailApp.module.css";

/** The app's own yes or no box, for what cannot be undone. Cancel has the focus first. */
export function Confirm({ title, text, action, onYes, onNo, plain }: { title: string; text: string; action: string; onYes(): void; onNo(): void; plain?: boolean }) {
  return (
    <Dialog label={title} onClose={onNo} alert>
      <h2 className={s.dialogTitle}>{title}</h2>
      <p>{text}</p>
      <div className={s.actions}>
        <button type="button" className={s.ghost} data-first onClick={onNo}>Cancel</button>
        <button type="button" className={plain ? s.primary : s.danger} onClick={onYes}>{action}</button>
      </div>
    </Dialog>
  );
}
