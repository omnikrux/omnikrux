import { useNow } from "../../hooks/useNow";
import { ago } from "../api";
import shared from "../Infra.module.css";
import { useIncoming } from "./api";
import styles from "./Places.module.css";

/** Commits someone pushed to the repo that changed this environment. Nothing is applied on its own. */
export default function Pushed({ envId, onReview }: { envId: string; onReview(planId: string): void }) {
  const items = useIncoming(envId).data?.items;
  const now = useNow(30_000);
  if (!items?.length) return null;
  return (
    <section className={`${shared.island} ${styles.pushed}`} aria-label="Pushed changes">
      <h2>Pushed change, waiting for apply</h2>
      <ul className={shared.plain}>
        {items.map(i => (
          <li key={i.sha}>
            <div>
              <b>{i.message}</b>
              <small>{i.author} pushed <code>{i.sha.slice(0, 8)}</code> {ago(i.at, now)}.</small>
              {i.why_not && <small className={styles.why}>{i.why_not}</small>}
            </div>
            {i.plan_id && <button type="button" className={`${shared.btn} ${shared.btnPrimary}`} onClick={() => onReview(i.plan_id!)}>Review the plan</button>}
          </li>
        ))}
      </ul>
    </section>
  );
}
