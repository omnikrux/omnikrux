import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useCan } from "../../api/useCan";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { ago, useOverview } from "../api";
import { useEnvironments } from "../build/api";
import { useRun, useStartCode, useWritable } from "./codify";
import Inspector from "./Inspector";
import type { ViewProps } from "./InventoryView";
import { Coded, Failed, num, plural, regionLabel, Skeleton } from "./parts";
import { accept, BUCKETS, merge, move, propose, rename, splitByType, undoAccept, useMembers, useSplit, type Bucket, type Split, type SplitState } from "./split";
import base from "../Infra.module.css";
import shared from "./Discovery.module.css";
import styles from "./Split.module.css";

/** `done` runs only when the server took the change, so a refusal keeps what was typed or ticked. */
type Act = (job: () => Promise<unknown>, done?: () => void) => void;
const regionsOf = (s: SplitState) => s.regions.map(regionLabel).join(", ");
const accepted = (n: number) => `${plural(n, "state")} ${n === 1 ? "is" : "are"} accepted.`;
const goneText = (n: number, of = "") => (n === 1 ? `1 resource${of} no longer exists` : `${num(n)} resources${of} no longer exist`);
const NAME = /^[a-z0-9]+(-[a-z0-9]+)*$/;
const Sure = ({ sure }: { sure: SplitState["sure"] }) => <span className={styles.sure} data-sure={sure}>{sure === "sure" ? "Sure" : "Less sure"}</span>;

/** A select and a button: choosing with the arrow keys must not move anything by itself. */
function MoveTo({ states, from, what, busy, onMove }: { states: SplitState[]; from: string; what: string; busy: boolean; onMove(to: string, newName?: string): void }) {
  const [to, setTo] = useState("");
  const [fresh, setFresh] = useState("");
  // A new state is a name, then the move; the server makes it proposed, never accepted.
  const free = !states.some(s => s.name.toLowerCase() === fresh.toLowerCase());
  const ok = NAME.test(fresh) && free;
  const account = states.find(s => s.id === from)?.account_id;
  return (
    <span className={styles.moveTo}>
      <select className={shared.select} aria-label={`Move ${what} to`} value={to} disabled={busy} onChange={e => setTo(e.target.value)}>
        <option value="">Move to…</option>
        {states.filter(s => s.id !== from && !s.accepted && (!account || s.account_id === account)).map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
        {(Object.keys(BUCKETS) as Bucket[]).filter(b => b !== from).map(b => <option key={b} value={b}>{BUCKETS[b]}</option>)}
        <option value="new">New state…</option>
      </select>
      {to === "new" && (
        <>
          <input className={shared.find} aria-label={`Name of the new state for ${what}`} aria-invalid={fresh !== "" && !ok} value={fresh} maxLength={90} placeholder="new-state-name"
            onChange={e => setFresh(e.target.value)} onKeyDown={e => { if (e.key === "Enter" && ok && !busy) { e.preventDefault(); onMove("new", fresh); setTo(""); setFresh(""); } }} />
          {fresh !== "" && !ok && <small className={base.hint} role="status">{!free ? "A state has this name." : "Lowercase letters, digits and single hyphens."}</small>}
        </>
      )}
      {to && <button type="button" className={`${base.btn} ${base.btnSm}`} disabled={busy || (to === "new" && !ok)} onClick={() => { onMove(to, to === "new" ? fresh : undefined); setTo(""); setFresh(""); }}>{to === "new" ? "Make and move" : "Move"}</button>}
    </span>
  );
}

function NameForm({ start, label, submit, busy, onName, onType, onCancel }: { start: string; label: string; submit: string; busy: boolean; onName(name: string): void; onType(): void; onCancel(): void }) {
  const [name, setName] = useState(() => start.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 90));
  const send = (e: FormEvent) => { e.preventDefault(); if (NAME.test(name)) onName(name); };
  return (
    <form className={styles.nameForm} onSubmit={send} onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); onCancel(); } }}>
      <input className={shared.find} autoFocus aria-label={label} value={name} maxLength={90} onChange={e => { setName(e.target.value); onType(); }} />
      <button type="submit" className={`${base.btn} ${base.btnPrimary}`} disabled={busy || !NAME.test(name)}>{submit}</button>
      <button type="button" className={`${base.btn} ${base.btnGhost}`} onClick={onCancel}>Cancel</button>
      <small className={base.hint}>Lowercase letters, digits and single hyphens, up to 90 characters.</small>
    </form>
  );
}

/** The right panel: one state or one bucket, why it holds what it holds, and its resources. */
function Panel({ id, split, locked, busy, hidden, refusal, act, say, onReset, onOpen, onClose, onGone }: {
  id: string; split: Split; locked: boolean; busy: boolean; hidden: boolean; refusal: ReactNode; act: Act; say(done: string): void; onReset(): void; onOpen(resource: string, movable: boolean): void; onClose(): void; onGone(): void;
}) {
  const state = split.states.find(s => s.id === id);
  const bucket = id in BUCKETS ? (id as Bucket) : null;
  const count = state?.count ?? (bucket ? split[bucket] : 0);
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [renaming, setRenaming] = useState(false);
  const [splitting, setSplitting] = useState(false);
  const [undoing, setUndoing] = useState(false);
  const operator = useCan("infra", "operator");
  const env = useEnvironments().data?.environments.find(e => e.id === state?.environment_id);
  // Build's Remove also works for code written from the cloud, but that would forget the code.
  const undoable = !!env?.removable && !env.from_cloud && !env.last_apply_at;
  const [picked, setPicked] = useState<string[]>([]);
  useEffect(() => { const t = setTimeout(() => setQ(text.trim()), 200); return () => clearTimeout(t); }, [text]);
  useEffect(() => setPicked([]), [q]);
  const root = useRef<HTMLElement>(null);
  // A move, an accept or a split removes the control that had the focus; Escape must keep working.
  useEffect(() => { if (!hidden && !busy && document.activeElement === document.body) root.current?.focus(); }, [hidden, busy]);
  useEffect(() => { root.current?.focus(); }, []);
  const members = useMembers(id, split.made_at, q);
  const rows = members.data?.pages.flat() ?? [];
  const fixed = !operator || locked || !!state?.accepted;
  // What is already in code stays in its environment.
  const movable = fixed ? [] : rows.filter(r => !r.status || r.status === "not_yet").map(r => r.resource_id);
  const chosen = picked.filter(p => movable.includes(p));
  const nameOf = (to: string, fresh?: string) => fresh ?? split.states.find(s => s.id === to)?.name ?? BUCKETS[to as Bucket];
  const send = (ids: string[], to: string, fresh?: string) => act(() => move({ resource_ids: ids }, to, fresh), () => { say(`Moved ${plural(ids.length, "resource")} to ${nameOf(to, fresh)}.`); setPicked(p => p.filter(x => !ids.includes(x))); });
  const targets = split.states.some(s => !s.accepted);
  const title = state?.name ?? (bucket ? BUCKETS[bucket] : "");
  // The row's chip is short; the advice it stands for is said here.
  const more = state?.reasons.map(r => /^more of (.+) \(accepted\)$/.exec(r)?.[1]).find(Boolean);

  return (
    <aside ref={root} tabIndex={-1} className={shared.insp} aria-label={`${bucket ? "Bucket" : "State"} ${title}`}
      onKeyDown={e => {
        if (e.key !== "Escape") return;
        e.stopPropagation();
        // An armed "Press again" is cancelled first; only a second Escape closes the panel.
        if (undoing || splitting) { setUndoing(false); setSplitting(false); } else onClose();
      }}>
      <div className={shared.inspTop}>
        <div className={shared.inspTitle}>
          <h2>{title}</h2>
          <button type="button" className={`${base.btn} ${base.btnGhost} ${base.btnSm}`} onClick={onClose}>Close</button>
        </div>
        <p className={base.hint}>
          {state ? `${plural(state.count, "resource")}, ${state.kind}, ${regionsOf(state)}`
            : `${plural(count, "resource")}. ${bucket === "left_out" ? "Scanned and searched, but not written as code." : targets ? (count === 1 ? "Nothing says where it belongs. Move it to a state, leave it out, or leave it here." : "Nothing says where these belong. Move each to a state, leave it out, or leave it here.") : "Every state is accepted. To add one of these to a state, open it and use Adopt into a state, or leave it out."}`}
        </p>
        {locked && !state?.accepted && <p className={base.hint}>Out of date: Accept, Rename, Split and Move are off until you propose again, above.</p>}
        {state?.environment_name && !state.accepted && <p className={base.hint}>Becomes {state.environment_name} in Build</p>}
        {more && <p>These look like more of {more}, which is accepted, and they may replace some of its resources. To add one there, open it and use Adopt into a state.</p>}
        {state && (
          <div className={shared.badges}>
            <Sure sure={state.sure} />
            {state.accepted && state.environment_id && <a className={`${base.btn} ${base.btnSm}`} href={`#/infra/build/${encodeURIComponent(state.environment_id)}`}>Open in Build</a>}
            {/* The same condition as Remove environment in Build: nothing applied yet. */}
            {operator && state.accepted && state.environment_id && undoable && !locked && (
              <button type="button" className={`${base.btn} ${base.btnSm}`} disabled={busy} onBlur={() => setUndoing(false)}
                onClick={() => { if (!undoing) return setUndoing(true); setUndoing(false); act(() => undoAccept(id), () => say(`${title} is proposed again. Its environment was removed, nothing changed in the cloud.`)); }}>
                {undoing ? "Press again to undo accept" : "Undo accept"}
              </button>
            )}
            {!fixed && !renaming && (
              <>
                <button type="button" className={`${base.btn} ${base.btnSm} ${base.btnPrimary}`} disabled={busy} onClick={() => act(() => accept({ state_ids: [id] }), () => say(`${title} is accepted.`))}>Accept this state</button>
                <button type="button" className={`${base.btn} ${base.btnSm}`} disabled={busy} onClick={() => setRenaming(true)}>Rename</button>
                <button type="button" className={`${base.btn} ${base.btnSm}`} disabled={busy} onBlur={() => setSplitting(false)}
                  onClick={() => { if (!splitting) return setSplitting(true); setSplitting(false); act(() => splitByType(id).then(onGone), () => say(`Split ${title} by type. The new states start with ${title}-.`)); }}>
                  {splitting ? "Press again to split by type" : "Split by type"}
                </button>
              </>
            )}
          </div>
        )}
        {state && renaming && <NameForm start={state.name} label="New name" submit="Save name" busy={busy} onType={onReset} onCancel={() => { setRenaming(false); onReset(); root.current?.focus(); }} onName={name => act(() => rename(id, name), () => setRenaming(false))} />}
        {operator && state?.accepted && <p className={base.hint}>{locked ? "Accepted. Propose again before undoing the accept." : env && !undoable ? "Accepted. It cannot be undone here once code was written or something was applied. Remove the environment in Build." : "Accepted. Undo accept puts it back to proposed and removes its environment. Nothing changes in the cloud."}</p>}
        {!!state?.accepted && !!state.gone && <p className={base.hint}>{goneText(state.gone, " of this accepted state")}. To put new ones into a state with this name, remove {env ? `${env.service}/${env.name}` : "its environment"} in Build (nothing changes in the cloud), then Propose again.</p>}
        {refusal}
      </div>
      <div className={shared.inspBody}>
        {state && state.reasons.length > 0 && (
          <section>
            <h3 className={styles.h3}>Why these belong together</h3>
            <p className={styles.whys}>{state.reasons.map(r => <span key={r}>{r}</span>)}</p>
          </section>
        )}
        <div className={styles.filter}>
          <input className={shared.find} data-infra-search type="search" aria-label="Search these resources" placeholder="Search name or type  ( / )" value={text} onChange={e => setText(e.target.value)}
            onKeyDown={e => { if (e.key === "Escape" && text) { e.preventDefault(); e.stopPropagation(); setText(""); } }} />
        </div>
        {members.isPending && <Skeleton what="the resources" />}
        {members.isError && <Failed error={members.error} kept={rows.length > 0} retry={() => void members.refetch()} />}
        {members.data && rows.length === 0 && <p className={base.hint}>{q ? "Nothing matches." : "Nothing here."}</p>}
        {movable.length > 0 && (
          <div className={styles.bulk}>
            <label>
              <input type="checkbox" checked={chosen.length === movable.length} onChange={e => setPicked(e.target.checked ? movable : [])} />
              {chosen.length ? `${num(chosen.length)} selected` : `Select all ${num(movable.length)} shown`}
            </label>
            {chosen.length > 0 && <MoveTo states={split.states} from={id} what="the selected" busy={busy} onMove={(to, n) => send(chosen, to, n)} />}
            {/* More than is loaded: the server moves the whole group. */}
            {members.hasNextPage && !chosen.length && (
              <span className={styles.moveTo}>
                {q ? "All matches" : `All ${num(count)}`}
                <MoveTo states={split.states} from={id} what="the whole group" busy={busy} onMove={(to, n) => act(() => move({ group: { state_id: id, q } }, to, n), () => say(`Moved to ${nameOf(to, n)}.`))} />
              </span>
            )}
          </div>
        )}
        <ul className={base.plain}>
          {rows.map(r => (
            <li key={r.resource_id} className={styles.member}>
              {movable.includes(r.resource_id) && <input type="checkbox" aria-label={`Select ${r.name}`} checked={picked.includes(r.resource_id)} onChange={e => setPicked(p => (e.target.checked ? [...p, r.resource_id] : p.filter(x => x !== r.resource_id)))} />}
              <span className={styles.who}>
                <button type="button" className={base.link} onClick={() => onOpen(r.resource_id, movable.includes(r.resource_id))}>{r.name}</button>
                <small>{r.native_id.split("/").pop()}{r.region ? `, ${r.region}` : ""}. {r.type}{r.why ? `. ${r.why}` : ""}</small>
                {r.exception_reason && <small className={styles.exception}>Exception: {r.exception_reason}</small>}
              </span>
              {/* Before a state is accepted, "not in code yet" would be on every row and say nothing. */}
              {r.status && (state?.accepted || r.status !== "not_yet") && <Coded status={r.status} />}
              {r.status === "needs_you" && <a className={`${base.btn} ${base.btnSm}`} href="#/infra/code">Answer</a>}
              {r.sure === "less_sure" && <Sure sure={r.sure} />}
              {movable.includes(r.resource_id) && <MoveTo states={split.states} from={id} what={r.name} busy={busy} onMove={(to, n) => send([r.resource_id], to, n)} />}
            </li>
          ))}
        </ul>
        {members.hasNextPage && <button type="button" className={base.btn} disabled={members.isFetchingNextPage} onClick={() => void members.fetchNextPage()}>{members.isFetchingNextPage ? "Loading…" : "Load more"}</button>}
      </div>
    </aside>
  );
}

function Review({ split, view }: { split: Split; view: ViewProps }) {
  const client = useQueryClient();
  const code = useOverview().data?.code;
  // "See them" on Write the code lands on the Leave out list.
  const [panel, setPanel] = useState<string | null>(() => (location.hash === "#/infra/split/left_out" ? "left_out" : null));
  const [from, setFrom] = useState({ state: "", resource: "", movable: false });
  const [said, setSaid] = useState("");
  const [all, setAll] = useState<"" | "sure" | "going">("");
  const [picked, setPicked] = useState<string[]>([]);
  const [merging, setMerging] = useState(false);
  const opener = useRef<HTMLElement | null>(null);
  const job = useMutation({
    mutationFn: (run: () => Promise<unknown>) => run(),
    onSettled: () => Promise.all(["split", "overview", "environments"].map(k => client.invalidateQueries({ queryKey: ["infra", k] }))),
  });
  const forget = () => { if (job.isError) job.reset(); };
  // Only a refused merge shows beside the merge form: other refusals stay where their action was.
  const merged = useRef(false);
  const act: Act = (run, done) => { merged.current = false; setSaid(""); job.mutate(run, { onSuccess: done }); };
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => { if ((job.isSuccess || job.isError) && document.activeElement === document.body) list.current?.focus(); }, [job.isSuccess, job.isError, merging]);
  // The refusal shows where the action was taken, and goes when that place is left.
  const refusal = job.isError && <p className={base.alert} data-tone="bad" role="alert"><span>{failure(job.error)}</span></p>;
  const operator = useCan("infra", "operator");
  const locked = split.status === "out_of_date";
  const busy = job.isPending || locked;
  const states = [...split.states].sort((a, b) => a.name.localeCompare(b.name));
  const open = states.filter(s => !s.accepted);
  const chosen = open.filter(s => picked.includes(s.id));
  const atMerge = merging && chosen.length > 1 && merged.current;
  const shown = panel && (panel in BUCKETS || states.some(s => s.id === panel)) ? panel : null;
  const total = states.reduce((n, s) => n + s.count, 0);
  const groups = [
    ["Foundation", "shared by many states, the others refer to it", states.filter(s => s.kind === "foundation")],
    ["Services", "one state per service and environment", states.filter(s => s.kind !== "foundation")],
  ] as const;
  // shortcut: the account shows only when the states span more than one
  const several = new Set(states.map(s => s.account_id)).size > 1;
  const write = useStartCode();
  const running = useRun().data?.status === "running";
  const writable = useWritable(states);
  const openState = (id: string) => { opener.current = document.activeElement as HTMLElement | null; job.reset(); view.onClose(); setPanel(id); };
  const closeState = () => { job.reset(); setPanel(null); opener.current?.focus(); };
  const home = states.find(s => s.id === from.state);

  return (
    <>
      {!shown && !view.openId && !atMerge && refusal}
      {write.isError && <p className={base.alert} data-tone="bad" role="alert"><span>{failure(write.error)}</span></p>}
      <div className={styles.work} data-panel={shown || view.openId ? true : undefined}>
        <div ref={list} tabIndex={-1} className={styles.list}>
          <p className={base.hint} role="status">{said}</p>
          <div className={`${base.island} ${shared.wrapTable} ${styles.states}`}>
            <table className={shared.tbl}>
              <thead><tr><th scope="col">State</th><th scope="col">Region</th><th scope="col">Resources</th><th scope="col">Why grouped</th><th scope="col">Sure</th></tr></thead>
              {groups.map(([label, note, list]) => list.length > 0 && (
                <tbody key={label}>
                  <tr className={styles.group}><th colSpan={5} scope="colgroup">{label} <span>{note}</span></th></tr>
                  {list.map(s => (
                    <tr key={s.id} data-on={shown === s.id || undefined} data-tone={!s.accepted && s.sure === "less_sure" ? "warn" : undefined}>
                      <th scope="row">
                        <span className={styles.name}>
                          <input type="checkbox" aria-label={`Select ${s.name}`} disabled={!operator || s.accepted || locked} checked={picked.includes(s.id) && !s.accepted}
                            onChange={e => setPicked(p => (e.target.checked ? [...p, s.id] : p.filter(x => x !== s.id)))} />
                          <button type="button" aria-current={shown === s.id || undefined} onClick={() => openState(s.id)}>{s.name}</button>
                          {several && <span className={base.hint}>{s.account}</span>}
                          {s.accepted && <span className={base.badge}>Accepted</span>}
                          {!!s.gone && <span className={base.hint}>{goneText(s.gone)}</span>}
                        </span>
                      </th>
                      <td title={regionsOf(s)}>{regionsOf(s)}</td>
                      <td>{num(s.count)}</td>
                      <td title={s.reasons.join(", ")}><span className={styles.whys}>{s.reasons.slice(0, 3).map(r => <span key={r}>{r}</span>)}{s.reasons.length > 3 && <em>+{s.reasons.length - 3}</em>}</span></td>
                      <td><Sure sure={s.sure} /></td>
                    </tr>
                  ))}
                </tbody>
              ))}
              <tbody>
                <tr className={styles.group}><th colSpan={5} scope="colgroup">Stays out of the code <span>still scanned and searched</span></th></tr>
                {(Object.keys(BUCKETS) as Bucket[]).map(b => (
                  <tr key={b} data-on={shown === b || undefined} data-tone={b === "no_clear_home" && split[b] > 0 ? "warn" : undefined}>
                    <th scope="row"><button type="button" aria-current={shown === b || undefined} onClick={() => openState(b)}>{BUCKETS[b]}</button></th>
                    <td /><td>{num(split[b])}</td>
                    <td colSpan={2} className={shared.none}>{b === "left_out" ? "What you chose to leave out" : open.length ? "You decide: a state, or leave it out" : "All states are accepted: open one and use Adopt into a state, or leave it out"}</td>
                  </tr>
                ))}
                {code && ([["Made by the cloud", code.cloud_made, "Made and removed with something else"], ["Owned elsewhere", code.elsewhere, "Another tool already manages these"]] as const).map(([label, n, why]) => (
                  <tr key={label}><th scope="row">{label}</th><td /><td>{num(n)}</td><td colSpan={2} className={shared.none}>{why}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className={`${base.island} ${styles.act}`}>
            {atMerge && !view.openId && refusal}
            {merging && chosen.length > 1 ? (
              <NameForm start={chosen[0].name} label="Name of the merged state" submit={`Merge ${chosen.length} states`} busy={busy} onType={forget} onCancel={() => { setMerging(false); job.reset(); }}
                onName={name => { act(() => merge(chosen.map(s => s.id), name), () => { setMerging(false); setPicked([]); setSaid(`Merged ${chosen.length} states into ${name}.`); }); merged.current = true; }} />
            ) : (
              <>
                <span><b>{plural(states.length, "state")}, {plural(total, "resource")}.</b> <span className={base.hint}>{!states.length ? "No states are proposed, the rows above say where everything is." : open.length ? `${num(open.length)} to accept. Accepting makes an environment in Build.` : "All accepted."} Nothing changes in the cloud.</span></span>
                {operator && <span className={styles.buttons}>
                  {chosen.length > 1 && <button type="button" className={base.btn} disabled={busy} onClick={() => setMerging(true)}>Merge {chosen.length} states</button>}
                  {chosen.length > 0 && <button type="button" className={base.btn} disabled={busy} onClick={() => act(() => accept({ state_ids: chosen.map(s => s.id) }), () => { setPicked([]); setSaid(accepted(chosen.length)); })}>Accept {chosen.length} selected</button>}
                  {open.length > 0 && (
                    <button type="button" className={`${base.btn} ${base.btnPrimary}`} disabled={busy} onBlur={() => setAll(a => (a === "going" ? a : ""))}
                      onClick={() => { if (all !== "sure") return setAll("sure"); setSaid(""); setAll("going"); job.mutate(() => accept({ all: true }).finally(() => setAll("")), { onSuccess: () => setSaid(accepted(open.length)) }); }}>
                      {all === "going" ? "Accepting…" : all === "sure" ? `Press again to accept ${plural(open.length, "state")}` : "Accept all"}
                    </button>
                  )}
                  {running ? <a className={base.btn} href="#/infra/code">Code is being written</a>
                    : writable.length > 0 && <button type="button" className={`${base.btn} ${open.length ? "" : base.btnPrimary}`} disabled={write.isPending || job.isPending} onClick={() => write.mutate(writable.map(s => s.id))}>Write the code for {plural(writable.length, "state")}</button>}
                </span>}
              </>
            )}
          </div>
        </div>
        {/* Only the resource opened from the list is known to be in that state; one reached by a link may not be. */}
        {view.openId && (
          <Inspector key={view.openId} id={view.openId} now={view.now} onOpen={view.onOpen} onClose={view.onClose} onCheckPath={view.onCheckPath} onCanvas={view.onCanvas}
            extra={view.openId === from.resource && (home || from.state in BUCKETS) && (
              <>
                <p className={base.hint}>Now in {home?.name ?? BUCKETS[from.state as Bucket]}</p>
                {operator && !locked && from.movable && !home?.accepted && <MoveTo states={states} from={from.state} what="this resource" busy={busy} onMove={(to, n) => act(() => move({ resource_ids: [view.openId!] }, to, n), () => { setSaid(`Moved 1 resource to ${n ?? states.find(s => s.id === to)?.name ?? BUCKETS[to as Bucket]}.`); view.onClose(); })} />}
                {refusal}
              </>
            )} />
        )}
        {/* Hidden, not removed, while a resource is open: the search, ticks and focus come back. */}
        {shown && (
          <div style={{ display: view.openId ? "none" : "contents" }}>
            <Panel key={shown} id={shown} split={{ ...split, states }} locked={locked} busy={busy} hidden={!!view.openId} refusal={!view.openId && !atMerge && refusal} act={act} say={setSaid} onReset={forget} onClose={closeState}
              // Before the refetch, which would ask for the removed state's members.
              onGone={() => { client.removeQueries({ queryKey: ["infra", "split", "members", shown] }); setPanel(null); }}
              onOpen={(resource, movable) => { setFrom({ state: shown, resource, movable }); view.onOpen(resource); }} />
          </div>
        )}
      </div>
    </>
  );
}

export default function SplitView(view: ViewProps) {
  const client = useQueryClient();
  const q = useSplit();
  const code = useOverview().data?.code;
  const operator = useCan("infra", "operator");
  const start = useMutation({ mutationFn: propose, onSettled: () => client.invalidateQueries({ queryKey: ["infra", "split"] }) });
  const split = q.data;
  const scanned = view.accounts.some(a => a.provider === "aws" && a.updated_at) || !!split?.scan_read_at;
  const again = (label: string) => operator && <button type="button" className={`${base.btn} ${base.btnPrimary}`} disabled={start.isPending} onClick={() => start.mutate()}>{label}</button>;
  const ready = split?.status === "ready" || split?.status === "out_of_date";
  // The pressed button goes away while the split runs; the progress takes the focus.
  const progress = useRef<HTMLElement>(null);
  useEffect(() => { if (split?.status === "running" && document.activeElement === document.body) progress.current?.focus(); }, [split?.status]);
  const percent = split?.progress?.total ? Math.round((split.progress.done / split.progress.total) * 100) : null;

  return (
    <>
      <div className={shared.head}>
        <h2>How the code will be split</h2>
        {ready && split.scan_read_at && <span className={base.hint} role="status">From the scan read {ago(split.scan_read_at, view.now)}</span>}
      </div>
      {q.isPending && <Skeleton what="the split" lines={8} />}
      {q.isError && <Failed error={q.error} kept={!!split} retry={() => void q.refetch()} />}
      {start.isError && <p className={base.alert} data-tone="bad" role="alert"><span>{failure(start.error)}</span></p>}
      {split?.status === "none" && (
        <section className={`${base.island} ${base.empty}`}>
          {!scanned ? (
            <>
              <h2>Scan first</h2>
              <p>The split is made from what a scan found, and no AWS account has been scanned yet. Only AWS can be split for now.</p>
              <a className={base.btn} href="#/infra/scan">Open the scan</a>
            </>
          ) : code && code.total > 0 && code.not_yet === 0 ? (
            <>
              <h2>Nothing to split</h2>
              <p>Nothing is left to write as code: {num(code.cloud_made)} made by the cloud, {num(code.elsewhere)} owned elsewhere, {num(code.in_code + code.exceptions + code.needs_you)} already handled.</p>
            </>
          ) : (
            <>
              <h2>Split into states</h2>
              <p>{code?.not_yet ? `${num(code.not_yet)} resources can be coded. ` : ""}OmniKrux proposes one state per service and environment, with shared things in a foundation. You review it before any code is written, and nothing changes in the cloud.</p>
              {again("Split into states")}
            </>
          )}
        </section>
      )}
      {split?.status === "running" && (
        <section ref={progress} tabIndex={-1} className={`${base.island} ${styles.running}`} role="status">
          <p><span className={base.spin} aria-hidden="true" /> {split.progress?.step ?? "Working out the split"}{split.progress && split.progress.total > 1 ? `, ${num(split.progress.done)} of ${num(split.progress.total)} done` : ""}</p>
          {percent !== null && <div className={shared.prog} role="progressbar" aria-label="Split progress" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}><b style={{ width: `${percent}%` }} /></div>}
          <p className={base.hint}>You can leave this page, it goes on.</p>
        </section>
      )}
      {split?.status === "failed" && (
        <p className={base.alert} data-tone="bad" role="alert"><span><b>The split could not be made.</b> {split.error?.message}</span>{again("Propose again")}</p>
      )}
      {split?.status === "out_of_date" && (
        <p className={base.alert} data-tone="warn" role="status"><span><b>Out of date, propose again.</b> What can go into a state has changed since this was proposed, so it cannot be changed or accepted. Accepted states and your own changes stay.</span>{again("Propose again")}</p>
      )}
      {ready && <Review key={split.made_at} split={split} view={view} />}
    </>
  );
}
