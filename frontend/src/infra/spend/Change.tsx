import { useState } from "react";
import { Failed, Skeleton } from "../discovery/parts";
import shared from "../Infra.module.css";
import { money, useSpendChange, type ChangeCurrency, type Move } from "./api";
import styles from "./Spend.module.css";

const day = (d: string) => new Date(`${d}T00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" });

function Moves({ title, rows, currency }: { title: string; rows: Move[]; currency: string }) {
  const top = Math.max(...rows.map(r => Math.abs(r.change)));
  return (
    <section aria-label={title} className={styles.moves}>
      <h4>{title}</h4>
      <ul className={shared.plain}>
        {rows.map(r => (
          <li key={r.name} data-move={r.change > 0 ? "up" : "down"}>
            <span className={styles.moveName}>{r.name}</span>
            <span className={styles.bar} aria-hidden><span style={{ width: `${Math.max(4, (Math.abs(r.change) / top) * 100)}%` }} /></span>
            <span className={styles.num}>
              {r.state === "new" ? "New" : r.state === "stopped" ? "Stopped" : `${r.change > 0 ? "+" : "-"}${Math.round((Math.abs(r.change) / r.before) * 100)}%`}
              {" "}{r.change > 0 ? "+" : "-"}{money(Math.abs(r.change), currency)}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Sentence({ c, month }: { c: ChangeCurrency; month: boolean }) {
  const diff = Math.round((c.now - c.before) * 100) / 100;
  const than = month ? "the same days of last month" : "the week before";
  return <p className={styles.words}><b>{diff === 0 ? `The same as ${than}` : `${money(Math.abs(diff), c.currency)} ${diff > 0 ? "more" : "less"} than ${than}`}</b>, {money(c.now, c.currency)} against {money(c.before, c.currency)} ({c.currency}).</p>;
}

/** `What changed`: this week or month against the one before, per service and environment. */
export default function Change() {
  const [period, setPeriod] = useState<"week" | "month">("week");
  const q = useSpendChange(period);
  const d = q.data;
  return (
    <section className={`${shared.island} ${styles.change}`} aria-label="What changed">
      <div className={styles.head}>
        <h3>What changed</h3>
        <span role="group" aria-label="Compare" className={styles.actions}>
          {(["week", "month"] as const).map(p => <button key={p} type="button" aria-pressed={period === p} className={`${shared.btn} ${shared.btnSm}`} onClick={() => setPeriod(p)}>{p === "week" ? "Week" : "Month"}</button>)}
        </span>
      </div>
      {q.isPending && <Skeleton what="what changed" />}
      {q.isError && <Failed error={q.error} kept={!!d} retry={() => void q.refetch()} />}
      {d && !d.from && <p className={shared.hint}>{d.kept_since ? `There are not enough kept days to compare yet. OmniKrux has billing days from ${day(d.kept_since)}.` : "No account has billing days to compare yet."}</p>}
      {d?.from && d.to && d.before_from && d.before_to && <p className={shared.hint}>{day(d.from)} to {day(d.to)} against {day(d.before_from)} to {day(d.before_to)}. {day(d.to)} is the newest full day the clouds have billed.</p>}
      {d?.currencies.map(c => (
        <div key={c.currency} className={styles.currency}>
          <Sentence c={c} month={period === "month"} />
          <div className={styles.tables}>
            {c.services.length > 0 && <Moves title="Service" rows={c.services} currency={c.currency} />}
            {c.environments.length > 0 && <Moves title="Environment" rows={c.environments} currency={c.currency} />}
          </div>
          {c.services.length === 0 && c.environments.length === 0 && <p className={shared.hint}>No service or environment moved.</p>}
          {c.changes.length > 0 && <section aria-label="In the same days">
            <h4>In the same days</h4>
            <p className={shared.hint}>Changes made through OmniKrux in these days. They may have nothing to do with the bill.</p>
            <ul className={shared.plain}>{c.changes.map(x => <li key={x.at + x.what}><a className={shared.link} href={x.link}>{x.what}</a> by {x.who}, {day(x.at.slice(0, 10))}</li>)}</ul>
          </section>}
        </div>
      ))}
      {d?.skipped.map(s => <p key={s.id} className={shared.hint}>{s.name} is left out: {s.message}</p>)}
    </section>
  );
}
