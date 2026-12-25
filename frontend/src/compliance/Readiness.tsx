import { usePolicies, useLibrary, useProcess, useRecords, type Library, type Process } from "./api";
import { day, GiveForm, inDays, ownerDue, when } from "./Process";
import { useState } from "react";
import { useCan } from "../api/useCan";
import s from "./Compliance.module.css";

/** Met: a scan check covers the control and every check that covers it passed (an accepted risk is still a failed check). */
export function readiness(view: Process, lib: Library) {
  const bad = new Set(view.issues.flatMap(i => i.controls));
  const seen = new Set([...bad, ...view.passed.flatMap(p => p.controls)]);
  const score = (ids: string[], by: (c: Library["controls"][number]) => string[]) => {
    let met = 0, unchecked = 0;
    for (const id of ids) {
      const cover = lib.controls.filter(c => by(c).includes(id) && seen.has(c.id));
      if (cover.length === 0) unchecked++;
      else if (cover.every(c => !bad.has(c.id))) met++;
    }
    return { met, total: ids.length, unchecked, pct: ids.length ? Math.floor((met * 100) / ids.length) : 0 };
  };
  return {
    iso: score(Object.keys(lib.frameworks.iso27001.items), c => c.iso),
    soc2: score(Object.keys(lib.frameworks.soc2.items), c => c.soc2),
  };
}

/** One control's state, by the rule readiness() uses: Met needs a scan check that covers it and none open (an accepted risk is still open). */
export function controlState(view: Process, id: string): { kind: "met" | "open" | "unchecked"; open: number } {
  const open = view.issues.filter(i => i.controls.includes(id)).length;
  if (open > 0) return { kind: "open", open };
  return { kind: view.passed.some(p => p.controls.includes(id)) ? "met" : "unchecked", open: 0 };
}
/** Open one issue row of the Overview, put it in the middle and focus it. */
export function openIssue(id: string) {
  const el = document.getElementById(id) as HTMLDetailsElement | null;
  if (!el) return;
  el.open = true;
  el.scrollIntoView({ block: "center" });
  el.querySelector("summary")?.focus({ preventScroll: true });
}
export const issueLink = (check: string, target: string | null) => `#/compliance?issue=${encodeURIComponent(issueId(check, target))}`;
export const stateWord = (st: ReturnType<typeof controlState>) => st.kind === "met" ? "Met" : st.kind === "open" ? `Open ${st.open}` : "Not covered by a check";

/** The first three blockers are the ones "Do next" shows. */
export const nextBlockers = (view?: Process) => (view?.issues ?? []).filter(i => !i.risk && i.severity === "blocker" && i.fix.kind !== "switch");

function Card({ fw, name, noun, r, why }: { fw: "iso" | "soc2"; name: string; noun: string; r?: ReturnType<typeof readiness>["iso"]; why?: string }) {
  return (
    <div className={s.fwcard} data-fw={fw} role="group" aria-label={name}>
      {r && !why && <div className={s.ring} style={{ "--p": r.pct } as React.CSSProperties}><span>{r.pct}%</span></div>}
      <div>
        <div className={s.fwname}>{name}</div>
        {r && !why ? <>
          <div>{r.met} of {r.total} {noun} met</div>
          {r.unchecked > 0 && <div className={s.hint}>{r.unchecked} not covered by a scan check yet</div>}
        </> : <div className={s.hint}>{why ?? "Not scanned yet"}</div>}
      </div>
    </div>
  );
}

export function Cards({ view, error }: { view?: Process; error: boolean }) {
  const lib = useLibrary();
  const names = [lib.data?.frameworks.iso27001.title ?? "ISO 27001", lib.data?.frameworks.soc2.title ?? "SOC 2"];
  const why = error || lib.isError ? "Could not be read" : !view || !lib.data ? "Reading…" : view.scan?.unread ? "The scan could not read the facts" : undefined;
  const r = view?.scan && lib.data && !why ? readiness(view, lib.data) : undefined;
  return (
    <section aria-label="Readiness" aria-busy={!why && !view ? true : undefined}>
      <div className={s.cards}>
        <Card fw="iso" name={names[0]} noun="Annex A controls" r={r?.iso} why={r ? undefined : why ?? (view?.scan ? undefined : "Not scanned yet")} />
        <Card fw="soc2" name={names[1]} noun="criteria" r={r?.soc2} why={r ? undefined : why ?? (view?.scan ? undefined : "Not scanned yet")} />
      </div>
      <p className={s.hint}>Met means a scan check covers the control and every check that covers it passed. {r ? `Something nobody checked is not counted as met. Based on the scan of ${when(view!.scan!.finished_at)}.` : ""} OmniKrux helps you meet the controls. Only an accredited auditor certifies a company.</p>
    </section>
  );
}

type Next = { key: string; chip: string; tone: "blocks" | "warn" | undefined; text: string; label: string; href?: string; issue?: string };
export const issueId = (check: string, target: string | null) => `cmp-issue-${check}:${target ?? ""}`;
const soon = (due: string) => {
  const d = new Date(`${due}T00:00:00`), n = Math.round((d.getTime() - new Date().setHours(0, 0, 0, 0)) / 864e5);
  return n < 0 ? { chip: "Overdue", tone: "blocks" as const } : { chip: `Due ${d.toLocaleDateString(undefined, n < 7 ? { weekday: "short" } : { day: "numeric", month: "short" })}`, tone: "warn" as const };
};
const goTo = (id: string) => {
  const el = document.getElementById(id);
  el?.scrollIntoView({ block: "start" });
  el?.focus({ preventScroll: true });
};

export function DoNext({ view }: { view?: Process }) {
  const policies = usePolicies();
  const today = inDays(0);
  const blockers = nextBlockers(view);
  const list: Next[] = [
    ...blockers.map(i => ({ key: `f:${i.check}:${i.target}`, chip: i.status === "unread" ? "Check" : "Fix", tone: "blocks" as const, text: i.title, label: "Steps", issue: issueId(i.check, i.target) })),
    ...(view?.tasks ?? []).filter(t => !t.done_at && t.due && t.due <= inDays(7) && !blockers.some(i => i.check === t.check && i.target === t.target)).sort((a, b) => a.due!.localeCompare(b.due!)).map(t => ({ key: `t:${t.id}`, ...soon(t.due!), text: `${t.title}${t.owner ? ` (${t.owner})` : ""}`, label: "Open", ...(view?.issues.some(i => i.check === t.check && i.target === t.target) ? { issue: issueId(t.check, t.target) } : { href: `#/compliance/task/${encodeURIComponent(t.id)}` }) })),
    ...(policies.data?.policies ?? []).filter(p => p.review_due && p.review_due < today).sort((a, b) => a.review_due!.localeCompare(b.review_due!)).map(p => ({ key: `p:${p.id}`, chip: "Policy", tone: undefined, text: `${p.title}: review was due ${day(p.review_due!)}`, label: "Review", href: `#/compliance/policies/${encodeURIComponent(p.id)}` })),
  ];
  const shown = list.slice(0, 3);
  const loading = !view || policies.isPending;
  return (
    <section className={s.next} aria-labelledby="cmp-next">
      <div className={s.nexthead}><h2 id="cmp-next" className={s.h3}>Do next</h2>{view?.scan && <button type="button" className={s.linkbtn} onClick={() => goTo("cmp-state")}>Show all {view.issues.length} below</button>}</div>
      {shown.map(n => (
        <div key={n.key} className={s.nextrow}>
          <span className={s.badge} data-g={n.tone}>{n.chip}</span>
          <span>{n.text}</span>
          {n.issue ? <button type="button" className={s.btn} aria-label={`${n.label}: ${n.text}`} onClick={() => openIssue(n.issue!)}>{n.label}</button>
            : <a className={s.btn} aria-label={`${n.label}: ${n.text}`} href={n.href}>{n.label}</a>}
        </div>
      ))}
      {shown.length === 0 && <p className={s.hint} role="status">{loading ? "Reading what is due…" : view?.scan ? "Nothing to do next. No issue blocks compliance mode and no task or review is due." : "Nothing is due. Run the scan to find what needs fixing."}</p>}
      {policies.isError && <p className={s.hint}>Policy reviews could not be read just now.</p>}
    </section>
  );
}

/** What one control stands at: its checks, the company's answer for it, and the tasks on it. */
export function ControlStatus({ id, iso }: { id: string; iso: string[] }) {
  const q = useProcess();
  const soa = useRecords("soa");
  const view = q.data;
  const st = view?.scan ? controlState(view, id) : undefined;
  const mine = view ? new Set([...view.issues, ...view.passed].filter(r => r.controls.includes(id)).map(r => r.check)) : new Set<string>();
  const tasks = (view?.tasks ?? []).filter(t => !t.done_at && mine.has(t.check));
  const own = view?.control_tasks?.find(t => t.check === id); // the control itself, given to someone
  const operator = useCan("compliance", "operator");
  const [giving, setGiving] = useState(false);
  const answers = (soa.data ?? []).filter(a => iso.includes(a.fields.title));
  return (
    <section className={`${s.island} ${s.card}`} aria-labelledby="cmp-status">
      <h3 id="cmp-status">Status</h3>
      <ul className={`${s.plain} ${s.chipcol}`}>
        <li className={s.li}>
          <span className={s.badge} data-g={st?.kind === "met" ? "done" : st?.kind === "open" ? "warn" : undefined}>{st ? (st.kind === "met" ? "Met" : st.kind === "open" ? "Open" : "Not covered") : "Checks"}</span>
          <span>{!view ? "Reading the last scan…" : !st ? "No scan has run yet." : st.kind === "met" ? "Every check that covers it passed." : st.kind === "open" ? `${st.open} ${st.open === 1 ? "check needs" : "checks need"} something.` : "No scan check covers it. Its evidence is the company’s own work."}</span>
          {st?.kind === "open" && <button type="button" className={`${s.linkbtn} ${s.r}`} onClick={() => goTo("cmp-control-evidence")}>See the issues</button>}
        </li>
        <li className={s.li}>
          <span className={s.badge}>Applicability</span>
          <span>{iso.length === 0 ? "ISO 27001 does not list it, so there is no answer to give." : soa.isError ? "The answers could not be read." : !soa.data ? "Reading the answers…"
            : answers.length === 0 ? "Not answered yet." : answers.map(a => <span key={a.id} className={s.answer}><b>A.{a.fields.title} {a.fields.applicable === "yes" ? "applies" : "is excluded"}</b>: {a.fields.reason}</span>)}</span>
          <a className={s.r} href="#/compliance/soa">Change</a>
        </li>
        <li className={s.li}>
          <span className={s.badge}>Tasks</span>
          <span>
            {own && <span className={s.answer}><a href={`#/compliance/task/${encodeURIComponent(own.id)}`}>This control</a>: {ownerDue(own)}</span>}
            {tasks.map(t => <span key={t.id} className={s.answer}>{t.title}{t.owner ? `, owner ${t.owner}` : ", no owner"}{t.due ? `, due ${day(t.due)}` : ", no date"}</span>)}
            {!own && tasks.length === 0 && "No task yet."}
          </span>
          {operator && view && <button type="button" className={`${s.btn} ${s.r}`} aria-expanded={giving} onClick={() => setGiving(!giving)}>Give to…</button>}
        </li>
      </ul>
      {giving && operator && <GiveForm check={id} target={null} task={own} onDone={() => setGiving(false)} />}
    </section>
  );
}
