import styles from "../Calendar.module.css";
import { APP_NAME, type WorkItem } from "../api/work";
import Panel from "../Panel";

const dayText = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

/** A task from another app: read here, finished there. */
export default function WorkPanel({ item, today, onClose }: { item: WorkItem; today: string; onClose(): void }) {
  const app = APP_NAME[item.app];
  const late = item.state === "open" && item.due !== null && item.due < today;
  return (
    <Panel label="Task" title={`${app} task`} onClose={onClose} onSubmit={onClose} footer={<a className={`${styles.btn} ${styles.btnPrimary}`} href={item.link}>Open in {app}</a>}>
      <div className={styles.field}><span>Title</span><p>{item.title}</p></div>
      {item.detail && <div className={styles.field}><span>What</span><p>{item.detail}</p></div>}
      <div className={styles.field}><span>Owner</span><p>{item.mine ? "You" : item.owner.name}</p></div>
      <div className={styles.field}><span>Due</span><p>{item.due ? `${dayText(item.due)}${late ? ", overdue" : ""}` : "No due date"}</p></div>
      <div className={styles.field}><span>State</span><p>{item.state === "done" ? "Done" : "Open"}</p></div>
      <p className={styles.hint}>Finish this in {app}.</p>
    </Panel>
  );
}
