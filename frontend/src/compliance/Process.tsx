import { type FormEvent, type ReactNode, useEffect, useId, useRef, useState } from "react";
import { failure } from "../api/http";
import { useCan } from "../api/useCan";
import { ReviewSheet } from "../features/shell/ReviewSheet";
import { useInstalled } from "../features/shell/installedApps";
import { acceptRisk, addTask, applyFix, attest, editTask, endRisk, runScan, turnOn, remindOwner, useChange, useEvidence, useProcess, useScanRunning, type Issue, type Process as ProcessView, type Result, type Task } from "./api";
import { Across } from "../design/Across";
import { Cards, DoNext, issueId, issueLink, nextBlockers, openIssue } from "./Readiness";
import s from "./Compliance.module.css";
import { madeBy, OwnerPicker, ownerChange } from "../features/people/OwnerPicker";

export const controlHash = (id: string) => `#/compliance/controls/${encodeURIComponent(id)}`;
const scanHash = (id: string) => `#/compliance/scans/${encodeURIComponent(id)}`;
export const when = (iso: string) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
export const day = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { dateStyle: "medium" });
// Local calendar dates for date inputs (toISOString would shift them); the server checks the limits.
export const inDays = (n: number) => { const d = new Date(); d.setDate(d.getDate() + n); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
/** Where a task stands against its due date: overdue, due within a week, later, or without a date. */
export const dueGroup = (due: string | null, today = inDays(0)): "overdue" | "soon" | "later" | "none" => !due ? "none" : due < today ? "overdue" : due <= inDays(7) ? "soon" : "later";
export const since = (due: string) => `Overdue since ${new Date(`${due}T00:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric", ...(due.slice(0, 4) !== String(new Date().getFullYear()) && { year: "numeric" }) })}`;
export const NEEDS: Record<"operator" | "admin", string> = { operator: "Needs Operator on Compliance.", admin: "Needs Admin on Compliance." };
/** A button the role may not press: it stays, says why in text, and can be reached with the keyboard. */
export function Denied({ label, need, primary }: { label: string; need: keyof typeof NEEDS; primary?: boolean }) {
  const id = useId();
  return <><button type="button" className={`${s.btn}${primary ? ` ${s.primary}` : ""}`} aria-disabled="true" aria-describedby={id} data-denied="">{label}</button><span id={id} className={s.hint}>{NEEDS[need]}</span></>;
}
export const field = (e: FormEvent<HTMLFormElement>, name: string) => String(new FormData(e.currentTarget).get(name) ?? "").trim();

type Group = "blocks" | "switch" | "warn" | "risk";
const GROUPS: { id: Group; title: string; lede: string }[] = [
  { id: "blocks", title: "Blocks compliance mode", lede: "Fix each one, or accept it as a risk with a reason, an owner and an end date." },
  { id: "switch", title: "Set when compliance mode is turned on", lede: "Turning compliance mode on changes these settings for every person." },
  { id: "warn", title: "Worth fixing", lede: "These do not block compliance mode, but an auditor may ask about them." },
  { id: "risk", title: "Accepted as risks", lede: "Kept in the risk register until they end or expire." },
];
const groupOf = (i: Issue): Group => i.risk ? "risk" : i.fix.kind === "switch" ? "switch" : i.severity === "blocker" ? "blocks" : "warn";
const BADGE: Record<Group, string> = { blocks: "Blocker", switch: "Turn on", warn: "Warning", risk: "Accepted" };

export function Failed({ error }: { error: unknown }) {
  return error ? <p className={s.err} role="alert">{failure(error)}</p> : null;
}
export function ControlLinks({ ids }: { ids: string[] }) {
  return <span className={s.maps}>{ids.map(id => <a key={id} href={controlHash(id)}>{id}</a>)}</span>;
}
const FOLD = 5; // a long run of green stays one calm group
/** The checks that pass: one row each in the same card row as the other states, folded after a few. */
export function PassedList({ rows }: { rows: { key: string; title: string; found: string; controls: string[] }[] }) {
  const [all, setAll] = useState(false);
  const shown = all ? rows : rows.slice(0, FOLD);
  return <>
    <ul className={s.list}>{shown.map(p => <li key={p.key} className={s.pass}><span className={s.badge} data-g="done">Passed</span><span className={s.stack}><b>{p.title}</b><span className={s.hint}>{p.found}</span></span><ControlLinks ids={p.controls} /></li>)}</ul>
    {rows.length > FOLD && <button type="button" className={s.btn} aria-expanded={all} onClick={() => setAll(a => !a)}>{all ? "Show fewer" : `Show all ${rows.length}`}</button>}
  </>;
}
export function Load({ q, what, children }: { q: { isError: boolean; error: unknown; data?: unknown; refetch: () => unknown }; what: string; children: () => ReactNode }) {
  if (q.isError) return <div className={s.alert} role="alert"><div><b>{what} could not be loaded</b>{failure(q.error)}</div><button type="button" className={s.btn} onClick={() => void q.refetch()}>Try again</button></div>;
  if (!q.data) return <p className={s.hint} role="status">Loading…</p>;
  return <>{children()}</>;
}

export function Overview() {
  const kube = useInstalled().has("kubernetes");
  const q = useProcess();
  const admin = useCan("compliance", "admin");
  const scan = useChange(runScan);
  const [asking, setAsking] = useState(false);
  const running = useScanRunning(scan.isPending).data;
  // A link such as the one from a control page asks for one issue to be opened.
  const want = new URLSearchParams(location.hash.split("?")[1] ?? "").get("issue");
  const opened = useRef<string | null>(null); // once per link, so a later refresh does not reopen a row the person closed
  useEffect(() => { if (want && q.data && opened.current !== want) { opened.current = want; openIssue(want); } }, [want, q.data]);
  const secs = running ? Math.max(0, Math.round((Date.now() - Date.parse(running.started_at)) / 1000)) : 0;
  return (
    <>
      <div className={s.top}>
        <p className={s.hint} role={scan.isPending ? "status" : undefined}>
          {scan.isPending ? (running ? `${running.done} of ${running.total} steps done. Now reading: ${running.reading.join(", ") || "starting"}. ${secs} ${secs === 1 ? "second" : "seconds"} so far.` : "Starting the scan.")
            : q.data?.scan ? `Last scan ${when(q.data.scan.finished_at)} by ${q.data.scan.started_by}. OmniKrux scans again every day and keeps each scan as evidence.`
            : q.data ? "Nothing has been checked yet." : ""}
        </p>
        {admin ? <button type="button" className={`${s.btn} ${s.primary}`} disabled={scan.isPending} onClick={() => setAsking(true)}>{scan.isPending ? "Scanning…" : q.data?.scan ? "Scan again" : "Run the scan"}</button>
          : q.data && <Denied label={q.data.scan ? "Scan again" : "Run the scan"} need="admin" primary />}
      </div>
      <Failed error={scan.error} />
      <Cards view={q.data} error={q.isError} />
      <DoNext view={q.data} />
      {asking && <ReviewSheet title="Run the scan" confirmLabel="Start the scan" onConfirm={() => { setAsking(false); scan.mutate(); }} onCancel={() => setAsking(false)}
        facts={[
          ["What it checks", `How OmniKrux itself is set up: sign-in, sessions and tokens, the audit trail, the address and its certificate, the secret key, backups, the container and plain connections.${kube ? " In each cluster, read through the Kubernetes app: vulnerabilities, configuration checks, certificates and how old its credentials are." : ""}`],
          ["What it changes", "No setting on its own. You apply each fix, and turning compliance mode on sets the strict sign-in and session rules. Every change is written to the audit trail."],
          ["What stays your company’s work", "Policies, people, suppliers, the identity provider’s own MFA and the audit itself. These become tasks with an owner, and attestations you sign."],
        ]}>
        <p className={s.note}>OmniKrux helps you meet ISO 27001 and SOC 2 controls and keeps each scan as dated evidence. Only an accredited auditor certifies a company.</p>
      </ReviewSheet>}
      <Load q={q} what="The process">{() => <Results view={q.data as ProcessView} />}</Load>
    </>
  );
}

const nextShown = (view: ProcessView) => Math.min(3, nextBlockers(view).length);

function Results({ view }: { view: ProcessView }) {
  if (!view.scan) return null;
  const by = (g: Group) => view.issues.filter(i => groupOf(i) === g);
  return (
    <>
      {view.scan.unread && <div className={s.alert} role="alert"><div><b>Most checks could not run</b>{view.scan.unread} The results below say what could not be read.</div></div>}
      <section className={s.island} aria-labelledby="cmp-state">
        <h2 id="cmp-state" tabIndex={-1} className={s.state} data-open={view.open_blockers > 0}>
          {view.open_blockers === 0 ? "Nothing blocks compliance mode." : `${view.open_blockers} ${view.open_blockers === 1 ? "issue blocks" : "issues block"} compliance mode.`}
        </h2>
        <p className={s.lede}>Compliance mode is {view.on ? "on" : view.on === false ? "off" : "in an unknown state"}. {view.issues.length} of {view.issues.length + view.passed.length} checks need something. {nextShown(view) > 0 && `${nextShown(view)} of them ${nextShown(view) === 1 ? "is" : "are"} already in Do next above.`}</p>
        {view.on === false && view.open_blockers === 0 && <TurnOn />}
        {GROUPS.map(g => { const list = by(g.id); return list.length > 0 && (
          <div key={g.id} className={s.group}>
            <h3>{g.title}<span>{list.length}</span></h3>
            <p className={s.hint}>{g.lede}</p>
            <ul className={s.list}>{list.map(i => <IssueRow key={`${i.check}:${i.target ?? ""}`} issue={i} group={g.id} />)}</ul>
          </div>
        ); })}
        {view.passed.length > 0 && (
          <div className={s.group}>
            <h3>Passed<span>{view.passed.length}</span></h3>
            <PassedList rows={view.passed.map(p => ({ key: p.check, ...p }))} />
          </div>
        )}
      </section>
      <section className={s.island} aria-labelledby="cmp-evidence">
        <h2 id="cmp-evidence" className={s.h2}>Evidence</h2>
        <p className={s.lede}>Each scan is kept as it ran: what OmniKrux said about itself and every result.</p>
        <ul className={s.list}>{view.scans.map(x => <li key={x.id}><a className={s.scan} href={scanHash(x.id)}><b>{when(x.finished_at)}</b><span>{x.started_by}</span><span className={s.r}>{x.unread ? "Could not read the facts" : x.issues === 0 ? "No issues" : `${x.issues} ${x.issues === 1 ? "issue" : "issues"}`}</span></a></li>)}</ul>
      </section>
    </>
  );
}

function TurnOn() {
  const admin = useCan("compliance", "admin");
  const on = useChange(turnOn);
  const [asked, setAsked] = useState(false);
  if (!admin) return <p className={s.hint}>An admin of Compliance can now turn compliance mode on.</p>;
  return (
    <div className={s.act}>
      <button type="button" className={`${s.btn} ${s.primary}`} onClick={() => { on.reset(); setAsked(true); }}>Turn compliance mode on</button>
      {asked && <ReviewSheet title="Turn compliance mode on" busy={on.isPending} confirmLabel={on.isPending ? "Turning on…" : "Turn it on"}
        onConfirm={() => on.mutate(undefined, { onSuccess: () => setAsked(false) })} onCancel={() => setAsked(false)} error={on.error && failure(on.error)}
        facts={[
          ["What changes", "OmniKrux scans once more, then the hub turns it on. From then on the local administrator account needs an authenticator, idle sessions end after 30 minutes and every session after 12 hours, service tokens last 90 days at most, sign-in needs HTTPS, plain connections are refused, and audit events are streamed and watched."],
          ["Who it reaches", "Every person and service token that signs in to OmniKrux."],
          ["Can it be undone", "Yes. Turning it off again takes an Admin of OmniKrux and a reason."],
        ]} />}
    </div>
  );
}

function IssueRow({ issue: i, group }: { issue: Issue; group: Group }) {
  const operator = useCan("compliance", "operator");
  const admin = useCan("compliance", "admin");
  const fix = i.fix;
  const [asked, setAsked] = useState<"task" | "risk">();
  const [shown, setShown] = useState(false); // ask the other apps only for a check someone opened
  const taskable = fix.kind !== "switch" && i.check !== "HUB" && !i.risk;
  const canGive = operator && taskable;
  const canRisk = admin && taskable;
  const deniedGive = !operator && taskable;
  const deniedRisk = !admin && taskable;
  return (
    <li>
      <details id={issueId(i.check, i.target)} className={s.issue} onToggle={e => setShown(e.currentTarget.open)}>
        <summary>
          <span className={s.badge} data-g={group}>{i.status === "unread" && !i.risk ? "Not checked" : BADGE[group]}</span>
          <b>{i.title}</b>
          <span className={s.r}>{i.risk ? `Until ${day(i.risk.expires)}` : i.task ? ownerDue(i.task) : ""}</span>
        </summary>
        <div className={s.fix}>
          <p>{i.found}</p>
          <ControlLinks ids={i.controls} />
          <Across from="compliance" object={shown && i.target ? { kind: "cluster", cluster: i.target } : null} />
          {fix.steps.length > 0 && <ol>{fix.steps.map(step => <li key={step}>{step}</li>)}</ol>}
          {fix.kind !== "apply" && fix.link && <p><a href={fix.link.href}>{fix.link.label}</a></p>}
          {i.risk && <p className={s.hint}>Accepted by {madeBy(i.risk.created_by)} until {day(i.risk.expires)}, owner {i.risk.owner}: {i.risk.reason}</p>}
          {i.task && <p className={s.hint}>Task made by {madeBy(i.task.created_by)}{i.task.owner ? `, owner ${i.task.owner}` : ""}.</p>}
          {fix.kind === "apply" && admin && !i.risk && <Apply fix={fix} found={i.found} />}
          {fix.kind === "apply" && !admin && !i.risk && <div className={s.act}><Denied label={`${fix.label}…`} need="admin" primary /></div>}
          {operator && i.task?.owner && <AskOwner task={i.task} />}
          {!operator && i.task?.owner && <div className={s.act}><Denied label="Request from owner" need="operator" /></div>}
          {admin && i.attest && i.task && <AttestForm id={i.task.id} />}
          {(canGive || canRisk || deniedGive || deniedRisk) && <div className={s.act}>
            {canGive && <button type="button" className={s.btn} aria-expanded={asked === "task"} onClick={() => setAsked(asked === "task" ? undefined : "task")}>Give to…</button>}
            {canRisk && <button type="button" className={s.btn} aria-expanded={asked === "risk"} aria-label={`Accept as a risk: ${i.title}`} onClick={() => setAsked(asked === "risk" ? undefined : "risk")}>Accept as a risk</button>}
            {deniedGive && <Denied label="Give to…" need="operator" />}
            {deniedRisk && <Denied label="Accept as a risk" need="admin" />}
          </div>}
          {canGive && asked === "task" && <GiveForm check={i.check} target={i.target} task={i.task} onDone={() => setAsked(undefined)} />}
          {canRisk && asked === "risk" && <RiskForm issue={i} />}
        </div>
      </details>
    </li>
  );
}

function Apply({ fix, found }: { fix: Extract<Result["fix"], { kind: "apply" }>; found: string }) {
  const m = useChange(applyFix);
  const [asked, setAsked] = useState(false);
  return (
    <div className={s.act}>
      <button type="button" className={`${s.btn} ${s.primary}`} onClick={() => { m.reset(); setAsked(true); }}>{fix.label}…</button><span className={s.hint}>Shows the change first.</span>
      {asked && <ReviewSheet title={fix.label} busy={m.isPending} confirmLabel={m.isPending ? "Applying…" : "Apply"}
        onConfirm={() => m.mutate(fix, { onSuccess: () => setAsked(false) })} onCancel={() => setAsked(false)} error={m.error && failure(m.error)}
        facts={[["Now", found], ["What changes", `${fix.label}. Changes the setting as you, audited, then scans again.`]]} />}
    </div>
  );
}

export function AskOwner({ task }: { task: Task }) {
  const m = useChange(remindOwner);
  const today = !!task.reminded_at && Date.now() - Date.parse(task.reminded_at) < 24 * 60 * 60 * 1000;
  return <div className={s.act}><button type="button" className={s.btn} disabled={today || m.isPending} onClick={() => m.mutate(task.id)}>Request from owner</button>
    {today && <span className={s.hint}>Asked {when(task.reminded_at!)}. Once a day at most.</span>}<Failed error={m.error} /></div>;
}

/** Who has a task and when it is due, in a few words. */
export const ownerDue = (t: Task) => `${t.owner ? `Owner ${t.owner}` : "Nobody yet"}${t.due ? `, due ${day(t.due)}` : ""}`;

/** "Give to…": an issue or a control goes to a person with a due date. That is its task: made if there is none, else changed. */
export function GiveForm({ check, target, task, onDone }: { check: string; target: string | null; task?: Task | null; onDone: () => void }) {
  const add = useChange(addTask), edit = useChange(editTask);
  const [opened] = useState(task); // what the form was opened from: a later save is refused, not overwritten
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const due = field(e, "due") || null;
    if (opened) edit.mutate({ id: opened.id, ...ownerChange(e.currentTarget, "owner", opened.owner_id), due, version: opened.version }, { onSuccess: onDone });
    else add.mutate({ check, target, owner_id: field(e, "owner"), due }, { onSuccess: onDone });
  };
  return (
    <form className={s.form} aria-label="Give to" onSubmit={submit}>
      <OwnerPicker name="owner" optional={!!opened} id={opened?.owner_id} current={opened?.owner} />
      <label>Due<input name="due" type="date" defaultValue={opened ? opened.due ?? "" : inDays(14)} /></label>
      <button className={s.btn} disabled={add.isPending || edit.isPending}>Give</button>
      <Failed error={add.error ?? edit.error} />
    </form>
  );
}

export function AttestForm({ id, once }: { id: string; once?: boolean }) {
  const m = useChange(attest);
  return (
    <form className={s.form} aria-label="Attest" onSubmit={e => { e.preventDefault(); m.mutate({ id, note: field(e, "note") }); }}>
      <label className={s.wide}>What you checked, and where the proof is<textarea name="note" required maxLength={2000} rows={2} /></label>
      <button className={s.btn} disabled={m.isPending}>Attest</button>
      <span className={s.hint}>{once ? "Closes the task." : "Counts for a year, then the check asks again."}</span>
      <Failed error={m.error} />
    </form>
  );
}

function RiskForm({ issue }: { issue: Issue }) {
  const m = useChange(acceptRisk);
  return (
    <form className={s.form} aria-label="Accept as a risk" onSubmit={e => { e.preventDefault(); m.mutate({ check: issue.check, target: issue.target, reason: field(e, "reason"), owner_id: field(e, "risk-owner"), expires: field(e, "expires") }); }}>
      <label className={s.wide}>Why the company accepts it<textarea name="reason" required maxLength={2000} rows={2} /></label>
      <OwnerPicker name="risk-owner" />
      <label>Ends<input name="expires" type="date" required defaultValue={inDays(90)} /></label>
      <button className={s.btn} disabled={m.isPending}>Save accepted risk</button>
      <Failed error={m.error} />
    </form>
  );
}

function RiskRow({ risk: r }: { risk: ProcessView["risks"][number] }) {
  const admin = useCan("compliance", "admin");
  const end = useChange(endRisk);
  const [asked, setAsked] = useState(false);
  return (
    <li className={s.risk}>
      <div><b>{r.title}</b><p>{r.reason}</p><span className={s.hint}>Owner {r.owner}. Accepted by {madeBy(r.created_by)} on {when(r.created_at)}.{r.ended_at && ` Ended by ${madeBy(r.ended_by)} on ${when(r.ended_at)}.`}</span></div>
      <span className={s.badge} data-g={r.active ? "risk" : undefined}>{r.active ? `Until ${day(r.expires)}` : r.ended_at ? "Ended" : "Expired"}</span>
      {admin && r.active && <button type="button" className={s.btn} onClick={() => { end.reset(); setAsked(true); }}>End</button>}
      {asked && r.active && <ReviewSheet title={`End the accepted risk "${r.title}"?`} busy={end.isPending} confirmLabel="End it" cancelLabel="Keep it" danger
        onConfirm={() => end.mutate(r.id, { onSuccess: () => setAsked(false) })} onCancel={() => setAsked(false)} error={end.error && failure(end.error)}
        facts={[["What changes", "The check counts as an issue again."], ["Who it reaches", `Owner ${r.owner}.`], ["Can it be undone", "The record of this risk stays. To accept the issue again, accept it as a new risk."]]} />}
    </li>
  );
}

export function Risks() {
  const q = useProcess();
  return (
    <section className={s.island} aria-labelledby="cmp-risks">
      <h2 id="cmp-risks" className={s.h2}>Accepted check issues</h2>
      <p className={s.lede}>Issues the company chose to accept, each with a reason, an owner and an end date. An ended or expired risk stays here as a record.</p>
      <Load q={q} what="The risk register">{() => { const risks = (q.data as ProcessView).risks; return risks.length === 0
        ? <p className={s.empty}>No risk has been accepted. Accept one from an issue on the <a href="#/compliance">Overview</a>.</p>
        : <ul className={s.list}>{risks.map(r => <RiskRow key={r.id} risk={r} />)}</ul>; }}</Load>
    </section>
  );
}

export function ScanPage({ id }: { id: string }) {
  const q = useEvidence(id);
  return <Load q={q} what="This scan">{() => { const x = q.data!; const facts = [...x.facts.settings ?? [], ...x.facts.checks ?? []]; return (
    <>
      <section className={`${s.island} ${s.hero}`}>
        <div className={s.crumb}><a href="#/compliance">Overview</a> / Evidence</div>
        <h2>Scan of {when(x.finished_at)}</h2>
        <span className={s.hint}>Started by {x.started_by}. Id {x.id}.</span>
      </section>
      {x.facts.unread && <div className={s.alert}><div><b>The facts could not be read</b>{x.facts.unread}</div></div>}
      <section className={`${s.island} ${s.card}`}><h3>Results</h3>
        <ul className={s.plain}>{x.results.filter(r => r.status !== "pass").map(r => <li key={`${r.check}:${r.target ?? ""}`} className={s.li}><span className={s.badge} data-g={r.status === "pass" ? "done" : r.status === "unread" ? "warn" : r.severity === "blocker" ? "blocks" : "warn"}>{r.status === "pass" ? "Passed" : r.status === "unread" ? "Not checked" : "Failed"}</span><span><b>{r.title}</b><br /><span className={s.hint}>{r.found}</span></span><ControlLinks ids={r.controls} /></li>)}</ul>
        <PassedList rows={x.results.filter(r => r.status === "pass").map(r => ({ key: `${r.check}:${r.target ?? ""}`, title: r.title, found: r.found, controls: r.controls }))} />
      </section>
      {facts.length > 0 && <section className={`${s.island} ${s.card}`}><h3>What OmniKrux said about itself</h3>
        <ul className={s.plain}>{facts.map(f => <li key={f.id} className={s.li}><span className={s.id}>{f.id}</span><span>{f.title}</span><span className={s.r}>{typeof f.value === "string" ? f.value : JSON.stringify(f.value)}</span></li>)}</ul>
      </section>}
    </>
  ); }}</Load>;
}

/** The latest scan's results for one control, for its Evidence card. */
export function ControlEvidence({ id }: { id: string }) {
  const q = useProcess();
  const v = q.data;
  const rows = v ? [...v.issues.map(i => ({ ...i, ok: false })), ...v.passed.map(p => ({ ...p, target: null, ok: true }))].filter(r => r.controls.includes(id)) : [];
  if (q.isError) return <div className={s.alert} role="alert"><div><b>The scan results could not be loaded</b>{failure(q.error)}</div></div>;
  if (!v) return <p className={s.hint} role="status">Loading…</p>;
  if (!v.scan) return <p className={s.hint}>No scan has run yet. <a href="#/compliance">Run the process</a> to keep evidence.</p>;
  if (rows.length === 0) return <p className={s.hint}>No OmniKrux check covers this control. Its evidence is your company’s own work.</p>;
  return <>
    <p className={s.hint}>From the <a href={scanHash(v.scan.id)}>scan of {when(v.scan.finished_at)}</a>.</p>
    <ul className={`${s.plain} ${s.chipcol}`}>{rows.map(r => <li key={`${r.check}:${r.target ?? ""}`} className={s.li}><span className={s.badge} data-g={r.ok ? "done" : "warn"}>{r.ok ? "Passed" : "Open"}</span>{r.ok ? <span>{r.title}</span> : <a href={issueLink(r.check, r.target)}>{r.title}</a>}</li>)}</ul>
  </>;
}
