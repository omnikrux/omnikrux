import { useEffect, useRef, useState, type FormEvent } from "react";
import { canDo, useCan } from "../../api/useCan";
import { useMe } from "../../api/session";
import { STATE_SERVICE, useCanChange } from "../roles";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { useNow } from "../../hooks/useNow";
import { ago, providerOf, type Account } from "../api";
import { Failed, plural, Skeleton } from "../discovery/parts";
import shared from "../Infra.module.css";
import { CATEGORIES, dismiss, GRADE_KEY, reopen, SEVERITIES, STATUSES, useFindings, useGrade, type Finding, type Skip, type Status, type Summary } from "./api";
import { money } from "../spend/api";
import { FixButton, Seal, SEVERITY_TONE } from "./parts";
import styles from "./Grade.module.css";

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** The one line under the account letter: the weakest category that has something to fix. */
export function pulledBy(g: Pick<Summary, "categories">): string | null {
  const worst = g.categories.filter(c => c.open > 0 && c.score !== null).sort((a, b) => a.score! - b.score!)[0];
  return worst ? `${cap(worst.category)} has the lowest score: ${plural(worst.open, "open finding")}.` : null;
}

const day = (ahead: number) => { const d = new Date(); d.setDate(d.getDate() + ahead); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
const FOR = [["", "Until I open it again"], ["30", "30 days"], ["90", "90 days"], ["date", "Until a date"]] as const;

/** Why a dismissal is fine, and for how long: asked the same way for one finding or many. */
function Reason({ submit, busy, label, onSubmit, onCancel }: { submit: string; busy: boolean; label: string; onSubmit(reason: string, until: string | null): void; onCancel(): void }) {
  const [reason, setReason] = useState("");
  const [span, setSpan] = useState("");
  const [date, setDate] = useState("");
  const until = span === "date" ? date : span ? day(Number(span)) : null;
  const send = (e: FormEvent) => { e.preventDefault(); if (reason.trim() && (span !== "date" || date)) onSubmit(reason.trim(), until); };
  return (
    <form className={styles.acts} onSubmit={send} onKeyDown={e => { if (e.key === "Escape") onCancel(); }}>
      <label className={styles.reason}><span>{label}</span>
        <input autoFocus className={shared.field} value={reason} maxLength={500} required onChange={e => setReason(e.target.value)} /></label>
      <label className={styles.reason}><span>How long</span>
        <select className={shared.field} value={span} onChange={e => setSpan(e.target.value)}>{FOR.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></label>
      {span === "date" && <label className={styles.reason}><span>Last day it stays aside</span>
        <input className={shared.field} type="date" value={date} min={day(1)} max={day(365)} required onChange={e => setDate(e.target.value)} /></label>}
      <button type="submit" className={`${shared.btn} ${shared.btnPrimary}`} disabled={busy || !reason.trim() || (span === "date" && !date)}>{submit}</button>
      <button type="button" className={`${shared.btn} ${shared.btnGhost}`} onClick={onCancel}>Cancel</button>
    </form>
  );
}

/** Several resources that broke one rule: said once, opened on demand, dismissed together. */
function Same({ list, cut, onOpen, onDone }: { list: Finding[]; cut: boolean; onOpen(id: string): void; onDone(text: string): void }) {
  const [shown, setShown] = useState(false);
  const [asking, setAsking] = useState<boolean | null>(null);
  const client = useQueryClient();
  const grants = useMe().data?.grants ?? [];
  const mine = list.filter(f => f.status === "open" && canDo(grants, "infra", f.environment_service === STATE_SERVICE ? "admin" : "operator", f.environment_id ? { environment: f.environment_id } : {}));
  const f = list[0];
  const count = list.length.toLocaleString();
  const act = useMutation({
    // One at a time: the database takes one writer, and a refusal stops the rest.
    mutationFn: async (v: { reason: string; until: string | null }) => { for (const x of mine) await dismiss(x.id, v.reason, v.until); },
    onSuccess: () => onDone(`Dismissed ${mine.length.toLocaleString()}: ${f.title}`),
    onSettled: () => client.invalidateQueries({ queryKey: GRADE_KEY }),
  });
  const title = `grade-rule-${f.rule}`;
  return (
    <li className={`${shared.island} ${styles.card}`} data-tone={SEVERITY_TONE[f.severity]} aria-labelledby={title}>
      <div className={styles.cardHead}>
        <h4 id={title}>{f.title} <small>on {count} resources{cut ? " shown" : ""}</small></h4>
        <span className={shared.badge}>{cap(f.category)}</span>
      </div>
      <p className={styles.why}>{f.why}</p>
      <div className={styles.acts}>
        <button type="button" className={`${shared.btn} ${shared.btnSm}`} aria-expanded={shown} onClick={() => setShown(!shown)}>{shown ? "Hide" : "Show"} all {count}</button>
        {mine.length > 1 && !asking && <button type="button" autoFocus={asking === false} className={`${shared.btn} ${shared.btnSm}`} onClick={() => setAsking(true)}>Dismiss all {mine.length.toLocaleString()}{cut ? " shown" : ""}</button>}
      </div>
      {asking && mine.length > 0 && <Reason label={`Why are these ${mine.length.toLocaleString()} fine?`} submit="Dismiss findings" busy={act.isPending} onSubmit={(reason, until) => act.mutate({ reason, until })} onCancel={() => setAsking(false)} />}
      {act.isError && <p className={`${shared.alert} ${styles.error}`} data-tone="bad" role="alert">{failure(act.error)}</p>}
      {shown && <ul className={`${shared.plain} ${styles.cards} ${styles.inner}`}>{list.map(x => <Card key={x.id} f={x} onOpen={onOpen} onDone={onDone} />)}</ul>}
    </li>
  );
}

function Card({ f, onOpen, onDone }: { f: Finding; onOpen(id: string): void; onDone(text: string): void }) {
  // null: never asked; false: cancelled, so the button that comes back takes the focus.
  const [asking, setAsking] = useState<boolean | null>(null);
  const client = useQueryClient();
  const operator = useCanChange(f.environment_id ? { id: f.environment_id, service: f.environment_service ?? "" } : undefined);
  const act = useMutation({
    mutationFn: (v: { reason: string; until: string | null }) => (f.status === "dismissed" ? reopen(f.id) : dismiss(f.id, v.reason, v.until)),
    onSuccess: () => onDone(`${f.status === "dismissed" ? "Reopened" : "Dismissed"}: ${f.title} on ${f.resource_name}`),
    // A refusal (already dismissed, already open) means the card is old.
    onSettled: () => client.invalidateQueries({ queryKey: GRADE_KEY }),
  });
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
      {f.category === "cost" && <p className={styles.note}>{f.saves_usd == null ? "Price not known" : `About ${money(f.saves_usd, "USD")} a month, public list price`}</p>}
      {f.expires && <p className={styles.note}>Expiry date: {new Date(f.expires).toLocaleDateString()}</p>}
      <p className={styles.fix}><b>Fix</b> {f.fix}</p>
      {f.status === "dismissed" && <p className={styles.note}>Dismissed{f.dismissed_by && ` by ${f.dismissed_by}`}{f.dismissed_at && ` on ${new Date(f.dismissed_at).toLocaleDateString()}`}: {f.reason}{f.dismissed_until && ` It opens again after ${new Date(`${f.dismissed_until}T00:00`).toLocaleDateString()}.`}</p>}
      {f.status === "resolved" && <p className={styles.note}>Resolved: a later scan no longer found this.</p>}
      {operator && f.status === "open" && !asking && <div className={styles.acts}>{f.fixable && <FixButton id={f.id} title={f.title} environment={f.environment_id} service={f.environment_service} />}<button type="button" autoFocus={asking === false} className={`${shared.btn} ${shared.btnSm}`} onClick={() => setAsking(true)}>Dismiss</button></div>}
      {f.status === "open" && asking && <Reason label="Why is this fine?" submit="Dismiss finding" busy={act.isPending} onSubmit={(reason, until) => act.mutate({ reason, until })} onCancel={() => setAsking(false)} />}
      {operator && f.status === "dismissed" && <div className={styles.acts}><button type="button" className={`${shared.btn} ${shared.btnSm}`} disabled={act.isPending} onClick={() => act.mutate({ reason: "", until: null })}>Reopen</button></div>}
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

/** Why there is no number: tag rules alone say nothing about health, and no rule at all says nothing either. */
export const unscored = (tagsOnly: boolean | undefined) => (tagsOnly ? "Only tag rules apply" : "Not graded");

/** The rules that did not run, each once with every reason. */
function Skips({ list }: { list: Skip[] }) {
  const rules = [...new Set(list.map(w => w.rule))];
  return (
    <ul className={shared.plain}>
      {rules.map(rule => {
        const why = list.filter(w => w.rule === rule);
        return <li key={rule}><b>{why[0].title}</b> {[...new Set(why.map(w => `${w.service}: ${w.reason}`))].join(" ")}</li>;
      })}
    </ul>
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
              <p className={styles.score}>{g.score === null ? (g.tags_only ? "Only tag rules apply, so there is no score" : "Not graded") : <><b>{g.score}</b> of 100{environment && ` in ${states.find(s => s.environment_id === environment)?.name ?? "this state"}`}</>}</p>
              <p>{pulledBy(g) ?? (g.checked > 0 ? "Nothing open pulls it down." : "No rule could run.")}</p>
              <p className={shared.hint}>
                {SEVERITIES.map(s => `${g.counts[s].toLocaleString()} ${s}`).join(", ")} open. {plural(g.checked, "rule")} ran{g.graded_at && <>, graded <time dateTime={g.graded_at} title={new Date(g.graded_at).toLocaleString()}>{ago(g.graded_at, now)}</time></>}.
              </p>
            </div>
          </div>
          {(g.not_checked > 0 || !!g.partly_why?.length) && (
            <details className={styles.unchecked}>
              <summary>{g.not_checked === 0 ? "Some resources could not be fully checked" : g.not_checked === 1 ? "1 rule could not run, so it is not counted" : `${g.not_checked.toLocaleString()} rules could not run, so they are not counted`}</summary>
              <Skips list={g.not_checked_why} />
              {!!g.partly_why?.length && <>{g.not_checked > 0 && <p>Ran, but could not read everything:</p>}<Skips list={g.partly_why} /></>}
            </details>
          )}
          <ul className={`${shared.plain} ${styles.cats}`} aria-label="Categories">
            {g.categories.map(c => (
              <li key={c.category}>
                <button type="button" className={`${shared.island} ${styles.tile}`} aria-pressed={category === c.category} onClick={() => setCategory(category === c.category ? "" : c.category)}>
                  <Seal score={c.score} letter={c.letter} />
                  <span><b>{cap(c.category)}</b><small>{c.score === null ? "Not graded" : `${c.score} of 100, ${c.open.toLocaleString()} open`}</small></span>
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
                  <small>{s.score === null ? unscored(s.tags_only) : `${s.score} of 100`}</small>
                  <small>{s.open.toLocaleString()} open</small>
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
      {status === "open" && list.data?.saving && (list.data.saving.usd > 0 || list.data.saving.unknown > 0) && <p className={shared.hint}>{list.data.saving.usd > 0 && `Cleaning these up saves about ${money(list.data.saving.usd, "USD")} a month. `}{list.data.saving.unknown > 0 && `${list.data.saving.unknown} ${list.data.saving.unknown === 1 ? "has" : "have"} no known price.`}</p>}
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
            <h3 id={`grade-${level}`}>{cap(level)} severity <small>{(status === "open" && !category && !severity && g ? g.counts[level] : mine.length).toLocaleString()}</small></h3>
            <ul className={`${shared.plain} ${styles.cards}`}>{[...new Set(mine.map(f => f.rule))].map(rule => {
              const same = mine.filter(f => f.rule === rule);
              return same.length === 1
                ? <Card key={same[0].id} f={same[0]} onOpen={onOpen} onDone={setDone} />
                : <Same cut={!!list.data && list.data.total > items.length} key={`${status}-${rule}`} list={same} onOpen={onOpen} onDone={setDone} />;
            })}</ul>
          </section>
        );
      })}
      {list.data && list.data.total > items.length && <p className={shared.hint}>Showing {items.length.toLocaleString()} of {list.data.total.toLocaleString()}. Filter to see the rest.</p>}
    </div>
  );
}
