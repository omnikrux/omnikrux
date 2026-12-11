import { useEffect, useRef, useState, type FormEvent } from "react";
import { useCan } from "../../api/useCan";
import { useCanChange } from "../roles";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { useNow } from "../../hooks/useNow";
import { ago, providerOf, type Account } from "../api";
import { Failed, plural, Skeleton } from "../discovery/parts";
import shared from "../Infra.module.css";
import { CATEGORIES, dismiss, GRADE_KEY, reopen, SEVERITIES, STATUSES, useFindings, useGrade, type Finding, type Status, type Summary } from "./api";
import { FixButton, Seal, SEVERITY_TONE } from "./parts";
import styles from "./Grade.module.css";

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** The one line under the account letter: the weakest category that has something to fix. */
export function pulledBy(g: Pick<Summary, "categories">): string | null {
  const worst = g.categories.filter(c => c.open > 0 && c.score !== null).sort((a, b) => a.score! - b.score!)[0];
  return worst ? `${cap(worst.category)} has the lowest score: ${plural(worst.open, "open finding")}.` : null;
}

function Card({ f, onOpen, onDone }: { f: Finding; onOpen(id: string): void; onDone(text: string): void }) {
  // null: never asked; false: cancelled, so the button that comes back takes the focus.
  const [asking, setAsking] = useState<boolean | null>(null);
  const [reason, setReason] = useState("");
  const client = useQueryClient();
  const operator = useCanChange(f.environment_id ? { id: f.environment_id, service: f.environment_service ?? "" } : undefined);
  const act = useMutation({
    mutationFn: () => (f.status === "dismissed" ? reopen(f.id) : dismiss(f.id, reason.trim())),
    onSuccess: () => onDone(`${f.status === "dismissed" ? "Reopened" : "Dismissed"}: ${f.title} on ${f.resource_name}`),
    // A refusal (already dismissed, already open) means the card is old.
    onSettled: () => client.invalidateQueries({ queryKey: GRADE_KEY }),
  });
  const submit = (e: FormEvent) => { e.preventDefault(); if (reason.trim()) act.mutate(); };
  const title = `grade-${f.id}`;
  return (
    <li className={`${shared.island} ${styles.card}`} data-tone={SEVERITY_TONE[f.severity]} aria-labelledby={title}>
      <div className={styles.cardHead}>
        <h4 id={title}>{f.title}</h4>
        <span className={shared.badge}>{cap(f.category)}</span>
      </div>
      <p className={styles.where}>
        <button type="button" className={`${shared.link} ${styles.res}`} onClick={() => onOpen(f.resource_id)}>{f.resource_name}</button>
        <span>{f.resource_type}, {providerOf(f.provider).label}{f.region ? `, ${f.region}` : ""}{f.environment_name ? `, state ${f.environment_name}` : ""}</span>
      </p>
      <p className={styles.why}>{f.why}</p>
      <p className={styles.fix}><b>Fix</b> {f.fix}</p>
      {f.status === "dismissed" && <p className={styles.note}>Dismissed{f.dismissed_by && ` by ${f.dismissed_by}`}{f.dismissed_at && ` on ${new Date(f.dismissed_at).toLocaleDateString()}`}: {f.reason}</p>}
      {f.status === "resolved" && <p className={styles.note}>Resolved: a later scan no longer found this.</p>}
      {operator && f.status === "open" && !asking && <div className={styles.acts}>{f.fixable && <FixButton id={f.id} title={f.title} environment={f.environment_id} service={f.environment_service} />}<button type="button" autoFocus={asking === false} className={`${shared.btn} ${shared.btnSm}`} onClick={() => setAsking(true)}>Dismiss</button></div>}
      {f.status === "open" && asking && (
        <form className={styles.acts} onSubmit={submit} onKeyDown={e => { if (e.key === "Escape") setAsking(false); }}>
          <label className={styles.reason}><span>Why is this fine?</span>
            <input autoFocus className={shared.field} value={reason} maxLength={500} required onChange={e => setReason(e.target.value)} /></label>
          <button type="submit" className={`${shared.btn} ${shared.btnPrimary}`} disabled={act.isPending || !reason.trim()}>Dismiss finding</button>
          <button type="button" className={`${shared.btn} ${shared.btnGhost}`} onClick={() => setAsking(false)}>Cancel</button>
        </form>
      )}
      {operator && f.status === "dismissed" && <div className={styles.acts}><button type="button" className={`${shared.btn} ${shared.btnSm}`} disabled={act.isPending} onClick={() => act.mutate()}>Reopen</button></div>}
      {act.isError && <p className={`${shared.alert} ${styles.error}`} data-tone="bad" role="alert">{failure(act.error)}</p>}
    </li>
  );
}

function Pick({ label, value, all, options, onChange }: { label: string; value: string; all: string; options: [string, string][]; onChange(v: string): void }) {
  return (
    <label className={styles.pick}><span>{label}</span>
      <select className={shared.field} value={value} onChange={e => onChange(e.target.value)}>
        <option value="">{all}</option>
        {options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
      </select>
    </label>
  );
}

/** `#/infra/grade`: the letter, what pulls it down, and every finding with its fix. */
export default function Grade({ accounts, onOpen }: { accounts: Account[]; onOpen(id: string): void }) {
  const now = useNow(30_000);
  const [chosen, setEnvironment] = useState("");
  const [category, setCategory] = useState("");
  const [severity, setSeverity] = useState("");
  const [status, setStatus] = useState<Status>("open");
  const [done, setDone] = useState("");
  const said = useRef<HTMLParagraphElement>(null);
  useEffect(() => { said.current?.focus(); }, [done]);
  const all = useGrade();
  const states = all.data?.states ?? [];
  // A state that has gone since it was chosen is no filter.
  const environment = states.some(s => s.environment_id === chosen) ? chosen : "";
  const shown = useGrade(environment ? { environment } : {});
  const list = useFindings({ environment, category, severity, status });
  const g = shown.data;
  const filtered = !!(environment || category || severity);
  const items = list.data?.items ?? [];
  const heading = <h2 className={styles.heading}>Grade</h2>;
  const viewer = useCan("infra", "viewer");

  if (all.data && !all.data.graded_at) return (
    <div className={styles.page}>
      {heading}
      <div className={`${shared.island} ${styles.empty}`}>
        {accounts.some(a => a.updated_at)
          ? <p>Not graded yet. The grade is worked out at the end of the next scan.</p>
          : <p>Scan an account to grade it. {viewer && <a href="#/infra/coverage">See what is connected</a>}</p>}
      </div>
    </div>
  );

  return (
    <div className={styles.page}>
      {heading}
      {shown.isPending && <Skeleton what="the grade" />}
      {shown.isError && <Failed error={shown.error} kept={!!g} retry={() => void shown.refetch()} />}
      {g && (
        <>
          <div className={`${shared.island} ${styles.hero}`}>
            <Seal size="lg" score={g.score} letter={g.letter} />
            <div>
              <p className={styles.score}>{g.score === null ? "Not graded" : <><b>{g.score}</b> of 100{environment && ` in ${states.find(s => s.environment_id === environment)?.name ?? "this state"}`}</>}</p>
              <p>{pulledBy(g) ?? (g.checked > 0 ? "Nothing open pulls it down." : "No rule could run.")}</p>
              <p className={shared.hint}>
                {SEVERITIES.map(s => `${g.counts[s]} ${s}`).join(", ")} open. {plural(g.checked, "rule")} ran{g.graded_at && <>, graded <time dateTime={g.graded_at} title={new Date(g.graded_at).toLocaleString()}>{ago(g.graded_at, now)}</time></>}.
              </p>
            </div>
          </div>
          {(g.not_checked > 0 || g.not_checked_why.length > 0) && (
            <details className={styles.unchecked}>
              <summary>{g.not_checked === 0 ? "Some resources could not be fully checked" : g.not_checked === 1 ? "1 rule could not run, so it is not counted" : `${g.not_checked.toLocaleString()} rules could not run, so they are not counted`}</summary>
              <ul className={shared.plain}>{g.not_checked_why.map((w, i) => <li key={i}><b>{w.service}</b> {w.reason}</li>)}</ul>
            </details>
          )}
          <ul className={`${shared.plain} ${styles.cats}`} aria-label="Categories">
            {g.categories.map(c => (
              <li key={c.category}>
                <button type="button" className={`${shared.island} ${styles.tile}`} aria-pressed={category === c.category} onClick={() => setCategory(category === c.category ? "" : c.category)}>
                  <Seal score={c.score} letter={c.letter} />
                  <span><b>{cap(c.category)}</b><small>{c.score === null ? "Not graded" : `${c.score} of 100, ${c.open} open`}</small></span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
      {states.length > 0 && (
        <section className={`${shared.island} ${styles.states}`} aria-labelledby="grade-states">
          <h3 id="grade-states">States</h3>
          <ul className={shared.plain}>
            {states.map(s => (
              <li key={s.environment_id}>
                <button type="button" aria-pressed={environment === s.environment_id} onClick={() => setEnvironment(environment === s.environment_id ? "" : s.environment_id)}>
                  <Seal size="sm" score={s.score} letter={s.letter} />
                  <b>{s.name}</b>
                  <small>{s.score === null ? "Not graded" : `${s.score} of 100`}</small>
                  <small>{s.open} open</small>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      <div className={styles.filters} role="group" aria-label="Filter findings">
        {STATUSES.map(s => <button key={s} type="button" className="okx-chip" aria-pressed={status === s} onClick={() => setStatus(s)}>{cap(s)}</button>)}
        {states.length > 0 && <Pick label="State" all="All states" value={environment} options={states.map(s => [s.environment_id, s.name])} onChange={setEnvironment} />}
        <Pick label="Category" all="All categories" value={category} options={CATEGORIES.map(c => [c, cap(c)])} onChange={setCategory} />
        <Pick label="Severity" all="All severities" value={severity} options={SEVERITIES.map(s => [s, cap(s)])} onChange={setSeverity} />
      </div>
      {done && <p ref={said} tabIndex={-1} className={styles.done} role="status">{done}</p>}
      {list.isPending && <Skeleton what="findings" lines={4} />}
      {list.isError && <Failed error={list.error} kept={!!list.data} retry={() => void list.refetch()} />}
      {list.data && items.length === 0 && (
        <div className={`${shared.island} ${styles.empty}`}>
          <p>{filtered ? `No ${status} findings match these filters.`
            : status !== "open" ? `No ${status} findings.`
            : !g ? "No findings."
            : g.checked === 0 ? "No rule could run, so there are no findings."
            : `No findings. ${plural(g.checked, "rule")} passed${g.resources === undefined ? "" : ` across ${plural(g.resources, "resource")}`}.`}</p>
        </div>
      )}
      {SEVERITIES.map(level => {
        const mine = items.filter(f => f.severity === level);
        return mine.length > 0 && (
          <section key={level} aria-labelledby={`grade-${level}`} className={styles.group}>
            <h3 id={`grade-${level}`}>{cap(level)} severity <small>{status === "open" && !category && !severity && g ? g.counts[level] : mine.length}</small></h3>
            <ul className={`${shared.plain} ${styles.cards}`}>{mine.map(f => <Card key={f.id} f={f} onOpen={onOpen} onDone={setDone} />)}</ul>
          </section>
        );
      })}
      {list.data && list.data.total > items.length && <p className={shared.hint}>Showing {items.length} of {list.data.total.toLocaleString()}. Filter to see the rest.</p>}
    </div>
  );
}
