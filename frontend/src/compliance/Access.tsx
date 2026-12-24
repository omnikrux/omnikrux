import { OpenIn } from "./OpenIn";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useCan } from "../api/useCan";
import {
  cancelReview, decideItem, findPeople, linkSubject, removeGrant, unlinkSubject, setPrefix, startReview, useAccess, useAccessChange, useMyReviews, useReview, useReviews,
  type AccessArea, type AccessPerson, type AccessRow, type AccessView, type Review, type ReviewItem, type Revoke,
} from "./api";
import { failure } from "../api/http";
import { ReviewSheet } from "../features/shell/ReviewSheet";
import s from "./Compliance.module.css";
import { Failed, Load, when } from "./Process";
import { OwnerPicker } from "../features/people/OwnerPicker";

// The Access area: who reaches what in OmniKrux, each cluster's RBAC and each cloud account's IAM, read only.
// Compliance never changes RBAC, IAM or the identity provider: each grant says where it is removed.
export const ACCESS = ["access", "reviews", "leavers"] as const;
export type AccessPage = (typeof ACCESS)[number];
export const ACCESS_TITLE: Record<AccessPage, string> = { access: "People and grants", reviews: "Access reviews", leavers: "Leavers" };
const LEDE: Record<AccessPage, string> = {
  access: "Each person with what they reach: OmniKrux grants and tokens, each cluster's RoleBindings and ClusterRoleBindings, and each cloud account's IAM users and roles. People are matched by their directory id or email, never by a guess.",
  reviews: "Once a quarter, someone keeps or removes each grant in an area. A review is finished when every grant is decided and every removal shows gone on a later read.",
  leavers: "People disabled in or gone from the sign-in directory who still hold a grant. Each one blocks until the grant is removed through the app that owns it.",
};
const STATUS: Record<AccessPerson["status"], [string, string]> = {
  active: ["", "Active"], disabled: ["blocks", "Disabled"], gone: ["blocks", "Not in directory"], unknown: ["warn", "Not checked"], break_glass: ["switch", "Local administrator"],
};
const FLAG: Record<string, string> = { cluster_admin: "Cluster admin", secrets: "Reads Secrets", exec: "Exec into pods" };

function Empty({ title, children }: { title: string; children: ReactNode }) {
  return <div className={s.empty}><b>{title}</b><p>{children}</p></div>;
}

/** Which part of the read this is, and whether it can be trusted as current. */
function Parts({ v }: { v: AccessView }) {
  const d = v.directory;
  return (
    <ul className={s.plain}>
      <li className={s.li}><span className={s.badge} data-g={!d ? "warn" : d.stale ? "warn" : "done"}>{!d ? "Not set up" : d.stale ? "Not current" : "Read"}</span>
        <span><b>Sign-in directory</b><span className={s.count}>{!d ? <><a href="#/settings/sign-in">Set up the directory read in Settings, Sign-in</a>: without it, leavers can't be seen.</> : `${d.provider ?? "Directory"}, read ${d.read_at ? when(d.read_at) : "never"}${d.error ? `. ${d.error}` : ""}`}</span></span><span /></li>
      {v.areas.map(a => <AreaLine key={a.id} a={a} />)}
    </ul>
  );
}

function AreaLine({ a }: { a: AccessArea }) {
  const admin = useCan("compliance", "admin");
  const [prefix, setText] = useState(a.prefix ?? "");
  const save = useAccessChange(setPrefix);
  const iamMissing = a.kind === "cloud" && a.iam === false;
  return (
    <li className={s.li}>
      <span className={s.badge} data-g={iamMissing ? "" : a.error ? "warn" : a.truncated ? "warn" : "done"}>{iamMissing ? "Not read" : a.error ? "Did not answer" : a.truncated ? "Cut short" : "Read"}</span>
      <span><b>{a.name}</b><span className={s.count}>{a.error ?? (a.truncated ? "Only part of the list was read, so no check passes on it." : a.kind === "cluster" ? (a.prefix ? `Names start with ${a.prefix}, stripped before matching.` : "No sign-in prefix set: names are matched as they are.") : "")}</span></span>
      {admin && a.kind === "cluster" ? (
        <form className={s.act} onSubmit={(e: FormEvent) => { e.preventDefault(); save.mutate({ cluster: a.id.slice("cluster:".length), prefix: prefix.trim() }); }}>
          <label className={s.hint}>Sign-in prefix <input value={prefix} onChange={e => setText(e.target.value)} placeholder="oidc:" maxLength={100} /></label>
          <button type="submit" className={s.btn} disabled={save.isPending}>Save</button><Failed error={save.error} />
        </form>
      ) : <span />}
    </li>
  );
}

// Whether a part the leaver check needs did not answer, was cut short or is old (IAM not read aside).
const partial = (v: AccessView) => v.stale || !!v.directory?.stale || v.areas.some(a => a.truncated || (a.error && !(a.kind === "cloud" && a.iam === false)));
const areaName = (v: AccessView, id: string) => v.areas.find(a => a.id === id)?.name ?? id;

const focusOnce = (el: HTMLElement | null) => { el?.focus(); };

/** Where a grant is removed. Compliance itself never removes a cluster binding, an IAM principal or a group membership. */
export function RevokeAt({ row, person }: { row: AccessRow; person?: string }) {
  const [sure, setSure] = useState(false);
  const remove = useAccessChange(removeGrant);
  const r = row.revoke;
  if (r.kind === "omnikrux") {
    // The button is gone once the grant is removed, so the answer takes focus (it would fall to the page otherwise).
    // A read after the removal marks the row too (`removed`), so it stays said after a reload; then nothing takes focus.
    if (remove.isSuccess || row.removed) return <span className={s.hint} role="status" tabIndex={-1} ref={remove.isSuccess ? focusOnce : undefined}>Removed in OmniKrux. The next scan shows it gone.</span>;
    return (
      <>
        <button type="button" className={s.btn} onClick={() => { remove.reset(); setSure(true); }}>Remove grant…</button>
        {sure && <ReviewSheet title={`Remove ${row.what} from ${person ?? row.subject.name}?`} busy={remove.isPending} confirmLabel="Remove grant" cancelLabel="Keep it" danger
          onConfirm={() => remove.mutate(r.grant, { onSuccess: () => setSure(false) })} onCancel={() => setSure(false)} error={remove.error && failure(remove.error)}
          facts={[["What changes", "The grant is removed in OmniKrux. The next scan shows it gone."], ["Who it reaches", person ?? row.subject.name]]} />}
      </>
    );
  }
  if (r.kind === "kubernetes") return <OpenIn app="kubernetes" className={s.btn} href={bindingLink(r)}>Open {r.name} in Kubernetes</OpenIn>;
  if (r.kind === "cloud") return <OpenIn app="infra" className={s.btn} href={`#/infra/resource/${encodeURIComponent(r.resource)}`}>Open in Cloud</OpenIn>;
  if (r.kind === "token") return <a className={s.btn} href="#/settings/tokens">Revoke the token in Settings</a>;
  if (r.kind === "idp") return <span className={s.hint}>Ask your identity provider's admin to take {person ?? "them"} out of the group {r.group}.</span>;
  return <span className={s.hint}>Always there, for when sign-in fails.</span>;
}

// Matched to nobody: no person, not a service identity, not a group the directory knows.
const loose = (r: AccessRow) => !r.person && !r.service && !(r.subject.kind === "Group" && r.members);

/** The row a change takes out of its list is gone, so focus goes to the heading of the list it was in. */
const backTo = (id: string) => () => { setTimeout(() => document.getElementById(id)?.focus(), 0); };

/** An Admin undoes a link or a service mark: the subject is matched as the read finds it again. Audited. */
function Unlink({ row }: { row: AccessRow }) {
  const admin = useCan("compliance", "admin");
  const undo = useAccessChange(unlinkSubject);
  if (!admin || !row.link || !row.subject.id) return null;
  return <><button type="button" className={s.btn} aria-label={`Undo link of ${row.subject.name}`} disabled={undo.isPending} onClick={() => undo.mutate({ area: row.area, subject: row.subject.id! }, { onSuccess: backTo(row.person && !row.service ? "acc-people" : "acc-loose") })}>Undo link</button><Failed error={undo.error} /></>;
}

function Grant({ v, row, person }: { v: AccessView; row: AccessRow; person?: string }) {
  return (
    <li className={s.li}>
      <span className={s.badge}>{row.subject.kind}</span>
      <span><b>{row.what}</b><span className={s.count}>
        {areaName(v, row.area)}, as {row.subject.name}{row.match && `, matched by ${row.match}`}{row.link && ` (${row.link.reason}, ${row.link.by})`}
        {row.flags === null && row.area.startsWith("cluster:") ? ". What the role allows was not read." : ""}
      </span>{row.flags?.map(f => <span key={f} className={s.badge} data-g="warn">{FLAG[f] ?? f}</span>)}</span>
      <span className={s.act}><RevokeAt row={row} person={person} /><Unlink row={row} /></span>
    </li>
  );
}

function Person({ v, p }: { v: AccessView; p: AccessPerson }) {
  const [g, label] = STATUS[p.status];
  return (
    <li><details className={`${s.issue} ${s.people}`}>
      <summary><span className={s.badge} data-g={p.marked ? "risk" : g}>{p.marked ? "Kept on purpose" : label}</span><span><b>{p.name}</b>{p.email && <span className={s.count}>{p.email}</span>}</span><span className={s.r}>{p.rows.length} {p.rows.length === 1 ? "grant" : "grants"}</span></summary>
      <div className={s.fix}>
        {p.marked && <p className={s.hint}>Marked by {p.marked.by}: {p.marked.reason}</p>}
        <ul className={s.plain}>{p.rows.map(r => <Grant key={r.key} v={v} row={r} person={p.name} />)}</ul>
      </div>
    </details></li>
  );
}

/** An Admin links a subject the read could not match, or marks it a service identity with its owner. Audited. */
function LinkForm({ row }: { row: AccessRow }) {
  const [service, setService] = useState(!!row.service);
  const [q, setQ] = useState("");
  const [found, setFound] = useState<{ key: string; name: string; email: string | null }[] | null>(null);
  const [person, setPerson] = useState("");
  const [owner, setOwner] = useState("");
  const [reason, setReason] = useState("");
  const [lookError, setLookError] = useState<unknown>(null);
  const link = useAccessChange(linkSubject);
  const look = async () => {
    setLookError(null);
    try { setFound(await findPeople(q)); } catch (e) { setFound(null); setLookError(e); }
    setPerson("");
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    link.mutate({ area: row.area, subject: row.subject.id!, reason: reason.trim(), ...(service ? { service: true, owner_id: owner } : { person }) }, { onSuccess: backTo(service ? "acc-loose" : "acc-people") });
  };
  return (
    <form className={s.form} onSubmit={submit}>
      <label>This is<select value={service ? "service" : "person"} onChange={e => setService(e.target.value === "service")}><option value="person">a person</option><option value="service">a service identity</option></select></label>
      {service ? <OwnerPicker name="owner" onPick={id => setOwner(id ?? "")} /> : <>
        <label>Find a person<input value={q} onChange={e => setQ(e.target.value)} onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); void look(); } }} placeholder="Name or email" /></label>
        <button type="button" className={s.btn} disabled={q.trim().length < 2} onClick={() => void look()}>Find</button>
        <Failed error={lookError} />
        {found && <label>Person<select value={person} onChange={e => setPerson(e.target.value)} required><option value="">{found.length ? "Pick one" : "Nobody found"}</option>{found.map(p => <option key={p.key} value={p.key}>{p.name}{p.email ? ` (${p.email})` : ""}</option>)}</select></label>}
      </>}
      <label className={s.wide}>Why<input value={reason} onChange={e => setReason(e.target.value)} required minLength={3} maxLength={500} /></label>
      <button type="submit" className={`${s.btn} ${s.primary}`} disabled={link.isPending || (service ? !owner : !person)}>{service ? "Mark as service identity" : "Link to this person"}</button>
      <Failed error={link.error} />
    </form>
  );
}

const SHOW = ["All", "Not matched", "No owner"] as const;

/** The loose rows by where they come from, each group counted, with a filter for the two things someone has to act on. */
function LooseList({ v }: { v: AccessView }) {
  const [only, setOnly] = useState<(typeof SHOW)[number]>("All");
  const rows = [...v.unmatched, ...v.services];
  const hit = (r: AccessRow, f: (typeof SHOW)[number]) => f === "All" || (f === "Not matched" ? !r.service : !!r.service && !r.owner);
  const shown = rows.filter(r => hit(r, only));
  const order = [...v.areas.map(a => a.id), ...new Set(rows.map(r => r.area))];
  const groups = [...new Set(order)].map(id => [id, shown.filter(r => r.area === id)] as const).filter(([, list]) => list.length);
  return <>
    <div className={s.chips} role="group" aria-label="Show">{SHOW.map(f => <button key={f} type="button" className={s.chip} aria-pressed={only === f} onClick={() => setOnly(f)}>{f} {rows.filter(r => hit(r, f)).length}</button>)}</div>
    {groups.length ? groups.map(([id, list]) => <div key={id} className={s.group}><h3>{areaName(v, id)}<span>{list.length}</span></h3><ul className={s.list}>{list.map(r => <Loose key={r.key} v={v} row={r} />)}</ul></div>)
      : <p className={s.hint} role="status">Nothing is in this list.</p>}
  </>;
}

function Loose({ v, row }: { v: AccessView; row: AccessRow }) {
  const admin = useCan("compliance", "admin");
  return (
    <li><details className={s.issue}>
      <summary><span className={s.badge} data-g={row.service ? "" : "warn"}>{row.service ? "Service" : "Not matched"}</span><span><b>{row.subject.name}</b><span className={s.count}>{row.what}</span></span><span className={s.r}>{row.service ? (row.owner ? `Owner ${row.owner}` : <span className={s.badge} data-g="warn">No owner</span>) : row.subject.kind}</span></summary>
      <div className={s.fix}>
        {row.link && <p className={s.hint}>{row.link.by}: {row.link.reason}</p>}
        <ul className={s.plain}><Grant v={v} row={row} /></ul>
        {admin && row.subject.id ? <LinkForm row={row} /> : !row.service && <p className={s.hint}>{row.subject.id ? "A Compliance Admin links it to a person or marks it a service identity." : "No directory group or person has this name: check the grant or the group in your identity provider."}</p>}
      </div>
    </details></li>
  );
}

export function Access({ page }: { page: AccessPage }) {
  const auditor = useCan("compliance", "auditor");
  const head = <div className={s.head}><h2>{ACCESS_TITLE[page]}</h2></div>;
  if (page === "reviews") return <Reviews head={head} />;
  if (!auditor) return <section className={s.island}>{head}<Empty title="This needs Auditor or Admin on Compliance">Who reaches what is shown to Compliance Auditors and Admins only.</Empty></section>;
  return <Read page={page} head={head} />;
}

function Read({ page, head }: { page: Exclude<AccessPage, "reviews">; head: ReactNode }) {
  const q = useAccess();
  return (
    <Load q={q} what="Who reaches what">{() => {
      const v = q.data!;
      const top = <section className={s.island}>{head}<p className={s.lede}>{LEDE[page]}</p>
        {v.read_at ? <p className={s.hint}>{v.stale ? <span className={s.badge} data-g="warn">Not current</span> : null} Read by the scan of {when(v.read_at)}. Removals show after the next scan.</p> : null}</section>;
      if (!v.read_at) return <>{top}<section className={s.island}><Empty title="Nothing has been read yet">The scan on the <a href="#/compliance">Overview</a> reads who reaches what.</Empty></section></>;
      if (page === "leavers") {
        const gone = v.people.filter(p => v.leavers.includes(p.key));
        return <>{top}<section className={s.island}>
          {!v.directory ? <Empty title="No directory read is set up">Leavers are seen against the sign-in directory. Set up its read in <a href="#/settings/sign-in">Settings, Sign-in</a>.</Empty>
            : gone.length ? <>{partial(v) && <p className={s.hint}>Part of the read is missing, cut short or old (see People and grants), so this list may be short.</p>}<ul className={s.list}>{gone.map(p => <Person key={p.key} v={v} p={p} />)}</ul></>
            : partial(v) ? <Empty title="Not checked">Part of the read is missing, cut short or old (see People and grants), so someone who left may still have access there.</Empty>
            : <Empty title="Nobody who left still has access">Every person disabled in or gone from the directory holds no grant.</Empty>}
          <Marked v={v} gone={gone} />
        </section></>;
      }
      return <>{top}
        <section className={s.island} aria-labelledby="acc-parts"><h2 id="acc-parts" className={s.h2}>What was read</h2><Parts v={v} /></section>
        <section className={s.island} aria-labelledby="acc-people"><h2 id="acc-people" tabIndex={-1} className={s.h2}>People</h2>
          {v.people.length ? <ul className={s.list}>{v.people.map(p => <Person key={p.key} v={v} p={p} />)}</ul> : <Empty title="Nobody holds a grant">Nothing in the read is matched to a person.</Empty>}</section>
        <section className={s.island} aria-labelledby="acc-loose"><h2 id="acc-loose" tabIndex={-1} className={s.h2}>Not matched and service identities</h2>
          <p className={s.lede}>A subject the read could not tie to one person, and every token, service account and role. Each service identity needs an owner.</p>
          {v.unmatched.length + v.services.length ? <LooseList v={v} /> : <Empty title="Everything is matched">Every subject is a known person.</Empty>}</section>
      </>;
    }}</Load>
  );
}

/** An Admin marks a leaver as kept on purpose (a guest the directory leaves out), with a reason. Audited. */
function Marked({ v, gone }: { v: AccessView; gone: AccessPerson[] }) {
  const admin = useCan("compliance", "admin");
  const [who, setWho] = useState("");
  const [reason, setReason] = useState("");
  const mark = useAccessChange(linkSubject);
  const kept = v.people.filter(p => p.marked);
  return <>
    {kept.length > 0 && <div className={s.group}><h3>Kept on purpose<span>{kept.length}</span></h3><ul className={s.list}>{kept.map(p => <Person key={p.key} v={v} p={p} />)}</ul></div>}
    {admin && gone.length > 0 && (
      <form className={s.form} onSubmit={(e: FormEvent) => { e.preventDefault(); mark.mutate({ area: "people", subject: who, reason: reason.trim() }); }}>
        <label>Keep on purpose<select value={who} onChange={e => setWho(e.target.value)} required><option value="">Pick a person</option>{gone.map(p => <option key={p.key} value={p.key}>{p.name}</option>)}</select></label>
        <label className={s.wide}>Why<input value={reason} onChange={e => setReason(e.target.value)} required minLength={3} maxLength={500} placeholder="A guest the directory read leaves out" /></label>
        <button type="submit" className={s.btn} disabled={mark.isPending}>Mark as kept</button><Failed error={mark.error} />
      </form>
    )}
  </>;
}

function Reviews({ head }: { head: ReactNode }) {
  const operator = useCan("compliance", "operator");
  const auditor = useCan("compliance", "auditor");
  const q = useReviews();
  const [open, setOpen] = useState<string | null>(null);
  const rowEls = useRef<Record<string, HTMLLIElement | null>>({});
  if (!operator && !auditor) return <section className={s.island}>{head}<Empty title="This needs Operator, Auditor or Admin on Compliance">Reviewers decide their own items in <a href="#/compliance/mine">My tasks</a>.</Empty></section>;
  return (
    <>
      <section className={s.island}>{head}<p className={s.lede}>{LEDE.reviews}</p></section>
      <Load q={q} what="The access reviews">{() => <>
        {operator && <Start areas={q.data!.areas} going={q.data!.reviews.filter(r => !r.closed_at).map(r => r.area)} />}
        <section className={s.island} aria-labelledby="acc-reviews"><h2 id="acc-reviews" className={s.h2}>Reviews</h2>
          {q.data!.reviews.length ? <ul className={s.list}>{q.data!.reviews.map(r => (
            <li key={r.id} ref={el => { rowEls.current[r.id] = el; }} tabIndex={-1} className={s.revli}><button type="button" className={`${s.scan} ${s.revrow}`} aria-expanded={auditor ? open === r.id : undefined} disabled={!auditor} onClick={() => setOpen(open === r.id ? null : r.id)}>
              <span><b>{r.area_name}</b><span className={s.count}>{r.reviewer}, started {when(r.started_at)}</span><span className={s.count}>{r.decided} of {r.items} decided, {r.removed} removed, {r.gone} seen gone</span></span>
              <span className={s.badge} data-g={r.cancelled ? "" : r.closed_at ? "done" : "warn"}>{r.cancelled ? "Cancelled" : r.closed_at ? `Finished ${when(r.closed_at)}` : "Going"}</span>
            </button>{operator && !r.closed_at && <Cancel id={r.id} done={() => rowEls.current[r.id]?.focus()} />}{open === r.id && <Detail id={r.id} />}</li>
          ))}</ul> : <Empty title="No review yet">{operator ? "Start one above: pick an area and who reviews it." : "An Operator starts a review for each area."}</Empty>}
        </section>
      </>}</Load>
    </>
  );
}

function Start({ areas, going }: { areas: { id: string; name: string; items: number; whole: boolean }[]; going: string[] }) {
  const [area, setArea] = useState("");
  const [reviewer, setReviewer] = useState("");
  const start = useAccessChange(startReview);
  const picked = areas.find(a => a.id === area);
  const off = areas.filter(a => !a.whole || !a.items || going.includes(a.id));
  return (
    <section className={s.island} aria-labelledby="acc-start"><h2 id="acc-start" className={s.h2}>Start a review</h2>
      <form className={s.form} onSubmit={(e: FormEvent) => { e.preventDefault(); start.mutate({ area, reviewer: reviewer.trim() }, { onSuccess: () => { setArea(""); setReviewer(""); } }); }}>
        <label>Area<select value={area} onChange={e => setArea(e.target.value)} required><option value="">Pick an area</option>
          {areas.map(a => <option key={a.id} value={a.id} disabled={!a.whole || !a.items || going.includes(a.id)}>{a.name}, {a.items} {a.items === 1 ? "grant" : "grants"}{going.includes(a.id) ? ", review going" : !a.whole ? ", not read whole" : ""}</option>)}</select></label>
        <label>Reviewer's email<input type="email" value={reviewer} onChange={e => setReviewer(e.target.value)} required maxLength={200} placeholder="As they sign in" /></label>
        <button type="submit" className={`${s.btn} ${s.primary}`} disabled={start.isPending || !picked}>Start review</button>
        <Failed error={start.error} />
      </form>
      {off.length > 0 && <ul className={`${s.plain} ${s.hint}`}>{off.map(a => <li key={a.id}><b>{a.name}</b> can't be picked: {going.includes(a.id) ? "a review of it is going" : !a.whole ? "it was not read whole, so some grants are missing" : "it holds no grants"}.</li>)}</ul>}
      <p className={s.hint}>The reviewer sees each grant in My tasks, with a Member role or more on Compliance.</p>
    </section>
  );
}

/** An Operator ends a review that can't finish, with a reason. It never counts as a review. */
function Cancel({ id, done }: { id: string; done: () => void }) {
  const [asking, setAsking] = useState(false);
  const [why, setWhy] = useState("");
  const cancel = useAccessChange(cancelReview);
  const opener = useOpened(asking);
  if (!asking) return <button ref={opener} type="button" className={s.btn} onClick={() => setAsking(true)}>Cancel review…</button>;
  return (
    <form className={s.form} onSubmit={(e: FormEvent) => { e.preventDefault(); cancel.mutate({ id, reason: why.trim() }, { onSuccess: done }); }}>
      <label className={s.wide}>Why it is cancelled<input autoFocus value={why} onChange={e => setWhy(e.target.value)} required minLength={3} maxLength={500} placeholder="The reviewer left the company" /></label>
      <div className={s.actions}>
        <button type="submit" className={`${s.btn} ${s.primary}`} disabled={cancel.isPending}>Cancel review</button>
        <button type="button" className={s.btn} onClick={() => setAsking(false)}>Back</button>
      </div><Failed error={cancel.error} />
    </form>
  );
}

/** The Kubernetes app's link to one binding: its list on that cluster, filtered to it, opened by uid when the read has one. */
function bindingLink(r: Extract<Revoke, { kind: "kubernetes" }>): string {
  const q = new URLSearchParams({ cluster: r.cluster, name: r.name });
  if (r.namespace) q.set("namespace", r.namespace);
  if (r.uid) q.set("uid", r.uid);
  return `#kind=${r.resource}?${q}`;
}

const decidedBy = (i: ReviewItem) => i.decider === "admin" ? "an Admin on Compliance" : i.decider;

function Detail({ id }: { id: string }) {
  const q = useReview(id);
  const admin = useCan("compliance", "admin");
  return <div className={`${s.fix} ${s.flush}`}><Load q={q} what="The review">{() => <ul className={`${s.plain} ${s.decided}`}>{q.data!.rows.map(i => (
    <li key={i.key} className={s.li}>
      <Decision i={i} />
      <span><b>{i.row.subject.name}</b>{loose(i.row) && <span className={s.badge} data-g="warn">Not matched to a person</span>}<span className={s.count}>{i.row.what}{i.reason && `. ${i.reason}`}{i.decided_by && `, ${i.decided_by}`}{!i.decision && i.decider && `. The reviewer's own access: ${decidedBy(i)} decides it`}</span>
        {admin && loose(i.row) && i.row.subject.id && !i.gone_at && !q.data!.closed_at && <details><summary className={s.hint}>Link to a person</summary><LinkForm row={i.row} /></details>}
      </span>
      <span className={s.r}>{i.decided_at && when(i.decided_at)}</span>
    </li>
  ))}</ul>}</Load></div>;
}

function Decision({ i }: { i: ReviewItem }) {
  if (!i.decision) return <span className={s.badge} data-g="warn">To decide</span>;
  if (i.decision === "keep") return <span className={s.badge} data-g="done">Kept</span>;
  return <span className={s.badge} data-g={i.gone_at ? "done" : "blocks"}>{i.gone_at ? "Removed, gone" : "Remove, still there"}</span>;
}

/** In My tasks: the reviews this person reviews, item by item. */
export function MyReviews() {
  const q = useMyReviews();
  if (!q.data?.length) return null;
  return <>{q.data.map(r => <MyReview key={r.id} r={r} />)}</>;
}

function MyReview({ r }: { r: Review & { rows: ReviewItem[] } }) {
  const routed = r.rows.every(i => i.mine && i.decider);
  return (
    <div className={s.group}>
      <h3>Access review: {r.area_name}<span>{r.decided} of {r.items} decided</span></h3>
      {routed && <p className={s.hint}>These items are about {r.reviewer}'s own access, so they come to you: nobody decides their own.</p>}
      <p className={s.hint}>Keep each grant this person still needs, or remove it with a reason. A removal counts once the next scan shows it gone.</p>
      <ul className={s.list}>{r.rows.map(i => <Item key={i.key} id={r.id} i={i} />)}</ul>
    </div>
  );
}

/** Focus goes into a form that just opened, and back to the button that opened it when it closes. */
function useOpened(open: boolean) {
  const opener = useRef<HTMLButtonElement>(null);
  const was = useRef(false);
  useEffect(() => { if (was.current && !open) opener.current?.focus(); was.current = open; }, [open]);
  return opener;
}

function Item({ id, i }: { id: string; i: ReviewItem }) {
  const [why, setWhy] = useState(i.reason ?? "");
  const [removing, setRemoving] = useState(false);
  const [changing, setChanging] = useState(false);
  const choosing = !i.decision || changing;
  const opener = useOpened(removing);
  const changer = useOpened(choosing);
  const decide = useAccessChange(decideItem);
  const done = { onSuccess: () => { setRemoving(false); setChanging(false); } };
  return (
    <li className={`${s.risk} ${s.review}`}>
      <div><b>{i.row.subject.name}</b><p>{i.row.what}{loose(i.row) && ". Not matched to a person: a Compliance Admin can link it to someone"}</p>{i.decision === "remove" && i.reason && <p className={s.hint}>{i.reason}</p>}{i.decision === "remove" && !i.gone_at && <RevokeAt row={i.row} person={i.row.subject.name} />}</div>
      <Decision i={i} />
      {i.gone_at ? <span /> : i.mine === false ? <span className={s.hint}>Your own access: {decidedBy(i)} decides it.</span> : removing ? (
        <form className={s.act} onSubmit={(e: FormEvent) => { e.preventDefault(); decide.mutate({ id, key: i.key, decision: "remove", reason: why.trim() }, done); }}>
          <input autoFocus aria-label="Why it is removed" value={why} onChange={e => setWhy(e.target.value)} required minLength={3} maxLength={500} placeholder="Why it is removed" />
          <button type="submit" className={`${s.btn} ${s.primary}`} disabled={decide.isPending}>Remove</button>
          <button type="button" className={s.btn} onClick={() => setRemoving(false)}>Back</button><Failed error={decide.error} />
        </form>
      ) : choosing ? (
        <span className={s.act}>
          <button type="button" className={s.btn} disabled={decide.isPending} onClick={() => decide.mutate({ id, key: i.key, decision: "keep", reason: null }, done)}>Keep</button>
          {i.row.revoke.kind !== "none" && <button ref={opener} type="button" className={s.btn} onClick={() => setRemoving(true)}>Remove…</button>}
          {changing && <button type="button" className={s.btn} onClick={() => setChanging(false)}>Leave it</button>}<Failed error={decide.error} />
        </span>
      ) : <span className={s.act}><button ref={changer} type="button" className={s.btn} aria-label={`Change the decision on ${i.row.subject.name}`} onClick={() => setChanging(true)}>Change</button></span>}
    </li>
  );
}
