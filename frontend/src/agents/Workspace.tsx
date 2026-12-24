import { useCallback, useEffect, useRef, useState, type DragEvent, type RefObject } from "react";
import type { TermFind } from "../features/shell/Terminal";
import type { AgentSession, AgentsStatus, useActions } from "./api";
import { Err, useDo } from "./common";
import { Caret, Find, Keys, Plus, Split, TextSize, Window } from "./icons";
import { useClaudeNotice } from "./ClaudeNotice";
import { setTermWin, getTermWin } from "../features/shell/terminalWin";
import { ARROW_SIDE, SPLIT_KEYS, paneKey, type PaneKey } from "./keys";
import { MAX_PANES, close, drop, fresh, focus, go, panesOf, put, resize, setRatio, show, split, toggleZoom, type Layout, type Side } from "./layout";
import { Menu } from "./Menu";
import { Panes } from "./Panes";
import { Programs } from "./Programs";
import { Session } from "./Session";
import { TAB_DRAG, Tabs, type TabInfo } from "./Tabs";
import css from "./Agents.module.css";

export const MAX_SESSIONS = 10; // the server holds the same limit
const LAYOUT = "omnikrux.agents.layout";
const SIZE = "omnikrux.agents.size";
const SIZE_MIN = 10, SIZE_MAX = 20, SIZE_DEFAULT = 13;
const UNDO_MS = 5000;
const FULL = "Ten terminals are open. End one first.";
const BASE: Record<string, string> = { shell: "Terminal", codex: "Codex", opencode: "OpenCode", "claude-code": "Claude Code" };

interface Tab { id: string; agent: string; label: string }
const loadLayout = (): Layout => {
  try {
    const o = JSON.parse(sessionStorage.getItem(LAYOUT) ?? "null") as Layout | null;
    if (o?.root && panesOf(o.root).some((p) => p.id === o.cur)) return o.zoom && o.zoom !== o.cur ? { root: o.root, cur: o.cur } : o;
  } catch { /* no layout kept: one pane */ }
  return fresh();
};
const loadSize = () => { const n = Number(localStorage.getItem(SIZE)); return n >= SIZE_MIN && n <= SIZE_MAX ? n : SIZE_DEFAULT; };
const useNarrow = () => {
  const [narrow, set] = useState(() => window.matchMedia?.("(max-width: 767px)").matches ?? false);
  useEffect(() => { const m = window.matchMedia?.("(max-width: 767px)"); if (!m) return; const f = () => set(m.matches); m.addEventListener("change", f); return () => m.removeEventListener("change", f); }, []);
  return narrow;
};

const KEYS: [string, string][] = [["Ctrl Shift Arrow", "Split to that side"], ["Alt Arrow", "Go to the pane on that side"], ["Alt Up Arrow", "Go to the tabs, when no pane is above"], ["Alt Shift Arrow", "Move the divider that way"], ["Ctrl Shift X", "Fill the area, again to put it back"], ["Ctrl Shift O", "Open as a window, or put it back"], ["Ctrl Shift K", "Close this terminal"], ["Ctrl Shift F", "Find"], ["Ctrl plus, minus, 0", "Text size"], ["Ctrl `", "Show or hide the window"], ["F2", "Rename the tab"], ["Ctrl Shift Left, Right on a tab", "Move the tab"]];
const SIDES: Side[] = ["up", "left", "right", "down"];
const GLYPH: Record<Side, string> = { up: "↑", left: "←", right: "→", down: "↓" };

/** Find in the output of the terminal shown in the current pane: an overlay, so it never changes the size of a terminal. */
function FindBar({ find, onClose }: { find: RefObject<TermFind | null>; onClose: () => void }) {
  const [text, setText] = useState("");
  const [count, setCount] = useState<[number, number] | null>(null);
  useEffect(() => {
    let off: (() => void) | undefined;
    const t = setInterval(() => { if (find.current) { off = find.current.onCount((i, n) => setCount([i, n])); clearInterval(t); } }, 100);
    return () => { clearInterval(t); off?.(); find.current?.clear(); };
  }, [find]);
  const go = (back: boolean) => { if (text) (back ? find.current?.prev(text) : find.current?.next(text)); };
  return (
    <div className={css.findBar} role="search">
      <input className="okx-input" autoFocus value={text} aria-label="Find in the terminal" placeholder="Find"
        onChange={(e) => { setText(e.target.value); if (e.target.value) find.current?.next(e.target.value); else find.current?.clear(); }}
        onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); go(e.shiftKey); } else if (e.key === "Escape") { e.stopPropagation(); onClose(); } }} />
      <span className={css.findCount} role="status">{!text ? "" : count && count[1] > 0 ? `${count[0] + 1} of ${count[1]}` : "No matches"}</span>
      <button type="button" className={css.iconBtn} aria-label="Previous match" title="Previous match (Shift Enter)" onClick={() => go(true)}>↑</button>
      <button type="button" className={css.iconBtn} aria-label="Next match" title="Next match (Enter)" onClick={() => go(false)}>↓</button>
      <button type="button" className={css.iconBtn} aria-label="Close find" title="Close (Escape)" onClick={onClose}>×</button>
    </div>
  );
}

export function Workspace({ st, act, place, onWhere }: { st: AgentsStatus; act: ReturnType<typeof useActions>; place: "page" | "window"; onWhere?: (where: "page" | "window") => void }) {
  const [layout, setLayoutState] = useState<Layout>(loadLayout);
  const setLayout = useCallback((f: (l: Layout) => Layout) => setLayoutState((l) => { const n = f(l); sessionStorage.setItem(LAYOUT, JSON.stringify(n)); return n; }), []);
  const { busy, error, run } = useDo();
  const narrow = useNarrow();
  const [size, setSize] = useState(loadSize);
  const [sheet, setSheet] = useState(false);
  const [finding, setFinding] = useState(false);
  // A session that ended by itself leaves the server's list; its tab stays, with its last output, until it is left.
  const [ended, setEnded] = useState<Tab[]>([]);
  // A session the person just ended: its tab is gone at once, the program stops after UNDO_MS unless Undo is pressed.
  const [undoing, setUndoing] = useState<Tab[]>([]);
  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>());
  const finds = useRef(new Map<string, RefObject<TermFind | null>>());
  const known = useRef(new Map<string, Tab>());
  const labelOf = (s: AgentSession) => {
    if (s.name) return s.name;
    const own = s.agent.startsWith("custom:") ? st.programs?.find((p) => `custom:${p.id}` === s.agent)?.name : undefined;
    return `${own ?? BASE[s.agent] ?? (s.agent.startsWith("custom:") ? "Program" : s.agent)}${s.number > 1 ? ` ${s.number}` : ""}`;
  };
  const liveTabs: Tab[] = [...st.sessions].sort((a, b) => a.position - b.position).map((s) => ({ id: s.id, agent: s.agent, label: labelOf(s) }));
  liveTabs.forEach((t) => known.current.set(t.id, t));
  const live = new Set(liveTabs.map((t) => t.id));
  const endedByServer = new Set(st.sessions.filter((s) => s.ended).map((s) => s.id));
  const running = st.sessions.filter((s) => !s.ended).length;
  const tabs: Tab[] = [...liveTabs, ...ended.filter((e) => !live.has(e.id))].filter((t) => !undoing.some((u) => u.id === t.id));
  const ids = tabs.map((t) => t.id);
  const panes = panesOf(layout.root), current = panes.find((p) => p.id === layout.cur) ?? panes[0];
  const root = useRef<HTMLDivElement>(null), tablist = useRef<HTMLDivElement>(null);
  const claude = useClaudeNotice();
  const full = running >= MAX_SESSIONS;
  const findRef = (id: string) => { let r = finds.current.get(id); if (!r) { r = { current: null }; finds.current.set(id, r); } return r; };

  // A session that is gone leaves its pane, and the pane with it when another is open.
  // A session just started is not in the status until the next refresh: keep it in `fresh` until it shows.
  const fresh = useRef(new Set<string>());
  useEffect(() => {
    ids.forEach((i) => fresh.current.delete(i));
    panes.forEach((p) => { if (p.s && !ids.includes(p.s) && !fresh.current.has(p.s)) setLayout((l) => drop(l, p.s!)); });
  }, [panes, ids, setLayout]);
  // One pane and nothing in it: the first terminal is shown there.
  useEffect(() => { const t = tabs.find((x) => live.has(x.id) && !endedByServer.has(x.id)); if (t && panes.length === 1 && current.s === null) setLayout((l) => show(l, t.id)); }, [tabs, panes, current.s, setLayout]);

  const choose = useCallback((id: string) => { setSheet(false); setLayout((l) => show(l, id)); }, [setLayout]);
  const start = useCallback((agent: string) => { setSheet(false); return run(() => act.start(agent)).then((id) => { if (id) { fresh.current.add(id); choose(id); } return id; }); }, [run, act, choose]);
  // Opening the terminal with nothing running starts one terminal, ready to type.
  const [starting, setStarting] = useState(false);
  const asked = useRef(false); // a ref survives the double effect of development builds
  useEffect(() => {
    if (asked.current) return;
    asked.current = true;
    if (!st.sessions.some((s) => !s.ended)) { setStarting(true); void start("shell").finally(() => setStarting(false)); }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Leaving the screen (to the window, to another page) does not cancel an end the person asked for: its timer still fires.
  const wasAt = useRef(new Map<string, { before: Layout; after: Layout }>()); // for Undo: the layout around the close
  const end = (t: Tab) => {
    setLayout((l) => { const after = drop(l, t.id); wasAt.current.set(t.id, { before: l, after }); return after; });
    if (!live.has(t.id) || endedByServer.has(t.id)) { // already ended: close its tab, and let the server forget it
      if (live.has(t.id)) void run(() => act.end(t.id));
      setEnded((e) => e.filter((x) => x.id !== t.id));
      return;
    }
    setUndoing((u) => [...u, t]);
    timers.current.set(t.id, setTimeout(() => {
      timers.current.delete(t.id);
      wasAt.current.delete(t.id); void run(() => act.end(t.id)).finally(() => { setUndoing((u) => u.filter((x) => x.id !== t.id)); setEnded((e) => e.filter((x) => x.id !== t.id)); });
    }, UNDO_MS));
  };
  const undo = (t: Tab) => { clearTimeout(timers.current.get(t.id)); timers.current.delete(t.id); setUndoing((u) => u.filter((x) => x.id !== t.id)); back(t.id); };
  // Nothing else changed the layout since: the terminal returns to its own pane, split and all. Else it comes back as a tab.
  const back = (id: string) => {
    const was = wasAt.current.get(id); wasAt.current.delete(id); setSheet(false);
    setLayout((l) => (was && JSON.stringify(l) === JSON.stringify(was.after) ? was.before : show(l, id)));
  };

  // A key that cannot do what it says tells why, for a few seconds.
  const [note, setNote] = useState("");
  const noteTimer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const say = (t: string) => { setNote(t); clearTimeout(noteTimer.current); noteTimer.current = setTimeout(() => setNote(""), 4000); };
  const doSplit = (side: Side) => {
    if (noSplit) { say(noSplit); return; }
    setLayout((l) => split(l, l.cur, side));
    void start("shell");
    setTimeout(intoTerminal, 150);
  };
  const intoTerminal = () => (root.current?.querySelector<HTMLElement>("[data-current] .xterm-helper-textarea") ?? root.current?.querySelector<HTMLElement>("[data-current] button"))?.focus();
  const toTabs = useCallback(() => {
    const tab = tablist.current?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]');
    if (!tab) return;
    tab.dataset.ring = ""; // the browser does not count Alt as keyboard use, so :focus-visible stays off
    tab.focus();
  }, []);
  const doKey = (k: PaneKey) => {
    if (k.k === "split") doSplit(k.side);
    else if (k.k === "size") setLayout((l) => resize(l, k.side));
    else if (k.k === "go") {
      const to = go(layout, k.side);
      if (to) { setLayout(() => to); setTimeout(intoTerminal, 0); }
      else if (k.side === "up") toTabs();
      else if (panes.length === 1 && k.side !== "down") { // one pane: left and right go to the previous and next program
        const t = tabs[tabs.findIndex((x) => x.id === cur) + (k.side === "right" ? 1 : -1)];
        if (t) { choose(t.id); setTimeout(intoTerminal, 150); }
      }
    } else if (k.k === "zoom") {
      if (panes.length > 1) { setLayout(toggleZoom); say(layout.zoom ? "" : "This pane fills the area. Ctrl Shift X puts the others back."); setTimeout(intoTerminal, 0); }
      else if (place === "window") setTermWin({ mode: getTermWin().mode === "full" ? "normal" : "full" });
    } else if (k.k === "window") onWhere?.(place === "page" ? "window" : "page");
    else {
      const t = tabs.find((x) => x.id === cur);
      if (t) end(t); else if (panes.length > 1) setLayout((l) => close(l, l.cur));
      setTimeout(intoTerminal, 0); // the pane that took the room, or New terminal when none is left
    }
  };
  const keys = (e: KeyboardEvent) => { const k = paneKey(e); if (k) { doKey(k); return true; } return false; }; // not memoized: Session reads it through a ref
  const sizeNow = useRef(size);
  sizeNow.current = size;
  const bigger = (step: number) => { const n = step === 0 ? SIZE_DEFAULT : Math.min(SIZE_MAX, Math.max(SIZE_MIN, sizeNow.current + step)); sizeNow.current = n; localStorage.setItem(SIZE, String(n)); setSize(n); };
  const hooks = { onKey: keys, onSize: bigger, onFind: () => setFinding(true) };

  const dropOn = (e: DragEvent, id: string) => { const s = e.dataTransfer.getData(TAB_DRAG); if (s && ids.includes(s)) { e.preventDefault(); setLayout((l) => put(l, id, s)); } };
  const view = (id: string, s: string | null, cur: boolean) => {
    const tab = tabs.find((t) => t.id === s);
    return (
      <div className={css.paneIn} onPointerDownCapture={() => setLayout((l) => focus(l, id))} onFocusCapture={() => !cur && setLayout((l) => focus(l, id))}
        onDragOver={(e) => { if (e.dataTransfer.types.includes(TAB_DRAG)) e.preventDefault(); }} onDrop={(e) => dropOn(e, id)}>
        {panes.length > 1 && !layout.zoom && <button type="button" className={css.paneX} aria-label="Close pane" title="Close pane. Its terminal stays as a tab." onClick={() => setLayout((l) => close(l, id))}>×</button>}
        {tab ? (
          <Session key={tab.id} id={tab.id} label={tab.label} size={size} current={cur} find={findRef(tab.id)} hooks={hooks} onPrograms={() => setSheet(true)}
            onEnded={() => setEnded((e) => (e.some((x) => x.id === tab.id) ? e : [...e, known.current.get(tab.id) ?? tab]))}
            onAgain={() => (tab.agent === "claude-code" ? claude.show() : void start(tab.agent.startsWith("custom:") || tab.agent === "codex" || tab.agent === "opencode" ? tab.agent : "shell"))} />
        ) : (
          <div className={css.empty} data-small={panes.length > 1 || undefined}>
            {starting && bare ? <p role="status">Starting a terminal…</p> : (<>
              <h2>{bare ? "No terminals are open" : "Nothing is shown here"}</h2>
              <p>{bare ? "Start one, or pick a program to run." : "Choose a tab, or start a terminal."}</p>
              <div className={css.row}>
                <button type="button" className="okx-btn okx-btn--primary okx-btn--sm" disabled={busy || full} title={full ? FULL : undefined} onClick={() => void start("shell")}>New terminal</button>
                <button type="button" className="okx-btn okx-btn--sm" onClick={() => setSheet(true)}>Programs</button>
              </div>
            </>)}
          </div>
        )}
      </div>
    );
  };

  const tabInfo: TabInfo[] = tabs.map((t) => ({ id: t.id, label: t.label, shown: panes.some((p) => p.s === t.id), ended: !live.has(t.id) || endedByServer.has(t.id) }));
  const noSplit = panes.length >= MAX_PANES ? "Four panes are open. Close one to split." : full ? FULL : narrow ? "Splitting needs a wider screen." : "";
  const cur = current.s, bare = !tabs.length;
  const node = narrow || layout.zoom ? current : layout.root;
  return (
    <>
    <div className={css.work} ref={root} onKeyDown={(e) => { const k = !e.defaultPrevented && paneKey(e.nativeEvent); if (k) { e.preventDefault(); doKey(k); } }}>
      <div className={css.bar}>
        <Tabs ref={tablist} tabs={tabInfo} current={cur} onChoose={choose} onEnd={(id) => { const t = tabs.find((x) => x.id === id); if (t) end(t); }}
          onRename={(id, name) => void run(() => act.rename(id, name))} onMove={(id, to) => void run(() => act.move(id, to))} onEnter={intoTerminal} />
        <span className={css.plusGroup}>
          <button type="button" className={css.iconBtn} aria-label="New terminal" title={full ? FULL : "New terminal"} disabled={busy || full} onClick={() => void start("shell")}><Plus /></button>
          <Menu label="Choose what to open" trigger={<Caret />}>{(done) => (<>
            <button type="button" role="menuitem" disabled={full} title={full ? FULL : undefined} onClick={() => { done(); void start("shell"); }}>Terminal</button>
            {st.agents.filter((p) => p.installed).map((p) => <button key={p.id} type="button" role="menuitem" disabled={full} onClick={() => { done(); void start(p.id); }}>{p.title}</button>)}
            {(st.programs ?? []).map((c) => <button key={c.id} type="button" role="menuitem" disabled={full} onClick={() => { done(); void start(`custom:${c.id}`); }}>{c.name}</button>)}
            <button type="button" role="menuitem" onClick={() => { done(); setSheet(true); }}>Programs…</button>
          </>)}</Menu>
        </span>
        <span className={css.grow} />
        <span className={css.tools}>
          {!bare && <>
          <Menu label="Split" align="right" trigger={<Split />} title={noSplit || "Split (Ctrl Shift with an arrow)"} disabled={!!noSplit || busy}>{(done) => (
            <div className={css.pad} onKeyDown={(e) => { const side = ARROW_SIDE[e.key]; if (side && !e.ctrlKey && !e.altKey) { e.preventDefault(); e.stopPropagation(); done(); doSplit(side); } }}>
              {SIDES.map((side) => <button key={side} type="button" role="menuitem" className={css.padBtn} data-side={side} aria-label={`Split ${side}`} title={`Split ${side} (${SPLIT_KEYS[side]})`} onClick={() => { done(); doSplit(side); }}>{GLYPH[side]}</button>)}
              <span className={css.padMid} aria-hidden="true" />
              <span className={css.padHint}>Or press an arrow here</span>
            </div>
          )}</Menu>
          <button type="button" className={css.iconBtn} aria-label="Find" title={cur ? "Find (Ctrl Shift F)" : "Open a terminal to search it."} disabled={!cur} aria-pressed={finding} onClick={() => setFinding(!finding)}><Find /></button>
          <Menu label="Text size" trigger={<TextSize />} align="right">{() => (
            <div className={css.sizeBox}>
              <button type="button" role="menuitem" aria-label="Smaller" disabled={size <= SIZE_MIN} onClick={() => bigger(-1)}>−</button>
              <span aria-live="polite">{size}</span>
              <button type="button" role="menuitem" aria-label="Larger" disabled={size >= SIZE_MAX} onClick={() => bigger(1)}>+</button>
              <button type="button" role="menuitem" onClick={() => bigger(0)}>Reset</button>
            </div>
          )}</Menu>
          </>}
          <Menu label="Keys" trigger={<Keys />} align="right" role="dialog">{() => (
            <dl className={css.keys} tabIndex={0}>{KEYS.map(([k, d]) => <div key={k}><dt>{k}</dt><dd>{d}</dd></div>)}</dl>
          )}</Menu>
          {onWhere && <button type="button" className={css.iconBtn} aria-label={place === "page" ? "Open as a window" : "Put it back on this page"} title={place === "page" ? "Open as a window (Ctrl Shift O)" : "Put it back on this page (Ctrl Shift O)"} onClick={() => onWhere(place === "page" ? "window" : "page")}><Window /></button>}
        </span>
      </div>
      <div className={css.panes} data-multi={!narrow && !layout.zoom && panes.length > 1 || undefined}>
        <Panes layout={layout} node={node} pane={view} onRatio={(id, r) => setLayout((l) => setRatio(l, id, r))} />
        {finding && cur && <FindBar key={cur} find={findRef(cur)} onClose={() => { setFinding(false); intoTerminal(); }} />}
        {(error || note || undoing.length > 0) && (
          <div className={css.toasts}>
            <Err text={error} />
            {note && <p className={css.toast} role="status">{note}</p>}
            {undoing.length === 1 && <p className={css.toast} role="status">{undoing[0].label} ended. <button type="button" className="okx-btn okx-btn--sm" onClick={() => undo(undoing[0])}>Undo</button></p>}
            {undoing.length > 1 && <p className={css.toast} role="status">{undoing.length} ended. <button type="button" className="okx-btn okx-btn--sm" onClick={() => [...undoing].forEach(undo)}>Undo all</button></p>}
          </div>
        )}
        {sheet && <Programs st={st} act={act} onStart={(a) => void start(a)} onOpenSession={choose} onClose={() => { setSheet(false); intoTerminal(); }} onClaude={claude.show} />}
      </div>
    </div>
    {claude.notice}
    </>
  );
}
