import { registerDialogRoot } from "../chrome/dialogLifecycle";
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { Cluster, KindInfo, ResourceRow } from "../../api/types";
import { rowActions, type RowAction } from "../actions/tools";
import { useStartAction } from "../actions/useActions";
import { capsOf, pressed } from "../chrome/shortcuts";
import { usePinnedKinds } from "../settings/pinnedKinds";
import { MENU } from "../settings/menu";
import { useInstalled } from "../shell/installedApps";
import { settingsHash } from "../../route";
import { rowTitle } from "../territories/model";
import { ProviderBadge } from "../territories/ProviderBadge";
import { useSignedIn } from "../../api/session";
import { postJson, failure } from "../../api/http";
import { useAcrossSearch } from "./acrossSearch";
import { TASK_EXAMPLE, TASK_WORDS, loadWhen, readTask, type WhenReader } from "./quickTask";
import { KIND_GROUPS, MAX_RESULTS, buildCommands, rankCommands, type Command, type CommandGroup, type Place } from "./commands";
import k from "../chrome/key.module.css";
import s from "./CommandPalette.module.css";

import type { PaletteMode } from "./usePaletteKeys";

/** The selected row the palette offers actions on, with the cluster it's on. */
export interface PaletteSelection {
  row: ResourceRow;
  kind: KindInfo;
  cluster: Cluster;
}

/** A leading ":" narrows any palette to kinds. */
function splitQuery(query: string): { kindsOnly: boolean; q: string } {
  const m = /^\s*:/.exec(query);
  return m ? { kindsOnly: true, q: query.slice(m[0].length) } : { kindsOnly: false, q: query };
}

const NO_KINDS: readonly KindInfo[] = [];

/**
 * Why the list is empty, in plain words: the kinds are still loading, they couldn't be loaded (and
 * why), or nothing matches. A short-name hint only once kinds could have matched.
 */
function Empty({ kindsOnly, query, loading, error, slow }: { kindsOnly: boolean; query: string; loading: boolean; error: string | null; slow: string[] }) {
  const still = slow.length > 0 ? ` Still reading ${slow.join(", ")}.` : "";
  if (kindsOnly) {
    if (error !== null) return <p className={s.empty} role="alert">{`Can't load the list of kinds: ${error}`}</p>;
    if (loading) return <p className={s.empty} role="status">Loading the list of kinds…</p>;
    return (
      <p className={s.empty} role="status">
        {query === "" ? "None of your clusters serves a kind OmniKrux can list." : `No kind your clusters serve matches “${query}”.${still}`}
      </p>
    );
  }
  if (error !== null) {
    return <p className={s.empty} role="alert">{`Nothing matches “${query}”. Kinds aren't listed: can't load the list of kinds: ${error}`}</p>;
  }
  if (loading) return <p className={s.empty} role="status">{`Nothing matches “${query}” yet: the list of kinds is still loading.`}</p>;
  return <p className={s.empty} role="status">{`Nothing matches “${query}”. Try a kind's short name, like deploy or svc.${still}`}</p>;
}

/** A long path keeps its start and its end: the middle is cut, so it stays on one line. */
export function midCut(text: string, max = 48): string {
  if (text.length <= max) return text;
  const keep = max - 1;
  return `${text.slice(0, Math.ceil(keep / 2))}…${text.slice(text.length - Math.floor(keep / 2))}`;
}

/** Consecutive group headings preserve command ranking and pinned order across kind groups. */
function inGroups(ranked: Command[]): [CommandGroup, Command[]][] {
  const groups: [CommandGroup, Command[]][] = [];
  for (const c of ranked) {
    const last = groups.at(-1);
    if (last?.[0] === c.group) last[1].push(c);
    else groups.push([c.group, [c]]);
  }
  return groups;
}

/**
 * The command palette: a centred box with one field. It lists every served kind (Flux and other
 * custom resources in their own groups), the views, and the selected row's actions. It never
 * changes anything itself: an action opens the same form or review its key opens. ↑ and ↓ choose,
 * Enter runs, Esc closes and gives focus back.
 */
export function CommandPalette({
  mode,
  kinds,
  kindsError = null,
  slowClusters = [],
  selection,
  onKind,
  onRowAction,
  onAudit, onSettings, onNewTab, onCloseTab,
  onForwards,
  onNewYaml,
  places, pageOk, taskOk = false,
  placesOnly = false,
  onClose,
  onFocusLost,
}: {
  mode: PaletteMode;
  /** Every served kind; undefined until GET /api/kinds has answered. */
  kinds: readonly KindInfo[] | undefined;
  /** Why the kinds couldn't be loaded, in plain words; null while they load or once they have. */
  kindsError?: string | null;
  /** Names of clusters still answering "which kinds do you serve"; their kinds join the list when ready. */
  slowClusters?: string[];
  selection: PaletteSelection | null;
  onKind: (key: string) => void;
  onRowAction: (action: RowAction) => void;
  onAudit?: () => void;
  onSettings?: () => void; onNewTab?: () => void; onCloseTab?: () => void;
  onForwards?: () => void;
  onNewYaml?: () => void;
  places?: readonly Place[];
  /** Which Settings pages are listed for this person and install. */
  pageOk?: (tab: string) => boolean;
  /** Calendar is installed and the person may change it: `task …` adds a task. */
  taskOk?: boolean;
  /** Outside Kubernetes: apps, clusters and views only, no kinds. */
  placesOnly?: boolean;
  onClose: () => void;
  /**
   * On close, when the element that had focus has gone (a kind jump replaced the rows) or nothing
   * had it: put focus somewhere sensible instead of leaving it on the page's body.
   */
  onFocusLost?: () => void;
}) {
  const { pinned } = usePinnedKinds();
  const base = useId();
  const kube = useInstalled().has("kubernetes");
  const dialogRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const canChange = useStartAction() !== null;
  const me = useSignedIn();
  const [when, setWhen] = useState<WhenReader | null>(null);
  const [noReader, setNoReader] = useState(false); // the date reader did not load
  const [wholeFor, setWholeFor] = useState<string | null>(null); // Tab: keep every word as the title
  const [saved, setSaved] = useState<{ id: string } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const saving = useRef(false);

  const commands = useMemo(() => {
    const selected = selection && {
      row: selection.row,
      kind: selection.kind,
      clusterName: selection.cluster.name,
      actions: rowActions(selection.kind.key, selection.kind.verbs, selection.row, {
        change: canChange,
        logs: true,
        shell: true,
        workloadLogs: true,
      }),
    };
    return buildCommands({ pinned, kinds: kinds ?? NO_KINDS, onKind, selected, onRowAction, onAudit, onSettings, onNewTab, onCloseTab, onForwards, onNewYaml, places: [...(places ?? []), ...MENU.flatMap(([, pages]) => pages).filter(([tab]) => pageOk?.(tab)).map(([tab, name]) => ({ id: `settings:${tab}`, group: "Settings", label: `Settings: ${name}`, keywords: [name, "settings"], run: () => { location.hash = settingsHash(tab); } }))] });
  }, [pinned, kinds, selection, canChange, onKind, onRowAction, onAudit, onSettings, onNewTab, onCloseTab, onForwards, onNewYaml, places, pageOk]);

  const split = splitQuery(query);
  const kindsOnly = mode === "kinds" || split.kindsOnly;
  const taskWords = taskOk && !kindsOnly && TASK_WORDS.test(query);
  useEffect(() => { if (taskWords && !when) loadWhen().then(setWhen, () => setNoReader(true)); }, [taskWords, when]);
  const quick = useMemo(() => taskWords && (when || noReader) ? readTask(query, new Date(), when, wholeFor === query) : null, [taskWords, when, noReader, query, wholeFor]);
  const quickCommand = useMemo<Command[]>(() => quick ? [{ id: "quick:task", group: "Create", keywords: [], label: `Add task: ${quick.title}, ${quick.label}`, run: () => {
    if (saving.current) return; // Enter pressed twice saves one task
    saving.current = true;
    setProblem(null);
    postJson<{ id: string }>("/api/calendar/tasks", { title: quick.title, due_date: quick.due, label: null, notes: "", steps: [], ...(me?.kind === "user" && me.method !== "break_glass" && { owner_id: me.id }) })
      .then((t) => { setSaved({ id: t.id }); setQuery((now) => (now === query ? "" : now)); }, (e) => setProblem(`The task was not saved: ${failure(e)}`))
      .finally(() => { saving.current = false; });
  } }] : [], [quick, me, query]);
  const pool = useMemo(() => (kindsOnly ? commands.filter((c) => KIND_GROUPS.has(c.group)) : commands), [kindsOnly, commands]);
  const ranked = useMemo(() => rankCommands(split.q, pool), [split.q, pool]);
  // What the other apps found is already matched by them; it follows the palette's own matches.
  const across = useAcrossSearch(split.q, !kindsOnly && !taskWords);
  const sections = useMemo(() => inGroups([...quickCommand, ...ranked, ...across.commands]), [quickCommand, ranked, across.commands]);
  const ordered = useMemo(() => sections.flatMap(([, cmds]) => cmds), [sections]);
  const at = ordered.length === 0 ? -1 : Math.min(active, ordered.length - 1);
  const suggestion = kindsOnly && split.q.trim() ? ordered[at] : undefined;
  const optionId = (i: number) => `${base}-o${i}`;

  // Focus the field on open; give focus back to where it was on close, or, when that has gone,
  // wherever the page says (the kind you jumped to).
  const changedView = useRef(false);
  const focusLost = useRef(onFocusLost);
  focusLost.current = onFocusLost;
  useEffect(() => {
    const release = registerDialogRoot(dialogRef.current!);
    const back = document.activeElement;
    inputRef.current?.focus();
    return () => {
      // Opened from the page itself (<body>, or the workspace <main> a page load focuses):
      // the page's own fallback picks the target, as for any lost focus.
      const fromPage = back === document.body || (back instanceof HTMLElement && back.tagName === "MAIN");
      if (!changedView.current && back instanceof HTMLElement && !fromPage && back.isConnected) back.focus();
      else focusLost.current?.();
      release();
    };
  }, []);

  // Keep the chosen option in view as the arrows move it.
  useEffect(() => {
    if (at >= 0) document.getElementById(optionId(at))?.scrollIntoView?.({ block: "nearest" });
  });

  const run = (c: Command | undefined) => {
    if (!c) return;
    if (c.id === "quick:task") { c.run(); return; } // stays open: the words stay if saving fails
    changedView.current = c.id.startsWith("view:") || c.id.startsWith("kind:");
    onClose();
    c.run();
  };

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    // Keys typed here never reach the table or the page's shortcuts.
    e.stopPropagation();
    if (e.key === "Escape" || pressed("palette", e)) {
      e.preventDefault();
      onClose();
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (ordered.length > 0) setActive((at + (e.key === "ArrowDown" ? 1 : ordered.length - 1)) % ordered.length);
    } else if (e.key === "Enter") {
      if (e.nativeEvent.isComposing) return; // Enter confirms an IME composition, it is not "run"
      e.preventDefault();
      if ((saved && query === "") || (taskWords && !quick)) return; // a task was just added, or its date reader is not here yet
      run(ordered[at]);
    } else if (e.key === "Tab") {
      e.preventDefault();
      if (quick && !e.shiftKey) setWholeFor(query);
      else if (suggestion && !e.shiftKey && !e.nativeEvent.isComposing) {
        const ambiguous = pool.some(c => c.id !== suggestion.id && c.label.toLowerCase() === suggestion.label.toLowerCase());
        const completed = (ambiguous ? suggestion.hint ?? suggestion.label : suggestion.label).toLowerCase();
        setQuery(split.kindsOnly ? `:${completed}` : completed);
        setActive(0);
      }
    }
  };

  const title = mode === "kinds" ? "Jump to a kind" : "Commands";
  const emptyWords = placesOnly ? `Nothing matches “${split.q.trim()}”. Try a name, a subject or a setting.` : null;
  const total = pool.length;
  const capped = split.q.trim() === "" && !kindsOnly && total > MAX_RESULTS;
  let index = 0;

  return (
    <div className={`okx-scrim ${s.backdrop}`} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      {/* A click anywhere but the field keeps focus in the field, so the keys (Esc) keep working. */}
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={s.box}
        onKeyDown={onKey}
        onMouseDown={(e) => e.target !== inputRef.current && e.preventDefault()}
      >
        <div className={s.field}>
          {/* A typed leading colon is already in the field, so only kind mode shows it here. */}
          <span className={s.prompt} data-kinds={mode === "kinds" || undefined} aria-hidden="true">
            {mode === "kinds" ? ":" : "›"}
          </span>
          <input
            ref={inputRef}
            className={s.input}
            role="combobox"
            aria-expanded="true"
            aria-controls={`${base}-list`}
            aria-autocomplete="list"
            aria-activedescendant={at >= 0 ? optionId(at) : undefined}
            aria-label={mode === "kinds" ? "Kind" : placesOnly ? "Command or place" : "Command, kind or view"}
            placeholder={mode === "kinds" ? "deploy, svc, cm, a custom resource…" : placesOnly ? `Search apps, ${kube ? "clusters, " : ""}people, mail, events, findings, settings` : "A kind, an app, a cluster, or what to do with the selected row"}
            spellCheck={false}
            autoComplete="off"
            value={query}
            onChange={(e) => {
              setSaved(null); setProblem(null); setWholeFor(null);
              setQuery(e.target.value);
              setActive(0);
            }}
          />
          <span className={k.k} aria-hidden="true">Esc</span>
        </div>
        <div id={`${base}-list`} role="listbox" aria-label={title} className={s.list}>
          {sections.map(([group, cmds], sectionIndex) => {
            const head = `${base}-g-${sectionIndex}`;
            return (
              <div key={`${group}-${sectionIndex}`} role="group" aria-labelledby={head} className={s.group}>
                <div id={head} className={s.groupTitle}>
                  {group}
                  {group === "Actions" && selection && (
                    <span className={s.where}>
                      on
                      <ProviderBadge provider={selection.cluster.provider} />
                      <span className={s.path} title={[selection.cluster.name, selection.row.namespace, rowTitle(selection.row)].filter(Boolean).join(" / ")}>
                        {midCut([selection.cluster.name, selection.row.namespace, rowTitle(selection.row)].filter(Boolean).join(" / "))}
                      </span>
                    </span>
                  )}
                </div>
                {cmds.map((c) => {
                  const i = index++;
                  return (
                    <div
                      key={c.id}
                      id={optionId(i)}
                      role="option"
                      aria-selected={i === at}
                      aria-labelledby={`${optionId(i)}-l`}
                      className={s.option}
                      onMouseMove={() => i !== at && setActive(i)}
                      onClick={() => run(c)}
                    >
                      <span id={`${optionId(i)}-l`} className={s.label} data-part="label">{c.label}</span>
                      {c.hint && <span className={s.hint}>{c.hint}</span>}
                      {c.keys && c.keys.length > 0 && (
                        <span className={s.keys} aria-hidden="true">
                          {c.keys.map((key) => <span key={key} className={k.k}>{key}</span>)}
                        </span>
                      )}
                    </div>
                  );
                })}
              </div>
            );
          })}
          {noReader && taskWords && <p className={s.empty} role="alert">The date reader did not load, so the task is saved without a date. Close the search box and try again to add one.</p>}
          {problem && <p className={`${s.empty} ${s.bad}`} role="alert">{problem}</p>}
          {saved && <p className={s.empty} role="status">Task added. <a href={`#/calendar/task/${encodeURIComponent(saved.id)}`} onClick={onClose}>Open it</a></p>}
          {!saved && query === "" && taskOk && <p className={s.empty}>{`Add a task: ${TASK_EXAMPLE}`}</p>}
          {across.reading && <p className={s.empty}>Asking the other apps…</p>}
          {(across.missed.length > 0 || across.partly.length > 0) && (
            <p className={s.empty} role="status">
              {[across.missed.length > 0 && `Not read: ${across.missed.join(", ")}.`, across.partly.length > 0 && `Partly read: ${across.partly.join(", ")}.`].filter(Boolean).join(" ")}
            </p>
          )}
          {ordered.length === 0 && (emptyWords ? !across.reading && <p className={s.empty} role="status">{emptyWords}</p>
            : <Empty kindsOnly={kindsOnly} query={split.q.trim()} loading={kinds === undefined} error={kindsError} slow={slowClusters} />)}
        </div>
        <div className={s.foot}>
          <span><span className={k.k}>↑</span><span className={k.k}>↓</span> choose</span>
          <span><span className={k.k}>Enter</span> {kindsOnly ? "jump" : "run"}</span>
          {suggestion && <span><span className={k.k}>Tab</span> complete</span>}
          {quick && <span><span className={k.k}>Tab</span> keep the words, no date</span>}
          {mode === "all" && !kindsOnly && !placesOnly && <span><span className={k.k}>{capsOf("kinds")[0]}</span> kinds only</span>}
          {capped && <span className={s.more}>{`Showing ${MAX_RESULTS} of ${total}. Type to narrow.`}</span>}
        </div>
      </div>
    </div>
  );
}
