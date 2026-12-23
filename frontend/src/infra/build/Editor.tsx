import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { useCanChange } from "../roles";
import { useCan } from "../../api/useCan";
import { useQueryClient } from "@tanstack/react-query";
import { failure, getJson, HttpError } from "../../api/http";
import { useNow } from "../../hooks/useNow";
import { ago, type Account } from "../api";
import { chooseDrift, countsText, goneText, patchEnvironment, removeEnvironment, saveDefinitions, startPlan, useDrift, useEnvironment, useEnvironmentCost, useHistory, type Definition, type DefType, type Drift, type Environment, type Saved } from "./api";
import BuildCanvas, { DRAG_TYPE } from "./BuildCanvas";
import Form from "./Form";
import Graph from "./Graph";
import { CostHead } from "./Cost";
import PlanView from "./PlanView";
import Pushed from "../places/Pushed";
import WhereItLives from "../places/WhereItLives";
import FinalSnapshots from "./Snapshots";
import { CopyButton } from "../../features/inspector/CopyButton";
import History, { historyItemId } from "./History";
import { blank, changedLines, connect, nextKey, remove, rename, show, singular, topField, typeOf, typesFor } from "./model";
import { StatusBadge } from "./Environments";
import { plural } from "../discovery/parts";
import { useSplit } from "../discovery/split";
import CodeSpace from "../code/CodeSpace";
import type { Code } from "../code/api";
import { setMode, useMode } from "../code/mode";

const CopyPanel = lazy(() => import("./Replicate").then(m => ({ default: m.CopyPanel })));
const SaveTemplate = lazy(() => import("./SaveTemplate"));
const RebuildPanel = lazy(() => import("./Replicate").then(m => ({ default: m.RebuildPanel })));
import shared from "../Infra.module.css";
import styles from "./Build.module.css";

function CodeDrawer({ code, before, saving, written }: { code: Record<string, string> | null; before: Record<string, string>; saving: boolean; written?: boolean }) {
  const files = Object.keys(code ?? {});
  const [chosen, setChosen] = useState("main.tf");
  const file = files.includes(chosen) ? chosen : files[0];
  const text = file ? code![file] : "";
  const marks = file ? changedLines(before[file] ?? "", text) : [];
  // Every file, and removed lines count too: emptying the diagram is not "0 lines changed".
  // memo: the diff is quadratic and typing in the panel renders this often
  const changed = useMemo(() => [...new Set([...Object.keys(before), ...Object.keys(code ?? {})])].reduce((sum, f) => {
    const was = before[f] ?? "", is = code?.[f] ?? "";
    return sum + (was === is ? 0 : Math.max(changedLines(was, is).filter(Boolean).length, changedLines(is, was).filter(Boolean).length));
  }, 0), [before, code]);
  return (
    <section className={`${shared.island} ${styles.drawer}`} aria-label="Generated OpenTofu code">
      <div className={styles.drawerHead}>
        <b>OpenTofu</b>
        {files.map(f => <button key={f} type="button" className={styles.file} aria-pressed={f === file} onClick={() => setChosen(f)}>{f}</button>)}
        <span className={shared.push} role="status">{written ? "" : saving ? "Saving…" : code ? `${changed} ${changed === 1 ? "line" : "lines"} changed since you opened this` : ""}</span>
        {file && <CopyButton text={text} label="Copy this file" className={`${shared.btn} ${shared.btnSm}`} />}
        <button type="button" className={`${shared.btn} ${shared.btnSm}`} onClick={() => setMode("code")}>Open in Code mode</button>
      </div>
      {file
        ? <pre className={styles.code} tabIndex={0}>{text.split("\n").map((line, i) => <span key={i} data-changed={marks[i] || undefined}>{line || " "}</span>)}</pre>
        : <p className={`${shared.hint} ${styles.pad}`}>OmniKrux writes the code here as you add resources.</p>}
    </section>
  );
}

const RESOURCE_STATUS: Record<string, string> = { in_code: "In code", needs_you: "Needs you", not_yet: "Not in code yet" };
/** Who ran a check, as the start of a sentence. */
const checkedBy = (actor: string | undefined) => (actor === "local" ? "Your check" : actor && actor !== "Automatic" ? `A check by ${actor}` : "The automatic check");

type Values = Record<string, unknown>;
const isMap = (v: unknown): v is Values => !!v && typeof v === "object" && !Array.isArray(v);
/** One row per value that differs: a whole tag map as JSON hides the one tag that changed. */
function driftRows(d: Drift): [string, unknown, unknown][] {
  const name = d.field.replace(/^(core|extras)\./, "");
  const a = d.definition, b = d.live;
  // A list such as firewall rules: only the entries one side has and the other has not, in words.
  if (Array.isArray(a) && Array.isArray(b) && [...a, ...b].every(isMap)) {
    const only = (from: Values[], other: Values[]) => {
      const seen = other.map(v => JSON.stringify(v));
      return from.filter(v => !seen.includes(JSON.stringify(v))).map(v => Object.values(v).join(" ")).join(", ");
    };
    return [[name, only(a, b), only(b, a)]];
  }
  if(!(isMap(a) && (isMap(b) || b === null)) && !(isMap(b) && a === null)) return [[name, a, b]];
  const was: Values = a ?? {}, is: Values = (b ?? {}) as Values;
  return Object.keys({ ...was, ...is }).filter(k => JSON.stringify(was[k]) !== JSON.stringify(is[k])).map(k => [`${name} ${k}`, was[k] ?? null, is[k] ?? null]);
}

/** An environment whose code came from the cloud: what it holds and what was written, read only. */
function Written({ env, onResource }: { env: Environment; onResource(id: string): void }) {
  const viewer = useCan("infra", "viewer");
  return (
    <>
      <section className={`${shared.island} ${styles.written}`} aria-label="Resources in code">
        <p>This environment's code was written from the cloud. Open a resource to change a field, or use Code mode to edit the files.</p>
        {!!env.gone && <p role="status">Out of date: {goneText(env.gone)}. Check against the cloud to plan again.</p>}
        {!!env.needs_you && <p>{viewer ? <a href="#/infra/code">{plural(env.needs_you, "resource")} {env.needs_you === 1 ? "needs" : "need"} you</a> : `${plural(env.needs_you, "resource")} ${env.needs_you === 1 ? "needs" : "need"} you`}</p>}
        <div className={styles.writtenTable}>
          <table className={shared.table}>
            <thead><tr><th scope="col">Name</th><th scope="col">Type</th><th scope="col">Address</th><th scope="col">Status</th></tr></thead>
            <tbody>
              {env.resources?.map(r => (
                <tr key={r.id}>
                  <td><button type="button" className={shared.link} onClick={() => onResource(r.id)}>{r.name}</button></td><td>{singular(r.type)}</td><td><code>{r.address}</code></td>
                  <td>{r.status === "exceptions" ? `Exception: ${r.exception_reason}` : RESOURCE_STATUS[r.status] ?? r.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <CodeDrawer code={env.code ?? null} before={env.code ?? {}} saving={false} written />
    </>
  );
}

function DriftList({ drift, busy, onChoose }: { drift: Drift[]; busy: boolean; onChoose(key: string, choice: "keep" | "revert"): void }) {
  return (
    <>
      <h2>Changed outside OmniKrux</h2>
      {[...new Set(drift.map(d => d.key))].map(key => {
        const rows = drift.filter(d => d.key === key);
        const missing = rows.some(d => d.missing);
        return (
          <div key={key} className={styles.drift} role="group" aria-label={`Drift of ${key}`}>
            <b>{key}</b>
            {missing
              ? <p className={shared.hint}>Missing in the cloud: the last scan did not find it. Putting it back creates it again.</p>
              : (
                <table className={shared.table}>
                  <thead><tr><th>Field</th><th>Written here</th><th>Live</th></tr></thead>
                  <tbody>{rows.flatMap(driftRows).map(([field, written, live]) => <tr key={field}><td>{field}</td><td>{show(written)}</td><td>{show(live)}</td></tr>)}</tbody>
                </table>
              )}
            <div className={styles.buttons}>
              {!missing && <button type="button" className={`${shared.btn} ${shared.btnSm}`} disabled={busy} onClick={() => onChoose(key, "keep")}>Accept into code</button>}
              <button type="button" className={`${shared.btn} ${shared.btnSm}`} disabled={busy} onClick={() => onChoose(key, "revert")}>Put it back</button>
            </div>
          </div>
        );
      })}
    </>
  );
}

function Workspace({ env, plan, first, returned, account, accounts, siblings, onEnv, onRun, onOpenCheck, onResource }: { env: Environment; plan?: string | null; first: boolean; returned: RefObject<boolean>; account: Account | undefined; accounts: Account[]; siblings: Environment[]; onEnv(e: Environment, reload?: boolean): void; onRun(): void; onOpenCheck(id: string): Promise<void>; onResource(id: string): void }) {
  const client = useQueryClient();
  const code = useMode() === "code";
  const can = useCanChange(env);
  const viewer = useCan("infra", "viewer");
  const wholeApp = useCan("infra", "operator"); // a copy is a new environment, which belongs to the whole app
  const [defs, setDefs] = useState(env.definitions);
  const [selected, setSelected] = useState<string | null>(null);
  // The form is remounted when another block is picked, not when this one is renamed, so focus stays.
  const [formId, setFormId] = useState(0);
  const select = (k: string | null) => { if (k !== selected) setFormId(n => n + 1); setSelected(k); };
  const [driftOpen, setDriftOpen] = useState(false);
  const [view, setView] = useState<"main" | "graph" | "place">("main");
  const [saved, setSaved] = useState<Saved | null>(null);
  const [pending, setPending] = useState(0);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [acting, setActing] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [forgetting, setForgetting] = useState(false);
  const [replica, setReplica] = useState<"copy" | "rebuild" | "template" | null>(null);
  // Arriving on a run that is waiting, applying or ready opens the plan. "Back to canvas" must stay on the canvas.
  const [planId, setPlanId] = useState<string | null>(() => plan ?? (first && ["plan_waiting", "planning", "waiting_delete", "applying", "approval"].includes(env.status) ? env.plan_id : null));
  // A plan the user opened takes the focus; one that was already there when the page loaded does not.
  const [asked, setAsked] = useState(false);
  const openPlan = (id: string) => { if (conflicted.current) { setNote(CHANGED); return; } setAsked(true); setPlanId(id); }; // a plan view would rebuild the page on Back and drop the refused work
  const lastPlan = useRef<HTMLButtonElement>(null);
  const reviewButton = useRef<HTMLButtonElement>(null);
  // Back from a plan the page is rebuilt, so the button that led there is focused here.
  useEffect(() => {
    if (!returned.current) return;
    returned.current = false;
    (lastPlan.current ?? reviewButton.current)?.focus();
  }, [returned]);
  const [opened] = useState(() => env.definitions);
  const baseline = useRef<Record<string, string> | null>(env.status === "new" ? {} : null);
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const unsent = useRef<Definition[] | null>(null);
  const latest = useRef(env.definitions);
  const inFlight = useRef(0);
  // The stamp of the saved list this one grew from. It moves only with an answered save, never with a page refresh: that would hide a conflict.
  const stamp = useRef(env.version);
  const conflicted = useRef(false);
  const [conflict, setConflict] = useState<{ theirs: Environment | null } | null>(null);
  const [arm, setArm] = useState<"load" | "mine" | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const drift = useDrift(env.id, env.last_apply_at !== null);
  const now = useNow(30_000);
  const from = useSplit().data?.states.find(s => s.environment_id === env.id);
  // An apply cannot be stopped, and what it works from must not change under it.
  const applying = env.status === "applying";

  const readTheirs = () => getJson<Environment>(`/api/infra/environments/${encodeURIComponent(env.id)}`).then(
    theirs => { if (conflicted.current) setConflict({ theirs }); },
    err => { if (conflicted.current) setNote(failure(err)); }, // the buttons stay: pressing one reads again
  );

  /** Sends what is unsent, one write at a time, so an older list can never land after a newer one. */
  const flush = useCallback(() => {
    clearTimeout(timer.current);
    const list = unsent.current;
    if (!list || conflicted.current) return queue.current; // after a refused save nothing is sent until the person chooses
    unsent.current = null;
    setPending(n => n + 1);
    inFlight.current++;
    queue.current = queue.current.then(() => (conflicted.current ? Promise.reject(new HttpError(409, CHANGED, "changed")) : saveDefinitions(env.id, list, stamp.current))).then(
      // A changed list cancels a ready plan on the server: ask again which plan still matters.
      r => { stamp.current = r.version; baseline.current ??= r.code; setSaved(r); setSaveError(null); onRun(); return r; },
      // Only the newest list is ever sent again: a failed older one must not overwrite a newer one.
      err => {
        if (list === latest.current) unsent.current = list;
        if (err instanceof HttpError && err.code === "changed") {
          conflicted.current = true;
          setConflict(c => c ?? { theirs: null });
          // What is stored now, so Load and Save mine both know what they replace.
          void readTheirs();
        } else if (list === latest.current) setSaveError(failure(err));
        return null;
      },
    ).finally(() => { inFlight.current--; setPending(n => n - 1); });
    return queue.current;
  }, [env.id]);
  // The code of an opened environment is read, never saved: looking must change nothing.
  const [onOpen, setOnOpen] = useState<Record<string, string> | null>(null);
  useEffect(() => {
    if (!env.definitions.length) return;
    let on = true;
    void getJson<Code>(`/api/infra/environments/${encodeURIComponent(env.id)}/code`).then(r => {
      if (!on) return;
      const read = Object.fromEntries(r.files.map(f => [f.name, f.text]));
      baseline.current ??= read;
      setOnOpen(read);
    }, () => undefined);
    return () => { on = false; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  // Leaving the page must not lose the last keystrokes.
  useEffect(() => () => { void flush(); }, [flush]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (unsent.current || inFlight.current || conflicted.current) e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);

  const edit = (next: Definition[]) => {
    // While a plan or a drift choice is being sent, what is on screen must stay what was sent.
    if (!can || acting || applying) return;
    setNote(null);
    setRemoved([]); // an undo must not take later edits with it
    latest.current = next;
    setDefs(next);
    onEnv({ ...env, definitions: next });
    unsent.current = next;
    clearTimeout(timer.current);
    timer.current = setTimeout(() => void flush(), 500);
  };
  const add = (type: DefType, onKey: string | null) => {
    const t = typesFor(account!.provider).find(x => x.id === type);
    if (!t) return;
    const key = nextKey(defs, t.slug, env.service);
    const def: Definition = { key, type, provider: account!.provider, account_id: account!.id, region: env.region, core: blank(t.fields), extras: {}, links: [], adopted_from: null };
    const next = [...defs, def];
    edit((onKey && connect(next, key, onKey)) || next);
    select(key);
    setDriftOpen(false);
    if (!onKey) setFocusNew(key); // from the palette: the new block's first field takes the focus
  };
  const [focusNew, setFocusNew] = useState<string | null>(null);
  useEffect(() => {
    if (!focusNew || selected !== focusNew) return;
    document.querySelector<HTMLElement>('section[aria-label="Settings"] input, section[aria-label="Settings"] select')?.focus();
    setFocusNew(null);
  }, [focusNew, selected]);
  /** The lists as they were before each delete, newest last. */
  const [removed, setRemoved] = useState<{ key: string; before: Definition[] }[]>([]);
  const drop = (key: string) => {
    if (!can || acting || applying) return;
    edit(remove(defs, key));
    setRemoved([...removed, { key, before: defs }]);
    if (selected === key) select(null);
  };
  const last = removed.at(-1);
  const undo = () => {
    if (!last || acting || applying) return;
    edit(last.before);
    setRemoved(removed.slice(0, -1));
    select(last.key);
  };
  const canUndo = !!last && !planId && view === "main" && !code;
  useEffect(() => {
    if (!canUndo) return;
    const key = (e: KeyboardEvent) => {
      // A text box keeps its own Ctrl+Z.
      if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.key.toLowerCase() !== "z" || (e.target as Element).closest?.("input, textarea, select, [contenteditable]")) return;
      e.preventDefault();
      undo();
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  });

  const act = (fn: () => Promise<void>) => { setActing(true); setNote(null); fn().catch(err => setNote(failure(err))).finally(() => setActing(false)); };
  const review = () => act(async () => {
    if (conflicted.current) throw new Error(CHANGED);
    await flush();
    const r = await queue.current as Saved | null | undefined;
    if (unsent.current) throw new Error("The last change is not saved yet, so there is nothing safe to plan.");
    const found = r?.problems ?? problems;
    if (found.length) { const p = found[0]; select(p.key); setDriftOpen(false); throw new Error(p.key ? FIX_FIRST : p.message); }
    openPlan((await startPlan(env.id)).id);
  });
  const chooseDriftFor = (key: string, choice: "keep" | "revert") => act(async () => {
    if (conflicted.current) throw new Error(CHANGED);
    await flush();
    if (unsent.current) throw new Error("The last change is not saved yet. Save it first, then choose.");
    const r = await chooseDrift(env.id, key, choice);
    void client.invalidateQueries({ queryKey: ["infra", "drift", env.id] });
    void client.invalidateQueries({ queryKey: ["infra", "environment", env.id, "history"] });
    if (r.plan) { onEnv(r.environment); openPlan(r.plan.id); }
    else onEnv(r.environment, true);
  });
  const theirs = conflict?.theirs;
  /** Blocks that are not the same on screen and in what the other save stored. */
  const differ = theirs ? new Set([...defs, ...theirs.definitions].map(d => d.key)).size - [...defs].filter(d => JSON.stringify(theirs.definitions.find(t => t.key === d.key)) === JSON.stringify(d)).length : 0;
  const loadSaved = () => {
    if (!theirs) { void readTheirs(); return; }
    if (arm !== "load") { setArm("load"); return; }
    unsent.current = null;
    clearTimeout(timer.current);
    onEnv(theirs, true); // the page is built again from what is stored
  };
  const saveMine = () => {
    if (!theirs) { void readTheirs(); return; }
    if (arm !== "mine") { setArm("mine"); return; }
    stamp.current = theirs.version; // only now, after the yes
    conflicted.current = false;
    setConflict(null);
    setArm(null);
    unsent.current = latest.current;
    void flush();
  };
  const back = () => { returned.current = true; setPlanId(null); if (!conflicted.current) onEnv(env, true); };

  // Until the first save answers, what came with the environment holds for the list as it was opened.
  const problems = saved?.problems ?? (defs === opened ? env.problems ?? [] : []);
  const def = defs.find(d => d.key === selected);
  // The "fix the marked fields" note goes as soon as nothing is marked any more.
  useEffect(() => { if (problems.length === 0) setNote(n => (n === FIX_FIRST ? null : n)); }, [problems.length]);
  // A reason that holds for several blocks is said once, above them.
  const lost = !account && (defs.length > 0 || !!env.from_cloud);
  const reasons = new Map<string, Map<string, Set<string>>>();
  for (const p of problems) {
    if (!p.key) continue;
    const blocks = reasons.get(p.message) ?? new Map<string, Set<string>>();
    reasons.set(p.message, blocks);
    const name = topField(p.field);
    const label = name === "key" ? "Name" : typeOf(defs.find(d => d.key === p.key)?.type ?? "")?.fields.find(f => f.name === name)?.label;
    const fields = blocks.get(p.key) ?? new Set<string>();
    blocks.set(p.key, label ? fields.add(label) : fields);
  }
  const drifted = drift.data?.items ?? [];
  const driftCount = new Set(drifted.map(d => d.key)).size;
  const check = env.drift;
  const missing = [...new Set(drifted.filter(d => d.missing).map(d => d.key))];
  // A newer scan that disagrees outranks an older check that found nothing.
  // A scan older than the last apply says nothing about what is there now.
  const scanned = drift.data?.checked_at;
  const unscanned = !!env.last_apply_at && !!scanned && scanned < env.last_apply_at;
  const agreed = check?.status === "in_sync" && !(env.last_apply_at && check.checked_at < env.last_apply_at) && driftCount === 0 && !(drift.data?.checked_at && drift.data.checked_at > check.checked_at);
  const removeHint = env.stop_managing ? "OmniKrux forgets the code, the state and the answers of this environment. Every cloud resource stays untouched."
    : env.from_cloud ? "OmniKrux forgets the code and its history. Every resource stays in the cloud." : "Its history goes with it.";
  const cost = useEnvironmentCost(env.id).data?.cost;
  const openCheck = check && <button type="button" className={`${shared.btn} ${shared.btnSm}`} onClick={() => void onOpenCheck(check.history_id)}>Open the check</button>;

  return (
    <>
      <section className={`${shared.island} ${styles.envbar}`} aria-label="Environment">
        <span className={styles.crumb}><a href="#/infra/build">Services</a> / {env.service}</span>
        <nav className={styles.seg} aria-label={`Environments of ${env.service}`}>
          {siblings.map(s => <a key={s.id} href={`#/infra/build/${encodeURIComponent(s.id)}`} aria-current={s.id === env.id ? "page" : undefined} onClick={e => { if (conflicted.current && !window.confirm("Your last change is not saved. Leave anyway?")) e.preventDefault(); }}>{s.name}</a>)}
        </nav>
        {!planId && (
          <span className={styles.seg} role="group" aria-label="View">
            <button type="button" aria-pressed={view === "main"} onClick={() => setView("main")}>{code || env.from_cloud ? "Resources" : "Design"}</button>
            <button type="button" aria-pressed={view === "graph"} onClick={() => setView("graph")}>Graph</button>
            <button type="button" aria-pressed={view === "place"} onClick={() => setView("place")}>Where it lives</button>
          </span>
        )}
        <StatusBadge status={env.status} unchecked={check?.status === "failed"} />
        {driftCount > 0 && !planId && !code && <button type="button" className={`${shared.btn} ${shared.btnSm}`} aria-pressed={driftOpen} onClick={() => { setView("main"); setDriftOpen(o => view !== "main" || !o); }}>Drift {driftCount}</button>}
        <label className={styles.protect}>
          <input type="checkbox" title="A plan that destroys something asks for the name of the state first." checked={env.protected} disabled={acting || !can} onChange={e => act(async () => onEnv({ ...env, ...(await patchEnvironment(env.id, { protected: e.target.checked })) }))} />
          Protected
        </label>
        <span className={shared.push} />
        {can && (env.removable || env.stop_managing) && !applying && !planId && (
          <>
            {removing && <span id="okx-remove-hint" className={shared.hint} role="status">{removeHint}</span>}
            <button type="button" className={`${shared.btn} ${removing ? styles.armed : shared.btnGhost}`} disabled={acting} aria-describedby={removing ? "okx-remove-hint" : undefined}
              onBlur={() => setRemoving(false)} onKeyDown={e => { if (e.key === "Escape") setRemoving(false); }}
              onClick={() => (removing ? act(async () => { await removeEnvironment(env.id); location.hash = "#/infra/build"; }) : setRemoving(true))}>
              {removing ? (env.stop_managing ? "Press again to stop managing" : "Press again to remove") : env.stop_managing ? "Stop managing" : "Remove environment"}
            </button>
          </>
        )}
        {!planId && !applying && wholeApp && <button type="button" className={shared.btn} onClick={() => setReplica("copy")}>Copy</button>}
        {!planId && !applying && wholeApp && <button type="button" className={shared.btn} onClick={() => setReplica("template")}>Save as template</button>}
        {!planId && env.plan_id && <button ref={lastPlan} type="button" className={shared.btn} onClick={() => openPlan(env.plan_id!)}>Last plan</button>}
        {!can && viewer && <span className={shared.hint}>Read only: changing this environment needs the Operator role.</span>}
        {can && !planId && !env.from_cloud && !from && defs.length === 0 && !env.last_apply_at && account && <span className={shared.hint}>Add a resource to plan.</span>}
        {can && !planId && <button ref={reviewButton} type="button" className={`${shared.btn} ${shared.btnPrimary}`} disabled={acting || applying || lost || (!env.from_cloud && defs.length === 0 && !env.last_apply_at)} onClick={review}>{env.from_cloud ? "Check against the cloud" : "Review plan"}</button>}
      </section>
      {!planId && !!env.vanished?.length && !env.from_cloud && (
        <p className={`${shared.alert} ${styles.gone}`} data-tone="warn" role="status">
          <span><b>{env.all_vanished ? "Everything it made is gone from the cloud." : `${plural(env.vanished.length, "resource")} of it ${env.vanished.length === 1 ? "is" : "are"} gone from the cloud.`}</b> Rebuild plans to create {env.all_vanished ? "them" : "what is missing"} again{env.all_vanished ? ", or remove the state to forget this environment" : ""}.</span>
          <button type="button" className={`${shared.btn} ${shared.btnSm}`} disabled={acting || applying || !can} onClick={() => setReplica("rebuild")}>Rebuild</button>
          {env.all_vanished && <button type="button" className={`${shared.btn} ${shared.btnSm} ${forgetting ? styles.armed : shared.btnGhost}`} disabled={acting} onBlur={() => setForgetting(false)}
            onClick={() => (forgetting ? act(async () => { await removeEnvironment(env.id); location.hash = "#/infra/build"; }) : setForgetting(true))}>{forgetting ? "Press again to remove the state" : "Remove the state"}</button>}
        </p>
      )}
      {replica && <Suspense fallback={null}>{replica === "template" ? <SaveTemplate env={env} onClose={() => setReplica(null)} /> : replica === "copy" ? <CopyPanel env={env} accounts={accounts} onClose={() => setReplica(null)} /> : <RebuildPanel env={env} accounts={accounts} onClose={() => setReplica(null)} />}</Suspense>}
      {!planId && cost && <p className={styles.envCost}><CostHead cost={cost} /></p>}
      {note && <p className={`${shared.alert} ${styles.note}`} data-tone="bad" role="alert">{note}</p>}
      {conflict && (
        <p className={shared.alert} data-tone="bad" role="alert">
          <span><b>Not saved.</b> {CHANGED}</span>
          <button type="button" className={`${shared.btn} ${arm === "load" ? styles.armed : ""}`} onBlur={() => setArm(null)} onClick={loadSaved}>
            {arm === "load" ? `Press again: ${plural(differ, "block")} differ, yours will be dropped` : "Load the saved version"}
          </button>
          <button type="button" className={`${shared.btn} ${arm === "mine" ? styles.armed : ""}`} onBlur={() => setArm(null)} onClick={saveMine}>
            {arm === "mine" ? "Press again: this replaces what the other person saved" : "Save mine over it"}
          </button>
        </p>
      )}
      {saveError && <p className={shared.alert} data-tone="bad" role="alert"><span><b>Not saved.</b> {saveError}</span><button type="button" className={shared.btn} onClick={() => void flush()}>Try again</button></p>}
      {!planId && lost && <p className={shared.alert} data-tone="warn"><span>The cloud login of this environment is not available, so {env.from_cloud ? "it cannot be checked against the cloud" : "its blocks cannot be planned"}. <a href="#/settings/cloud-accounts">Add the login in Settings</a></span></p>}
      {!planId && !lost && [...reasons].filter(([, blocks]) => blocks.size > 1).map(([message, blocks]) => (
        <div key={message} className={shared.alert} data-tone="warn">
          <span>{blocks.size} blocks need attention: {message}</span>
          <div className={styles.buttons}>
            {[...blocks].map(([key, fields]) => <button key={key} type="button" className={`${shared.btn} ${shared.btnSm}`} onClick={() => { setView("main"); select(key); setDriftOpen(false); }}>{key}{fields.size > 0 && `: ${[...fields].join(", ")}`}</button>)}
          </div>
        </div>
      ))}
      {!planId && applying && <p className={shared.alert} data-tone="warn" role="status">An apply is running. It cannot be cancelled. Plan again when it ends.</p>}
      {!planId && from && !env.from_cloud && defs.length === 0 && (
        <p className={shared.alert}><span>{plural(from.count, "resource")} came from Split into this environment. They exist in the cloud already, so do not add them again here. {viewer && <a href="#/infra/code">Write their code</a>}</span></p>
      )}
      {!planId && check?.status === "drifted" && check.counts && check.found_at && (
        <p className={shared.alert} data-tone="warn"><span><b>Drifted.</b> {checkedBy(check.actor)} found the cloud no longer matches the code {ago(check.found_at, now)}: {countsText(check.counts).toLowerCase()}. {can && `${env.from_cloud ? "Check against the cloud" : "Review plan"} shows how to put it back. `}<a href={`#/infra/drift?environment=${encodeURIComponent(env.id)}`}>Review the drift</a></span>{openCheck}</p>
      )}
      {!planId && check?.status === "failed" && (
        <p className={shared.alert} data-tone="warn"><span><b>Could not check</b> against the cloud {ago(check.checked_at, now)}. {check.message}</span>{openCheck}</p>
      )}
      {!planId && check && agreed && <p className={shared.hint}>{check.actor === "local" ? "Your check" : check.actor && check.actor !== "Automatic" ? `Checked by ${check.actor}` : "Checked automatically"} {ago(check.checked_at, now)}: the cloud matches the code.</p>}
      {!planId && scanned && <p className={shared.hint}>{unscanned ? `Applied ${ago(env.last_apply_at!, now)}, not yet checked by a scan.` : `Checked against the last scan, ${ago(scanned, now)}.`}{defs.some(d => d.type === "bucket") ? " Bucket access, versioning and encryption are only checked by Review plan." : ""}</p>}
      {drift.isError && <p className={shared.alert} data-tone="warn"><span>Drift could not be checked. {failure(drift.error)}</span></p>}

      {!planId && <Pushed envId={env.id} onReview={openPlan} />}

      {planId
        ? <PlanView env={{ ...env, definitions: defs }} planId={planId} focus={asked} onBack={back} onPlan={openPlan} onRun={onRun} onChanged={e => { setRemoved([]); setDefs(e.definitions); onEnv(e); }} />
        : view === "graph" ? <Graph envId={env.id} onOpen={onResource} />
        : view === "place" ? <WhereItLives env={env} account={account} />
        : code ? <CodeSpace key={env.id} env={env} />
        : env.from_cloud ? <Written env={env} onResource={onResource} /> : (
          <>
            {last && (
              <p className={`${shared.island} ${styles.toast}`} role="status">
                <span>Removed <b>{last.key}</b></span>
                <button type="button" className={`${shared.btn} ${shared.btnSm}`} disabled={acting || applying} onClick={undo}>Undo</button>
              </p>
            )}
            <div className={styles.mid}>
              <section className={`${shared.island} ${styles.palette}`} aria-label="Add a resource">
                {typesFor(account?.provider).map(t => (
                  <button key={t.id} type="button" draggable={!!account && !applying && can} disabled={!account || applying || !can} onDragStart={e => e.dataTransfer.setData(DRAG_TYPE, t.id)} onClick={() => add(t.id, null)}>{t.label}</button>
                ))}
              </section>
              <section className={`${shared.island} ${styles.cv}`} aria-label="Diagram">
                <p className={styles.legend}><span>Drag one block onto another to connect them. Delete removes the selected one.</span></p>
                <BuildCanvas defs={defs} selected={selected} missing={missing} bad={problems.filter(p => !(lost && p.field === "account_id")).flatMap(p => p.key ?? [])} onSelect={k => { select(k); if (k) setDriftOpen(false); }} onDrop={add}
                  onConnect={(a, b) => { const next = connect(defs, a, b); if (next) edit(next); else setNote("Those two cannot be connected."); }} onDelete={drop} />
              </section>
              <section className={`${shared.island} ${styles.form}`} aria-label="Settings">
                {driftOpen && drifted.length > 0 ? <DriftList drift={drifted} busy={acting || applying || !can} onChoose={chooseDriftFor} />
                  : def ? <fieldset className={styles.locked} disabled={applying || !can}><Form key={formId} def={def} defs={defs} before={opened.find(d => d.key === def.key)} env={env} problems={problems}
                      onChange={d => edit(defs.map(x => (x.key === d.key ? d : x)))} onRename={to => { edit(rename(defs, def.key, to)); setSelected(to); }} onDelete={() => drop(def.key)} /></fieldset>
                  : <p className={shared.hint}>{!can ? "Select a block to read its settings." : account ? "Select a block to set it up. Nothing is sent to a cloud while you edit." : lost ? "Select a block to read its settings." : "The cloud login of this environment is not available, so nothing can be added."}</p>}
              </section>
            </div>
            <CodeDrawer code={saved?.code ?? onOpen} before={baseline.current ?? {}} saving={pending > 0} />
          </>
        )}
    </>
  );
}

const FIX_FIRST = "Fix the marked fields first.";
const CHANGED = "This environment was saved from another window or by someone else since you opened it. Your last change is not saved.";

export default function Editor({ id, plan, accounts, environments, onResource }: { id: string; plan?: string | null; accounts: Account[]; environments: Environment[]; onResource(id: string): void }) {
  const q = useEnvironment(id);
  const client = useQueryClient();
  const [revision, setRevision] = useState(0);
  const [openHistory, setOpenHistory] = useState<string | null>(null);
  const [jump, setJump] = useState<string | null>(null);
  const returned = useRef(false);
  const canKeep = useCanChange(q.data);
  const newest = useHistory(id).data?.items[0]?.id;
  const seen = useRef<string | undefined>(undefined);
  // A check or run that ended while the page is open: take its drift line, leave the definitions being edited alone.
  useEffect(() => {
    if (!newest || seen.current === newest) return;
    const first = seen.current === undefined;
    seen.current = newest;
    if (first) return;
    void getJson<Environment>(`/api/infra/environments/${encodeURIComponent(id)}`)
      .then(fresh => client.setQueryData<Environment>(["infra", "environment", id], old => old && { ...old, drift: fresh.drift }), () => undefined);
  }, [newest, id, client]);
  const set = (e: Environment) => client.setQueryData(["infra", "environment", id], e);
  const onEnv = (e: Environment, reload?: boolean) => {
    set(e);
    void client.invalidateQueries({ queryKey: ["infra", "environments"] });
    // Definitions the server rewrote (drift kept, a finished run) must replace the ones on screen.
    if (reload) void q.refetch().then(() => setRevision(r => r + 1));
  };
  if (q.isPending) return <p className={shared.hint} role="status">Loading the environment…</p>;
  if (q.isError && !q.data) return <p className={shared.alert} data-tone="bad" role="alert"><span>{failure(q.error)}</span><a href="#/infra/build">All environments</a></p>;
  const env = q.data;
  const openCheck = async (historyId: string) => {
    await client.refetchQueries({ queryKey: ["infra", "environment", id, "history"], exact: true }); // the check may be newer than the list
    setOpenHistory(historyId);
    setJump(historyId); // History scrolls to it once what it holds is there
    requestAnimationFrame(() => document.getElementById(historyItemId(historyId))?.querySelector("button")?.focus({ preventScroll: true }));
  };
  const onRun = () => {
    void client.invalidateQueries({ queryKey: ["infra", "environment", id] });
    void client.invalidateQueries({ queryKey: ["infra", "environments"] });
  };
  // The list refreshes on its own, so its rows keep the snapshot states current.
  const snapshots = environments.find(e => e.id === id)?.snapshots ?? env.snapshots ?? [];
  return (
    <>
      <Workspace key={revision} plan={revision === 0 ? plan : null} first={revision === 0} returned={returned} onRun={onRun} env={env} account={accounts.find(a => a.id === env.account_ids[0])} accounts={accounts} siblings={environments.filter(e => e.service === env.service)} onEnv={onEnv} onOpenCheck={openCheck} onResource={onResource} />
      <FinalSnapshots envId={id} rows={snapshots} canKeep={canKeep} />
      <History envId={id} open={openHistory} onOpen={setOpenHistory} jump={jump} onJumped={() => setJump(null)} />
    </>
  );
}
