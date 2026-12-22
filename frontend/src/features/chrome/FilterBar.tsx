import type { Cluster, ColumnSpec } from "../../api/types";
import { chipLabel, filterUiFor, type ColumnFilter } from "../territories/columnFilters";
import { ProviderBadge, knownProvider } from "../territories/ProviderBadge";
import { ColumnFilterMenu } from "../territories/ColumnFilterMenu";
import type { Territory } from "../territories/model";
import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from "react";
import type { ChipDef, FilterCounts, Filters } from "../territories/model";
import { capsOf, pageKey, pressed } from "./shortcuts";
import k from "./key.module.css";
import s from "./FilterBar.module.css";

const PLACEHOLDER = "Filter by name, label or image";

/** The namespace chip's list: every namespace in the rows on screen, plus all of them. */
function NamespacePicker({
  value,
  namespaces,
  counts,
  onPick,
}: {
  value: string | null;
  namespaces: string[];
  /** Rows per namespace, shown beside each name. */
  counts?: Record<string, number>;
  onPick: (ns: string | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [query, setQuery] = useState("");
  // Focus moves into the list only once the arrow keys are used; opening leaves it in the search field.
  const [nav, setNav] = useState(false);
  const searchRef = useRef<HTMLInputElement>(null);
  const chipRef = useRef<HTMLButtonElement>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const optionRefs = useRef<(HTMLLIElement | null)[]>([]);
  const id = useId();
  // The current choice stays listed even when no row on screen is in it any more.
  const all: string[] = value !== null && !namespaces.includes(value) ? [value, ...namespaces] : namespaces;
  const q = query.trim().toLowerCase();
  const options: (string | null)[] = [null, ...all.filter((n) => n.toLowerCase().includes(q))];

  const show = () => {
    setQuery("");
    setNav(false);
    setActive(0);
    setOpen(true);
  };
  const close = (refocus: boolean) => {
    setOpen(false);
    if (refocus) chipRef.current?.focus();
  };
  const pick = (ns: string | null) => {
    close(true);
    if (ns !== value) onPick(ns);
  };

  // Focus follows the active option while the list is open.
  useEffect(() => {
    if (!open) return;
    if (nav) optionRefs.current[active]?.focus();
    else searchRef.current?.focus();
  }, [open, active, nav]);

  // A click anywhere else closes the list.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!boxRef.current?.contains(e.target as Node)) close(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  const onListKey = (e: KeyboardEvent<HTMLUListElement>) => {
    const last = options.length - 1;
    const typing = e.target === searchRef.current;
    if (typing && (e.key === "Home" || e.key === "End" || e.key === " ")) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") setNav(true);
    if (typing && e.key === "ArrowDown" && !nav) {
      e.preventDefault();
      setActive(Math.min(last, 1));
      return;
    }
    const moves: Record<string, number> = {
      ArrowDown: Math.min(last, active + 1),
      ArrowUp: Math.max(0, active - 1),
      Home: 0,
      End: last,
    };
    if (e.key in moves) {
      e.preventDefault();
      setActive(moves[e.key]);
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      if (active < options.length) pick(options[active]);
    } else if (e.key === "Escape" || e.key === "Tab") {
      if (e.key === "Escape") e.preventDefault();
      close(e.key === "Escape");
    }
  };

  return (
    <div ref={boxRef} className={s.pick}>
      <button
        ref={chipRef}
        type="button"
        className={`${s.fchip}${value !== null ? ` ${s.on}` : ""}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? `${id}-list` : undefined}
        onClick={() => (open ? close(false) : show())}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" && !open) {
            e.preventDefault();
            show();
          }
        }}
      >
        Namespace: {value ?? "all"}
        <i className={s.caret} aria-hidden="true" />
      </button>
      {open && (
        <ul id={`${id}-list`} role="listbox" aria-label="Namespace" className={s.menu} onKeyDown={onListKey}>
          <li role="presentation" className={s.nsSearch}>
            <input
              ref={searchRef}
              type="text"
              aria-label="Find a namespace"
              placeholder="Find a namespace"
              autoComplete="off"
              spellCheck={false}
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setNav(false);
                setActive(1);
              }}
            />
          </li>
          {options.map((ns, i) => (
            <li
              key={ns ?? ""}
              ref={(el) => {
                optionRefs.current[i] = el;
              }}
              role="option"
              aria-selected={ns === value}
              tabIndex={i === active ? 0 : -1}
              className={`${s.option}${ns === null ? ` ${s.allNs}` : ""}`}
              onMouseEnter={() => setActive(i)}
              onClick={() => pick(ns)}
            >
              {ns ?? "All namespaces"}
              {ns !== null && counts?.[ns] !== undefined && <span className={s.nsCount}>{counts[ns]}</span>}
            </li>
          ))}
          {options.length === 1 && <li className={s.none} role="presentation">{namespaces.length === 0 ? "No namespaces in the rows on screen" : "No namespace matches"}</li>}
        </ul>
      )}
    </div>
  );
}

interface ClusterScopeProps {
  clusters: Cluster[];
  scope: string[] | null;
  onScope: (scope: string[] | null) => void;
}

function ClusterScope({ clusters, scope, onScope }: ClusterScopeProps) {
  const control = useRef<HTMLButtonElement>(null);
  const restoreFocus = useRef(false);
  useLayoutEffect(() => {
    if (!restoreFocus.current) return;
    restoreFocus.current = false;
    control.current?.focus();
  }, [scope]);
  const changeScope = (next: string[] | null) => {
    if (scope?.length === 1 || next?.length === 1) restoreFocus.current = true;
    onScope(next);
  };

  const singleId = scope?.length === 1 ? scope[0] : clusters.length === 1 ? clusters[0].id : undefined;
  if (singleId !== undefined) {
    const cluster = clusters.find(c => c.id === singleId);
    return <>
      <span className={s.scope}>
        {cluster && <ProviderBadge provider={knownProvider(cluster.provider)} />}
        {cluster?.name ?? singleId}
      </span>
      {clusters.length > 1 && <button
        ref={control}
        type="button"
        className={s.fchip}
        onClick={() => changeScope(null)}
      >Show all clusters</button>}
    </>;
  }
  return clusters.length > 1 ? <ClusterPicker clusters={clusters} scope={scope} onScope={changeScope} button={control} /> : null;
}

function ClusterPicker({ clusters, scope, onScope, button }: ClusterScopeProps & { button: RefObject<HTMLButtonElement | null> }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  const label = scope === null ? "All clusters" : `${scope.length} clusters`;
  return <div className={s.pick} ref={box} onBlur={e => { if (open && e.relatedTarget instanceof Node && !e.currentTarget.contains(e.relatedTarget)) setOpen(false); }} onKeyDown={e => { if (e.key === "Escape" && open) { e.stopPropagation(); setOpen(false); button.current?.focus(); } }}>
    <button ref={button} type="button" aria-label="Clusters" aria-expanded={open} className={`${s.fchip}${scope !== null ? ` ${s.on}` : ""}`} onClick={() => setOpen(!open)}>{label}<i className={s.caret} aria-hidden="true" /></button>
    {open && <div className={s.menu} role="group" aria-label="Cluster scope">
      <button type="button" className={s.addOption} onClick={() => { onScope(null); setOpen(false); button.current?.focus(); }}>All clusters</button>
      {clusters.map(c => <label className={s.option} key={c.id}><input type="checkbox" checked={scope === null || scope.includes(c.id)} onChange={e => { const next = scope === null ? (e.target.checked ? [c.id] : clusters.filter(x => x.id !== c.id).map(x => x.id)) : e.target.checked ? [...scope, c.id] : scope.filter(id => id !== c.id); onScope(next.length === 0 || next.length === clusters.length ? null : next); }} /><ProviderBadge provider={knownProvider(c.provider)} />{c.name}</label>)}
    </div>}
  </div>;
}

export function FilterBar({
  value,
  onChange,
  chips,
  counts,
  namespaces, namespaceCounts, columns = [], pickSource = [], clusters, scope = null, onScope, paneActive = true, action,
}: {
  value: Filters;
  onChange: (f: Filters) => void;
  /** The kind's status chips (`chipsFor`); none for a kind without a status. */
  chips: ChipDef[];
  counts: FilterCounts;
  /** Namespaces to pick from; null for a kind without namespaces (no chip). */
  namespaces: string[] | null;
  namespaceCounts?: Record<string, number>;
  columns?: ColumnSpec[];
  pickSource?: Territory[];
  clusters?: Cluster[];
  scope?: string[] | null;
  onScope?: (scope: string[] | null) => void;
  paneActive?: boolean;
  /** What the list offers beside its filters. */
  action?: ReactNode;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [menu, setMenu] = useState<"add" | { column: string } | null>(null);
  const adding = menu === "add";
  const openColumn = typeof menu === "object" ? menu?.column : undefined;
  const filterMenu = useRef<HTMLDivElement>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const menuTrigger = useRef<HTMLElement | null>(null);
  const closeColumn = () => { setMenu(null); menuTrigger.current?.focus(); };
  const updateColumn = (key: string, f: ColumnFilter | null) => onChange({ ...value, columns: [...value.columns.filter(x => x.key !== key), ...(f ? [f] : [])] });

  useEffect(() => {
    if (menu === null) return;
    const outside = (e: PointerEvent) => {
      if (e.target instanceof Node && !filterMenu.current?.contains(e.target)) setMenu(null);
    };
    document.addEventListener("pointerdown", outside, true);
    return () => document.removeEventListener("pointerdown", outside, true);
  }, [menu]);

  useEffect(() => {
    if (!paneActive) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (!pressed("filter", e) || !pageKey(e)) return;
      e.preventDefault();
      inputRef.current?.focus();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [paneActive]);

  const onInputKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== "Escape") return;
    e.preventDefault();
    if (value.text !== "") onChange({ ...value, text: "" });
    e.currentTarget.blur();
  };

  const chip = (status: Filters["status"], label: string, icon?: ChipDef["icon"]) => (
    <button
      key={status}
      type="button"
      className={`${s.fchip}${value.status === status ? ` ${s.on}` : ""}`}
      aria-pressed={value.status === status}
      onClick={() => onChange({ ...value, status })}
    >
      {icon && <i className={s[icon]} aria-hidden="true" />}
      {label}
    </button>
  );

  return (
    <div className={s.filters} role="group" aria-label="Filter rows" data-page-keys>
      {clusters && onScope && <ClusterScope clusters={clusters} scope={scope} onScope={onScope} />}
      {chips.length > 0 && chip("all", "All")}
      {/* No number until a cluster has reported one: never a made-up 0. */}
      {chips.map((c) => chip(c.status, counts[c.status] === undefined ? c.label : `${c.label} ${counts[c.status]}`, c.icon))}
      {namespaces !== null && (
        <NamespacePicker value={value.namespace} namespaces={namespaces} counts={namespaceCounts} onPick={(namespace) => onChange({ ...value, namespace })} />
      )}
      {value.columns.map(f => {
        const col = columns.find(c => c.key === f.key);
        if (!col) return null;
        const label = chipLabel(f, col);
        const editing = openColumn === f.key;
        return <div className={s.pick} key={f.key} ref={editing ? filterMenu : undefined}>
          <span className={`${s.fchip} ${s.on}`}>
            <button type="button" className={s.chipButton} aria-expanded={editing} onClick={e => {
              menuTrigger.current = e.currentTarget;
              setMenu(editing ? null : { column: f.key });
            }}>{label}</button>
            <button type="button" className={s.chipButton} aria-label={`Remove filter ${label}`} onClick={() => {
              if (editing) setMenu(null);
              updateColumn(f.key, null);
            }}>×</button>
          </span>
          {editing && <ColumnFilterMenu col={col} filter={f} source={pickSource} onApply={next => updateColumn(f.key, next)} onClose={closeColumn} />}
        </div>;
      })}
      {value.columns.length >= 2 && <button type="button" className={s.fchip} onClick={() => onChange({...value, columns: []})}>Clear all</button>}
      {columns.some(c => filterUiFor(c)) && <div className={s.pick}
        ref={adding || (openColumn && !value.columns.some(f => f.key === openColumn)) ? filterMenu : undefined}
        onKeyDown={e => {
          if (!adding || e.key !== "Escape") return;
          e.preventDefault();
          e.stopPropagation();
          setMenu(null);
          addButton.current?.focus();
        }}>
        <button ref={addButton} type="button" className={s.fchip} aria-expanded={adding} onClick={() => setMenu(adding ? null : "add")}>Add filter</button>
        {adding && <div className={s.menu}>{columns.filter(c => filterUiFor(c)).map(c => (
          <button type="button" className={s.addOption} key={c.key} onClick={() => {
            menuTrigger.current = addButton.current;
            setMenu({ column: c.key });
          }}>{c.label}</button>
        ))}</div>}
        {openColumn && !value.columns.some(f => f.key === openColumn) && (() => {
          const col = columns.find(c => c.key === openColumn);
          return col && <ColumnFilterMenu col={col} source={pickSource} onApply={f => updateColumn(col.key, f)} onClose={closeColumn} />;
        })()}
      </div>}
      <label className={s.search}>
        <span className={k.k} aria-hidden="true">{capsOf("filter")[0]}</span>
        <input
          ref={inputRef}
          type="text"
          className={s.input}
          placeholder={PLACEHOLDER}
          aria-label={PLACEHOLDER}
          aria-keyshortcuts="/"
          maxLength={500}
          spellCheck={false}
          autoComplete="off"
          value={value.text}
          onChange={(e) => onChange({ ...value, text: e.target.value })}
          onKeyDown={onInputKey}
        />
      </label>
      {action}
    </div>
  );
}
