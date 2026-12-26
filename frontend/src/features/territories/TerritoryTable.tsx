import { onDialogOpened, onLastDialogClosed } from "../chrome/dialogLifecycle";
import { registerSelectedRowFocus } from "../chrome/tableFocus";
import { ColumnHeader } from "./ColumnHeader";
import type { ColumnFilter, SortSpec } from "./columnFilters";
import {
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type Dispatch,
  type KeyboardEvent,
  type MouseEvent,
  type SetStateAction,
} from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import type { MetricsLookup } from "../../api/useMetrics";
import type { ClusterState, KindInfo, OwnerRef, ResourceRow } from "../../api/types";
import { BulkDeleteDialog, type DeleteSelection } from "../actions/BulkDeleteDialog";
import { canDelete, KEYLESS, rowActions, TOOL_LABEL, type RowAction, type ToolId } from "../actions/tools";
import { useOperatorDenied } from "../actions/access";
import { useStartAction } from "../actions/useActions";
import { capsOf, isDeleteKey, isEditable, pageKey, pressed, rowShortcut, type ShortcutId } from "../chrome/shortcuts";
import { routesKindKeys, routesPageKeys } from "../chrome/pageKeys";
import { ContextMenu, isMenuKey, menuAnchor, type MenuAnchor, type MenuItem } from "../chrome/ContextMenu";
import { Inspector, type WorkloadLogs } from "../inspector/Inspector";
import type { ToolIntent } from "../inspector/Tools";
import { flatten, kindTitle, rowKey, type RowRef, type Selection, type Territory } from "./model";
import { gridTemplate, minTableWidth } from "./cells";
import { useColumnWidths } from "../tables/columnWidths";
import { useAssistantContext, useProposals } from "../shell/assistant";
import { ClusterBand } from "./ClusterBand";
import { ghostFor } from "./ghost";
import { ResourceRowView } from "./ResourceRowView";
import { SelectionCheckbox } from "./SelectionCheckbox";
import rv from "./ResourceRowView.module.css";
import s from "./TerritoryTable.module.css";

const BAND_HEIGHT = 52;
const ROW_HEIGHT = 36;
/** First guess for the inspector; the virtualizer measures the real height once it renders. */
const INSPECTOR_ESTIMATE = 360;
const PHONE = "(max-width: 600px)";
function usePhone() {
  const [phone, set] = useState(() => window.matchMedia?.(PHONE).matches ?? false);
  useEffect(() => {
    const m = window.matchMedia?.(PHONE);
    if (!m) return;
    const f = () => set(m.matches);
    m.addEventListener("change", f);
    return () => m.removeEventListener("change", f);
  }, []);
  return phone;
}

/** The sticky column header's height; keep in step with `.cols` in TerritoryTable.module.css. */
const HEADER_HEIGHT = 30;
const OVERSCAN = 10;
const MAX_DELETE_SELECTION = 50;
const cutOffText = (n: number, of: number) => `${n} of ${of} selected, the most one batch can hold. Filter to reach the rest.`;
const CHECKBOX_WIDTH = 28;

export interface TerritoryTableProps {
  territories: Territory[];
  initialScrollTop?: number;
  onScroll?: (top: number) => void;
  onMissingSelection?: () => void;
  /** True when the row is gone from the cluster, not just hidden by a filter. */
  isDeleted?: (clusterId: string, uid: string) => boolean;
  columnFilters?: readonly ColumnFilter[];
  sort?: SortSpec | null;
  onColumnFilter?: (key: string, f: ColumnFilter | null) => void;
  onSort?: (s: SortSpec | null) => void;
  pickSource?: Territory[];
  /** What empties the list (the filters in words) and how to undo it; absent when nothing is filtered. */
  emptyBy?: { text: string; clear: () => void };
  kind: KindInfo;
  /** The current row and whether its details are open; held by Console so other views can set it. */
  selection: Selection;
  /** Navigation identity survives the Home proof gate solely to finish owned focus work. */
  attentionFocusOwner?: RowRef;
  missingFocusOwner?: boolean;
  onSelection: Dispatch<SetStateAction<Selection>>;
  onRetry: (clusterId: string, state: ClusterState) => void;
  /** Live pods per node per cluster, for the Nodes view's Pods column. */
  podCounts?: Map<string, Map<string, number>> | null;
  /** Live CPU and memory per row (pods and nodes); null for kinds without them. */
  metrics?: MetricsLookup | null;
  /** L: the follow log on this pod; `previous`: the run before the last restart (the `p` key). */
  onOpenLogs?: (row: ResourceRow, previous?: boolean) => void;
  /** Shift+L: the pod's log in a pinned tab of its own. */
  onPinLogs?: (row: ResourceRow) => void;
  onOpenShell?: (row: ResourceRow) => void;
  onNodeShell?: (row: ResourceRow, node: string) => void;
  onOwnerLogs?: (row: ResourceRow, owner: OwnerRef) => void;
  /** Logs of every pod a workload row selects (deployments, stateful sets, daemon sets). */
  onWorkloadLogs?: WorkloadLogs;
  /**
   * An action asked for elsewhere (the command palette) on a row: run as its key would, once per
   * `seq`, if the row is still on screen.
   */
  request?: RowRequest | null;
  /**
   * Goes up by one when a link lands on the selected row: the table scrolls it (and its details)
   * into view, and focuses it unless you've moved focus outside the table meanwhile.
   */
  reveal?: number;
  expectedUid?: string;
  onOpenSplit?: (row: ResourceRow) => void;
  menuView?: unknown;
  paneActive?: boolean;
}

/** An action on a row, by its `rowKey`; `seq` tells two asks apart. */
export interface RowRequest {
  key: string;
  action: RowAction;
  seq: number;
}

function sameRef(a: RowRef | null, b: RowRef): boolean {
  return a !== null && a.clusterId === b.clusterId && a.uid === b.uid;
}

/** A cluster in one of these states hides its rows until it's live again; they're not gone. */
const NOT_LIVE: ReadonlySet<ClusterState> = new Set(["syncing", "error", "unknown"]);

/** The row menu's groups: what changes something, and (last, in red) what destroys or empties. */
const CHANGE_ACTIONS: ReadonlySet<string> = new Set(["shell", "nodeShell", "portForward", "edit", "scale", "restart", "rollback", "suspend", "resume", "run_now", "argo_refresh", "argo_sync", "flux_reconcile", "cordon", "uncordon"]);
const RED_ACTIONS: ReadonlySet<string> = new Set(["drain", "evict", "delete"]);

const ROW_MENU_LABELS: Partial<Record<RowAction, string>> = {
  details: "Details", yaml: "YAML", logs: "Logs", pinLogs: "Pin logs", previousLogs: "Previous logs",
  workloadLogs: "Logs", shell: "Shell", reveal: "Show secret keys",
};

/** Row keys that act once however long they're held (a held Enter never toggles the details on and off). */
const HELD_ONCE: ReadonlySet<ShortcutId> = new Set<ShortcutId>(["details", "logs", "previousLogs", "pinLogs", "reveal", "delete"]);

function verbsFor(kind: KindInfo, row: ResourceRow): readonly string[] {
  return kind.verbs_by_cluster?.[row.cluster_id] ?? kind.verbs;
}

/**
 * Memoized: Console passes stable props, so a change elsewhere on the page (the dock, a dialog)
 * doesn't re-render the table.
 */
export const TerritoryTable = memo(function TerritoryTable({
  territories, initialScrollTop = 0, onScroll, onMissingSelection, isDeleted,
  columnFilters = [], sort = null, onColumnFilter = () => {}, onSort = () => {}, pickSource = territories, emptyBy,
  kind: fullKind,
  selection,
  attentionFocusOwner,
  missingFocusOwner = false,
  onSelection,
  onRetry,
  podCounts = null,
  metrics = null,
  onOpenLogs,
  onPinLogs,
  onOpenShell,
  onNodeShell,
  onOwnerLogs,
  onWorkloadLogs,
  request = null,
  reveal = 0,
  expectedUid,
  onOpenSplit,
  menuView,
  paneActive = true,
}: TerritoryTableProps) {
  const { selected, open } = selection;
  // On a phone the Namespace column goes first, so Status stays in sight without a sideways scroll.
  const phone = usePhone();
  const kind = useMemo(
    () => (phone && fullKind.columns.some((c) => c.key === "status") && !columnFilters.some((f) => f.key === "namespace") && sort?.key !== "namespace" ? { ...fullKind, columns: fullKind.columns.filter((c) => c.key !== "namespace") } : fullKind),
    [phone, fullKind, columnFilters, sort],
  );
  const resizeKey = useMemo(() => JSON.stringify(menuView ?? null), [menuView]);
  const items = useMemo(() => flatten(territories, open ? selected : null), [territories, open, selected]);
  const indexByKey = useMemo(() => {
    const m = new Map<string, number>();
    items.forEach((it, i) => {
      if (it.type === "row") m.set(rowKey(it.row.cluster_id, it.row.uid), i);
    });
    return m;
  }, [items]);
  const selectedKey = selected ? rowKey(selected.clusterId, selected.uid) : null;
  const ownerKey = attentionFocusOwner ? rowKey(attentionFocusOwner.clusterId, attentionFocusOwner.uid) : selectedKey;
  const gridRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const getGuideRect = useCallback(() => scrollRef.current?.getBoundingClientRect() ?? null, []);
  const restored = useRef(false);
  /** Set when the keyboard moved the selection; the row takes focus once it has rendered. */
  const focusPending = useRef(false);
  /**
   * Set when the keyboard moved the selection; the row is scrolled into view after the items are
   * rebuilt. Not before: an open inspector moves with the selection, which shifts every index after it.
   */
  const scrollPending = useRef(false);
  /** How the pending scroll lines the row up: a link's target goes to the top, so its details show. */
  const scrollAlign = useRef<"auto" | "start">("auto");
  const revealed = useRef(reveal);
  /** A key pressed on a row that its details carry out: a change tool, the YAML tab, a workload's logs. */
  const [intent, setIntent] = useState<(ToolIntent & { key: string }) | null>(null);
  const [rowMenu, setRowMenu] = useState<{ key: string; anchor: MenuAnchor; view: unknown; kind: string } | null>(null);
  const intentDone = useCallback(() => setIntent(null), []);
  const denied = useOperatorDenied();
  const [refusal, setRefusal] = useState<string | null>(null);
  useEffect(() => setRefusal(null), [selectedKey]);
  const lastOpen = useRef<ResourceRow | undefined>(undefined);
  const rowCan = (row: ResourceRow) => ({ ...can, operator: denied(row.cluster_id, row.namespace) === null });
  const can = {
    change: useStartAction() !== null,
    logs: onOpenLogs !== undefined,
    shell: onOpenShell !== undefined,
    workloadLogs: onWorkloadLogs !== undefined,
  };
  const proposals = useProposals("kubernetes");
  const [marked, setMarked] = useState<ReadonlySet<string>>(() => new Set());
  const bulkButton = useRef<HTMLButtonElement>(null);
  const [deleteReview, setDeleteReview] = useState<DeleteSelection[] | null>(null);
  const checkAll = useRef<HTMLInputElement>(null);
  const deletableRows = useMemo(() => {
    const choices = new Map<string, DeleteSelection>();
    if (!can.change) return choices;
    for (const territory of territories) {
      if (territory.state !== "ready" || !canDelete(kind.key, kind.verbs_by_cluster?.[territory.cluster.id] ?? kind.verbs)) continue;
      for (const row of territory.rows) {
        if (!row.uid || denied(row.cluster_id, row.namespace) !== null) continue;
        const key = rowKey(row.cluster_id, row.uid);
        choices.set(key, {
          key, uid: row.uid, clusterName: territory.cluster.name,
          target: { cluster_id: row.cluster_id, kind_key: kind.key, namespace: row.namespace, name: row.name },
        });
      }
    }
    return choices;
  }, [can.change, kind, territories, denied]);
  const resyncing = useMemo(() => new Set(territories.filter(t => t.state === "syncing").map(t => t.cluster.id)), [territories]);
  const checked = useMemo(() => Array.from(deletableRows.values()).filter(choice => marked.has(choice.key)), [deletableRows, marked]);
  // Here, in the lazy chunk, so the startup bundle does not grow; `page` stays with the shell, which names the tab.
  const current = useMemo(
    () => (open && selected ? territories.flatMap(t => t.rows).find(r => r.cluster_id === selected.clusterId && r.uid === selected.uid) : undefined),
    [territories, selected, open],
  );
  if (current) lastOpen.current = current;
  useAssistantContext(!paneActive ? null : {
    app: "kubernetes",
    ref: current ? { kind: kind.key, cluster: current.cluster_id, namespace: current.namespace ?? undefined, name: current.name } : undefined,
    selection: checked.length ? checked.map(c => ({ kind: kind.key, cluster: c.target.cluster_id, namespace: c.target.namespace ?? undefined, name: c.target.name })) : undefined,
  });
  // One batch holds at most MAX_DELETE_SELECTION: "select all" takes the first rows shown and says so.
  const allChecked = checked.length > 0 && checked.length === Math.min(deletableRows.size, MAX_DELETE_SELECTION);
  const partial = checked.length > 0 && !allChecked;
  const cutOff = allChecked && deletableRows.size > MAX_DELETE_SELECTION;
  const atLimit = checked.length >= MAX_DELETE_SELECTION;
  const showCheckboxes = deletableRows.size > 0;
  const endPadding = 16;
  useLayoutEffect(() => {
    setMarked(old => {
      // A cluster that is resyncing hides its rows for a moment: its marks wait for the new snapshot.
      const current = [...old].filter(key => deletableRows.has(key) || resyncing.has(key.slice(0, key.lastIndexOf("/"))));
      return current.length === old.size ? old : new Set(current);
    });
  }, [deletableRows, resyncing]);
  useLayoutEffect(() => {
    if (checkAll.current) checkAll.current.indeterminate = partial;
  }, [partial, showCheckboxes]);

  const anchor = useRef<string | null>(null);
  const toggleMarked = (key: string, range = false) => {
    const from = anchor.current;
    if (marked.has(key) || (marked.size < MAX_DELETE_SELECTION && deletableRows.has(key))) anchor.current = key;
    setMarked(old => {
      const next = new Set(old);
      // Shift: every deletable row between the last box toggled and this one, up to the batch limit.
      if (range && from !== null && from !== key && !old.has(key)) {
        const order = [...deletableRows.keys()];
        const [a, b] = [order.indexOf(from), order.indexOf(key)];
        if (a >= 0 && b >= 0) {
          for (const k of order.slice(Math.min(a, b), Math.max(a, b) + 1)) {
            if (next.size >= MAX_DELETE_SELECTION) break;
            next.add(k);
          }
          return next;
        }
      }
      if (next.delete(key)) return next;
      if (next.size >= MAX_DELETE_SELECTION || !deletableRows.has(key)) return old;
      next.add(key);
      return next;
    });
  };
  const closeDeleteReview = (deleted: readonly string[]) => {
    if (deleted.length > 0) {
      const completed = new Set(deleted);
      setMarked(old => new Set([...old].filter(key => !completed.has(key))));
      if (checked.every(item => completed.has(item.key))) scrollRef.current?.focus({ preventScroll: true });
    }
    setDeleteReview(null);
  };

  const estimateSize = useCallback((i: number) => {
    const t = items[i].type;
    return t === "band" ? BAND_HEIGHT : t === "row" ? ROW_HEIGHT : INSPECTOR_ESTIMATE;
  }, [items]);
  const getItemKey = useCallback((i: number) => {
    const it = items[i];
    if (it.type === "band") return `band:${it.t.cluster.id}`;
    return `${it.type}:${rowKey(it.row.cluster_id, it.row.uid)}`;
  }, [items]);
  const virtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => scrollRef.current,
    estimateSize,
    getItemKey,
    overscan: OVERSCAN,
    paddingEnd: endPadding,
    // The body starts below the sticky header, which also covers the top of the viewport.
    scrollMargin: HEADER_HEIGHT,
    scrollPaddingStart: HEADER_HEIGHT,
    scrollPaddingEnd: endPadding,
  });
  // The dock takes height from the table: keep the open row at the top so its details stay in view.
  const openAt = open && selectedKey !== null ? indexByKey.get(selectedKey) : undefined;
  useEffect(() => {
    const el = scrollRef.current;
    if (el === null || openAt === undefined || typeof ResizeObserver === "undefined") return;
    let height = el.clientHeight;
    const watch = new ResizeObserver(() => {
      if (el.clientHeight !== height) {
        height = el.clientHeight;
        virtualizer.scrollToIndex(openAt, { align: "start" });
      }
    });
    watch.observe(el);
    return () => watch.disconnect();
  }, [openAt, virtualizer]);
  const now = new Date();

  const select = useCallback((row: ResourceRow) => {
    const ref = { clusterId: row.cluster_id, uid: row.uid };
    onSelection((prev) => (sameRef(prev.selected, ref) ? prev : { ...prev, selected: ref }));
  }, [onSelection]);

  const unsavedRef = useRef<() => boolean>(() => false);
  const toggle = useCallback((row: ResourceRow) => {
    // A click on a row would drop an unsaved YAML edit, like the keys that leave the details.
    if (unsavedRef.current()) return;
    const ref = { clusterId: row.cluster_id, uid: row.uid };
    onSelection((prev) => ({ selected: ref, open: !(prev.open && sameRef(prev.selected, ref)) }));
  }, [onSelection]);

  const close = useCallback(() => {
    if (unsavedRef.current()) return;
    onSelection((prev) => (prev.open ? { ...prev, open: false } : prev));
    focusPending.current = true;
  }, [onSelection]);

  /**
   * Runs what a row's key means (or the palette asked for): the details, the dock's logs and
   * shells, or, through the details, the YAML tab and the change tools, each reviewed first. The
   * logs keep the keyboard where it is: on the table.
   */
  /**
   * Ruling R41: the open details hold an unsaved YAML edit, so nothing may close them or move the
   * selection away. True when that is so; the details then say why (once per press, not per repeat).
   * One query of the rendered rows, made only for a key that would leave the details.
   */
  const keepUnsavedEdit = (repeat = false): boolean => {
    if (!open || selectedKey === null || !scrollRef.current?.querySelector("[data-unsaved-edit]")) return false;
    if (!repeat) {
      const key = selectedKey;
      setIntent((prev) => ({ key, tool: "unsaved", seq: (prev?.seq ?? 0) + 1 }));
    }
    return true;
  };

  unsavedRef.current = keepUnsavedEdit;
  const act = (row: ResourceRow, action: RowAction, from: "key" | "menu" | "palette") => {
    const ref = { clusterId: row.cluster_id, uid: row.uid };
    // Another row (by a key, a row menu or the palette) would take the selection from the edit.
    if (rowKey(row.cluster_id, row.uid) !== selectedKey && keepUnsavedEdit()) return;
    // The palette (in the startup bundle) lists every action: without Operator a shell or a change
    // opens the details instead, where its disabled button says why.
    if ((action === "shell" || action in TOOL_LABEL) && denied(row.cluster_id, row.namespace) !== null) action = "details";
    switch (action) {
      case "details":
        if (from === "key") toggle(row);
        else onSelection({ selected: ref, open: true });
        return;
      case "logs":
        select(row);
        onOpenLogs?.(row);
        return;
      case "previousLogs":
        select(row);
        onOpenLogs?.(row, true);
        return;
      case "pinLogs":
        select(row);
        onPinLogs?.(row);
        return;
      case "shell":
        select(row);
        onOpenShell?.(row);
        return;
      default: {
        const key = rowKey(row.cluster_id, row.uid);
        onSelection({ selected: ref, open: true });
        setIntent((prev) => ({ key, tool: action, seq: (prev?.seq ?? 0) + 1 }));
      }
    }
  };
  const actRef = useRef(act);
  actRef.current = act;

  const rowAt = (key: string) => {
    const index = indexByKey.get(key);
    const item = index === undefined ? undefined : items[index];
    return item?.type === "row" ? item.row : null;
  };
  const openRowMenu = (trigger: HTMLElement, point?: { clientX: number; clientY: number }) => {
    const key = trigger.dataset.rowKey;
    if (!key || !indexByKey.has(key)) return false;
    setRowMenu({ key, anchor: menuAnchor(trigger, point), view: menuView, kind: kind.key });
    return true;
  };
  const restoreRowFocus = (trigger?: HTMLElement) => {
    const fallback = scrollRef.current?.querySelector<HTMLElement>('[data-row-key][tabindex="0"]');
    (trigger?.isConnected ? trigger : fallback ?? scrollRef.current)?.focus({ preventScroll: true });
  };
  const menuRow = rowMenu ? rowAt(rowMenu.key) : null;
  const menuMatchesView = rowMenu?.view === menuView && rowMenu?.kind === kind.key;
  const menuItems: MenuItem[] = [];
  if (rowMenu && menuRow && menuMatchesView && paneActive) {
    // Look, then Change, then the red ones last. A Viewer sees the change items too, off, with the reason once.
    const verbs = verbsFor(kind, menuRow);
    const reason = denied(menuRow.cluster_id, menuRow.namespace);
    const allowed = new Set<string>(rowActions(kind.key, verbs, menuRow, rowCan(menuRow)));
    const every = reason === null ? [...allowed] : rowActions(kind.key, verbs, menuRow, { ...rowCan(menuRow), operator: true });
    const groupOf = (a: string) => (RED_ACTIONS.has(a) ? 2 : CHANGE_ACTIONS.has(a) ? 1 : 0);
    const ordered: string[] = [0, 1, 2].flatMap((g) => {
      const members = every.filter((a) => groupOf(a) === g);
      return g === 0 && onOpenSplit ? [...members, "open-split"] : members;
    });
    // Every change is off for the same reason: said once, right under the "Change" heading.
    const noteAt = ordered.find((a) => groupOf(a) === 1) ?? ordered.find((a) => groupOf(a) === 2);
    let previous = -1;
    for (const action of ordered) {
      const group = groupOf(action);
      const first = group !== previous;
      previous = group;
      const split = action === "open-split";
      menuItems.push({
        id: action,
        heading: first && group < 2 ? (group ? "Change" : "Look") : undefined,
        divider: first && group > 0 ? true : undefined,
        note: action === noteAt ? reason ?? undefined : undefined,
        label: split ? "Open in new split tab" : ROW_MENU_LABELS[action as RowAction] ?? TOOL_LABEL[action as ToolId],
        restoreFocus: split ? false : undefined,
        danger: group === 2,
        disabled: !allowed.has(action) && !split,
        describedBy: reason && !allowed.has(action) && !split ? noteAt : undefined,
        keys: split || KEYLESS.has(action) ? undefined : capsOf(action as ShortcutId).join(" "),
        onSelect: () => {
          const current = rowAt(rowMenu.key);
          if (!current || !rowMenu.anchor.trigger.isConnected) return;
          if (split) onOpenSplit?.(current);
          else act(current, action as RowAction, "menu");
        },
      });
    }
  }
  useLayoutEffect(() => {
    if (!rowMenu) return;
    if (paneActive && menuRow && menuMatchesView && rowMenu.anchor.trigger.isConnected) return;
    setRowMenu(null);
    if (paneActive) restoreRowFocus(rowMenu.anchor.trigger);
  });

  const onContextMenu = (e: MouseEvent<HTMLDivElement>) => {
    if (!(e.target instanceof Element)) return;
    if (e.target.closest('a, button, input, textarea, select, [contenteditable]')) return;
    const trigger = e.target.closest<HTMLElement>("[data-row-key]");
    if (trigger && e.currentTarget.contains(trigger) && openRowMenu(trigger, e)) {
      e.preventDefault();
      e.stopPropagation();
    }
  };

  // The palette's ask, once, on the row as it is now (never one that has gone meanwhile).
  const asked = useRef(request?.seq ?? 0);
  useEffect(() => {
    if (request === null || request.seq === asked.current) return;
    asked.current = request.seq;
    const at = indexByKey.get(request.key);
    const it = at === undefined ? undefined : items[at];
    if (it?.type === "row") actRef.current(it.row, request.action, "palette");
  }, [request, indexByKey, items]);

  const runRowKey = (e: KeyboardEvent<HTMLDivElement> | globalThis.KeyboardEvent, at: number | undefined, fromPage = false) => {
    // Escape closes the details from the row or from inside them, but never over an unsaved YAML
    // edit: the details stay open and say why (Ruling R41).
    if (pressed("close", e)) {
      if (!open) return;
      e.preventDefault();
      if (!keepUnsavedEdit(e.repeat) && !e.repeat) close();
      return;
    }
    if (at === undefined) return;
    const it = items[at];
    if (it.type !== "row") return;
    // 1-4 show a detail tab while the details are open; focus stays where it is.
    if (pressed("detailTab", e) && open && selectedKey === rowKey(it.row.cluster_id, it.row.uid)) {
      e.preventDefault();
      if (!e.repeat) {
        const key = selectedKey;
        setIntent((prev) => ({ key, tool: "tab", tab: Number(e.key), seq: (prev?.seq ?? 0) + 1 }));
      }
      return;
    }
    // The key means what this kind gives it (`s`: a pod's shell, a deployment's scale, a node's
    // shell), among what this row offers (a node has the one of cordon and uncordon that applies).
    const id = rowShortcut(e, kind.key, rowActions(kind.key, verbsFor(kind, it.row), it.row, rowCan(it.row)));
    if (id === undefined) {
      // A key only Operator may use says why it did nothing, instead of staying silent.
      const why = denied(it.row.cluster_id, it.row.namespace);
      if (why !== null && !e.repeat && rowShortcut(e, kind.key, rowActions(kind.key, verbsFor(kind, it.row), it.row, { ...can, operator: true })) !== undefined) {
        e.preventDefault();
        setRefusal(why);
      }
      return;
    }
    setRefusal(null);
    // The delete key in a field, the editor or a terminal edits there (Ctrl+Backspace a word).
    if (id === "delete" && (isEditable(e.target) || isEditable(document.activeElement))) return;
    e.preventDefault();
    // Holding a log key, reveal or delete performs it once: one stream, one review.
    if (e.repeat && HELD_ONCE.has(id)) return;
    // Enter would close the details, and the arrows move the selection, over an unsaved edit (R41).
    if ((id === "move" || id === "details") && keepUnsavedEdit(e.repeat)) return;
    if (fromPage) {
      const key = rowKey(it.row.cluster_id, it.row.uid);
      const el = Array.from(scrollRef.current?.querySelectorAll<HTMLElement>("[data-row-key]") ?? [])
        .find((n) => n.dataset.rowKey === key);
      if (el) el.focus({ preventScroll: true });
      else {
        focusPending.current = true;
        virtualizer.scrollToIndex(at, { align: "auto" });
      }
    }
    if (id === "move") {
      const step = e.key === "ArrowDown" ? 1 : -1;
      let i = at + step;
      while (i >= 0 && i < items.length && items[i].type !== "row") i += step;
      const next = items[i];
      if (next?.type !== "row") return;
      select(next.row);
      focusPending.current = true;
      scrollPending.current = true;
      scrollAlign.current = "auto";
      return;
    }
    act(it.row, id as RowAction, "key");
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    // Everything except Escape acts on a focused row, never on keys inside the details.
    const target = e.target as HTMLElement;
    const key = target.dataset?.rowKey;
    if (key && isMenuKey(e) && openRowMenu(target)) {
      e.preventDefault();
      e.stopPropagation();
      return;
    }
    if (key && e.key === " " && !e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && deletableRows.has(key)) {
      e.preventDefault();
      if (!e.repeat) toggleMarked(key);
      return;
    }
    runRowKey(e, key === undefined ? undefined : indexByKey.get(key));
  };

  const onPageKey = (e: globalThis.KeyboardEvent) => {
    if (!paneActive || !pageKey(e) || !routesPageKeys(e.target)) return;
    // The delete key deletes what has the focus: from the page itself, the selected row; from a
    // chrome control (a kind tab, a button), nothing.
    if (isDeleteKey(e) && !(e.target === null || e.target === document.body
      || (e.target instanceof HTMLElement && e.target.tagName === "MAIN"))) return;
    // Keep native activation and navigation on chrome controls (including nested button icons).
    if (["Enter", " ", "ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)
      && e.target instanceof Element
      && e.target.closest('button, a[href], [role="tab"], [role="menuitem"], [role="option"], [role="checkbox"], [role="radio"], summary')) return;
    const at = selectedKey === null ? undefined : indexByKey.get(selectedKey);
    if (at === undefined && pressed("move", e)) {
      const step = e.key === "ArrowDown" ? 1 : -1;
      let edge = step === 1 ? 0 : items.length - 1;
      while (edge >= 0 && edge < items.length && items[edge].type !== "row") edge += step;
      const it = items[edge];
      if (it?.type !== "row") return;
      e.preventDefault();
      focusPending.current = true;
      scrollPending.current = true;
      scrollAlign.current = "auto";
      select(it.row);
      return;
    }
    runRowKey(e, at, true);
  };
  // Ruling R41: the kind arrows (on a row or the page) never switch away from an unsaved edit. The
  // kind strip listens on the document too; this runs first (capture) and prevents the key, which
  // the strip then ignores.
  const onKindKey = (e: globalThis.KeyboardEvent) => {
    if (!open || !paneActive || e.shiftKey || !pressed("moveKind", e) || !pageKey(e) || !routesKindKeys(e.target)) return;
    if (keepUnsavedEdit(e.repeat)) e.preventDefault();
  };
  const kindKeyRef = useRef(onKindKey);
  kindKeyRef.current = onKindKey;
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => kindKeyRef.current(e);
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, []);

  const pageKeyRef = useRef(onPageKey);
  pageKeyRef.current = onPageKey;
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => pageKeyRef.current(e);
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  useLayoutEffect(() => {
    if (restored.current || !territories.some(t => t.state === "ready" && t.rows.length > 0)) return;
    restored.current = true;
    const index = selectedKey === null ? undefined : indexByKey.get(selectedKey);
    if (index !== undefined) virtualizer.scrollToIndex(index, { align: "auto" });
    else if (scrollRef.current) scrollRef.current.scrollTop = initialScrollTop;
  }, [territories, selectedKey, indexByKey, virtualizer, initialScrollTop]);

  // The pending callback belongs to one dock return. Repeated requests replace it even
  // when the target is the same row, and each listener is released with its own request.
  const pendingReturn = useRef<{ deliver: (at: number | undefined) => void; cancel: () => void } | null>(null);
  useLayoutEffect(() => () => pendingReturn.current?.cancel(), [paneActive, ownerKey, kind.key, attentionFocusOwner]);
  const readyForReturn = selected !== null && (!expectedUid || expectedUid === selected.uid)
    && territories.some(t => t.cluster.id === selected.clusterId && t.state === "ready");
  const returnIndex = readyForReturn && selectedKey !== null ? indexByKey.get(selectedKey) : undefined;
  useLayoutEffect(() => {
    const grid = gridRef.current;
    if (!grid) return;
    const owned = () => paneActive && grid.isConnected && gridRef.current === grid
      && !grid.closest('[data-active-pane="false"]') && !document.querySelector('[aria-modal="true"]');
    return registerSelectedRowFocus(grid, () => {
      pendingReturn.current?.cancel();
      if (!owned() || returnIndex === undefined) return false;
      const origin = document.activeElement;
      let lastIndex: number | undefined;
      const cancel = () => {
        stopOpen();
        document.removeEventListener("focusin", cancel, true);
        document.removeEventListener("focusout", cancel, true);
        if (pendingReturn.current === request) pendingReturn.current = null;
      };
      const stopOpen = onDialogOpened(cancel);
      const request = { cancel, deliver: (at: number | undefined) => {
        if (pendingReturn.current !== request) return;
        if (!owned() || document.activeElement !== origin) { cancel(); return; }
        if (at === undefined) {
          cancel();
          grid.closest<HTMLElement>("main")?.focus({ preventScroll: true });
          return;
        }
        if (at !== lastIndex) {
          lastIndex = at;
          virtualizer.scrollToIndex(at, { align: "auto" });
        }
        const row = grid.querySelector<HTMLElement>('[data-row-key][aria-selected="true"]');
        if (row && row.dataset.rowKey === selectedKey) {
          cancel();
          row.focus({ preventScroll: true });
        }
      } };
      pendingReturn.current = request;
      document.addEventListener("focusin", cancel, true);
      document.addEventListener("focusout", cancel, true);
      request.deliver(returnIndex);
      return true;
    });
  }, [paneActive, returnIndex, selectedKey, virtualizer]);
  useLayoutEffect(() => { pendingReturn.current?.deliver(returnIndex); });

  /** The selected row's index while it's shown: where to put focus that goes with it. */
  const selectedAt = useRef<{ key: string; kind: string; index: number } | null>(null);
  const modalOrigin = useRef<{ grid: HTMLElement; key: string } | null>(null);
  useLayoutEffect(() => {
    if (!paneActive) return;
    const stopOpen = onDialogOpened(() => {
      const active = document.activeElement;
      // Nested and replacement dialogs inherit the original row until final close.
      if (!active || active === document.body || active.closest('[aria-modal="true"]')) return;
      const grid = gridRef.current;
      const origin = active.closest<HTMLElement>("[data-row-key], [data-inspector-key]");
      const key = origin?.dataset.rowKey ?? origin?.dataset.inspectorKey;
      modalOrigin.current = grid && key && active.closest('[role="grid"]') === grid && key === ownerKey
        ? { grid, key } : null;
    });
    const stopClose = onLastDialogClosed(() => { modalOrigin.current = null; });
    return () => {
      stopOpen();
      stopClose();
      selectedAt.current = null;
      modalOrigin.current = null;
    };
  }, [paneActive, ownerKey, kind.key, attentionFocusOwner]);
  const latestItems = useRef(items);
  latestItems.current = items;
  const cancelRescue = useRef<(() => void) | null>(null);
  useLayoutEffect(() => () => cancelRescue.current?.(), [paneActive, ownerKey, kind.key, attentionFocusOwner]);
  /**
   * The selected row went (deleted, say) and took the focus with it: give it to the row now at
   * its index, else the last row, else `<main>`. Never the selection: that stays on what went.
   * Under a review dialog it waits for the dialog to close, as that hands focus back to the row
   * that went.
   */
  const rescueFocus = (index: number) => {
    cancelRescue.current?.();
    const grid = gridRef.current;
    if (!grid) return;
    const land = () => {
      if (!grid.isConnected || gridRef.current !== grid) return;
      if (document.activeElement !== null && document.activeElement !== document.body) return;
      const list = latestItems.current;
      let at = Math.min(index, list.length - 1);
      while (at < list.length && at >= 0 && list[at].type !== "row") at += 1;
      if (at >= list.length) {
        at = list.length - 1;
        while (at >= 0 && list[at].type !== "row") at -= 1;
      }
      const it = at >= 0 ? list[at] : undefined;
      const key = it?.type === "row" ? rowKey(it.row.cluster_id, it.row.uid) : null;
      const el = key === null ? undefined : Array.from(scrollRef.current?.querySelectorAll<HTMLElement>("[data-row-key]") ?? [])
        .find((n) => n.dataset.rowKey === key);
      (el ?? scrollRef.current?.closest<HTMLElement>("main") ?? scrollRef.current)?.focus({ preventScroll: true });
    };
    if (document.querySelector('[aria-modal="true"]') === null) {
      land();
      return;
    }
    if (modalOrigin.current?.grid !== grid || modalOrigin.current.key !== ownerKey) return;
    const active = document.activeElement;
    if (active && active !== document.body && !active.closest('[aria-modal="true"]')) return;
    const unsubscribe = onLastDialogClosed(() => {
      cancel();
      land();
    });
    const moved = (event: FocusEvent) => {
      if (event.target instanceof Element && !event.target.closest('[aria-modal="true"]')) cancel();
    };
    const cancel = () => {
      unsubscribe();
      document.removeEventListener("focusin", moved);
      cancelRescue.current = null;
    };
    cancelRescue.current = cancel;
    document.addEventListener("focusin", moved);
  };

  // Bring the selected row into view, then focus it once the virtualizer has rendered it.
  useLayoutEffect(() => {
    if (revealed.current !== reveal) {
      revealed.current = reveal;
      scrollPending.current = true;
      scrollAlign.current = "start";
      // A link you followed hands focus to its row, unless you've since moved on (the dock, a field).
      const active = document.activeElement;
      focusPending.current = active === null || active === document.body || (scrollRef.current?.contains(active) ?? false);
    }
    if (selectedKey === null) {
      // Home can report the missing UID one render after withholding the selection.
      const previous = selectedAt.current;
      if (missingFocusOwner && previous) {
        if (paneActive && previous.key === ownerKey && previous.kind === kind.key
          && modalOrigin.current?.key === ownerKey) rescueFocus(previous.index);
        selectedAt.current = null;
      }
      return;
    }
    const at = indexByKey.get(selectedKey);
    if (at === undefined) {
      focusPending.current = false;
      scrollPending.current = false;
      // Its cluster is reconnecting: the row is hidden, not gone. Keep it selected, details open,
      // so both come back with it.
      const home = territories.find((t) => t.cluster.id === selected?.clusterId);
      if (home && NOT_LIVE.has(home.state)) return;
      // Focus that went with the row lands on the row now in its place.
      const previous = selectedAt.current;
      if (paneActive && previous?.key === ownerKey && previous.kind === kind.key) rescueFocus(previous.index);
      selectedAt.current = null;
      // Deleted or filtered out on a live cluster: nothing left to inspect. Deleted says so.
      const gone = lastOpen.current;
      if (open && gone && gone.uid === selected?.uid && isDeleted?.(gone.cluster_id, gone.uid)) {
        setRefusal(`${gone.kind} ${gone.name} was deleted.`);
      }
      if (open) { if (onMissingSelection) onMissingSelection(); else onSelection((prev) => (prev.open ? { ...prev, open: false } : prev)); }
      return;
    }
    cancelRescue.current?.();
    selectedAt.current = { key: selectedKey, kind: kind.key, index: at };
    if (scrollPending.current) {
      scrollPending.current = false;
      virtualizer.scrollToIndex(at, { align: scrollAlign.current });
      scrollAlign.current = "auto";
    }
    if (!focusPending.current) return;
    const el = Array.from(scrollRef.current?.querySelectorAll<HTMLElement>("[data-row-key]") ?? [])
      .find((n) => n.dataset.rowKey === selectedKey);
    if (!el) return;
    focusPending.current = false;
    el.focus({ preventScroll: true });
  });

  // Details opened on a row low in the table would show below the fold: bring the row up.
  useEffect(() => {
    const box = scrollRef.current;
    if (!open || selectedKey === null || !box) return;
    const at = indexByKey.get(selectedKey);
    const row = Array.from(box.querySelectorAll<HTMLElement>("[data-row-key]")).find((n) => n.dataset.rowKey === selectedKey);
    if (at !== undefined && row && row.getBoundingClientRect().top - box.getBoundingClientRect().top > box.clientHeight * 0.4) {
      virtualizer.scrollToIndex(at, { align: "start" });
    }
  }, [open, selectedKey]);

  // One row takes Tab focus: the selected one while it's shown, else the first row.
  const tabKey = selectedKey !== null && indexByKey.has(selectedKey) ? selectedKey : indexByKey.keys().next().value;
  const margin = virtualizer.options.scrollMargin;
  const columns = kind.columns;
  const { widths, commitWidth } = useColumnWidths(`resource:${kind.key}`);
  const columnCount = columns.length + Number(showCheckboxes);
  const titleKey = kind.key === "helm-releases" ? "release" : "name";
  const layoutFor = useCallback((w: ReadonlyMap<string, number>) => ({
    cols: `${showCheckboxes ? `${CHECKBOX_WIDTH}px ` : ""}${gridTemplate(columns, titleKey, w)}`,
    minWidth: minTableWidth(columns, titleKey, w) + (showCheckboxes ? CHECKBOX_WIDTH + 12 : 0),
  }), [columns, titleKey, showCheckboxes]);
  const tableStyle = useMemo(() => {
    const { cols, minWidth } = layoutFor(widths);
    return { "--cols": cols, minWidth } as CSSProperties;
  }, [layoutFor, widths]);
  // A column drag previews by writing the grid's template directly. A React pass per frame would
  // render every visible row again; the saved width goes through state once, on release.
  const previewWidths = useRef(new Map<string, number>());
  const applyPreview = useCallback(() => {
    const grid = gridRef.current;
    if (!grid) return;
    const preview = previewWidths.current;
    const { cols, minWidth } = layoutFor(preview.size === 0 ? widths : new Map([...widths, ...preview]));
    grid.style.setProperty("--cols", cols);
    grid.style.minWidth = `${minWidth}px`;
  }, [layoutFor, widths]);
  const latestApply = useRef(applyPreview);
  useLayoutEffect(() => {
    latestApply.current = applyPreview;
    // React has just written the saved template; keep a drag in progress on top of it.
    if (previewWidths.current.size > 0) applyPreview();
  }, [applyPreview]);
  const previewColumn = useCallback((key: string, width: number | null) => {
    if (width === null) previewWidths.current.delete(key);
    else previewWidths.current.set(key, width);
    latestApply.current();
  }, []);

  const table = (
    <div ref={scrollRef} className={s.scroll} tabIndex={-1} onKeyDown={onKeyDown} onContextMenu={onContextMenu}
      style={{ scrollPaddingBottom: endPadding }}
      onScroll={(e) => onScroll?.(e.currentTarget.scrollTop)}>
      <div
        ref={gridRef}
        role="grid"
        aria-label={`${kindTitle(kind)} by cluster`}
        aria-rowcount={items.length + 1}
        className={s.table}
        style={tableStyle}
      >
        <div role="rowgroup" className={s.head}>
          <div role="row" aria-rowindex={1} className={`${rv.grid} ${s.cols}`}>
            {showCheckboxes && <span role="columnheader">
              <SelectionCheckbox ref={checkAll} aria-label="Select all visible resources"
                checked={allChecked}
                title={deletableRows.size > MAX_DELETE_SELECTION ? `Selects the first ${MAX_DELETE_SELECTION}, the most one batch can hold` : undefined}
                onChange={() => setMarked(allChecked ? new Set() : new Set([...deletableRows.keys()].slice(0, MAX_DELETE_SELECTION)))} />
            </span>}
            {columns.map((c) => <ColumnHeader key={`${kind.key}:${c.key}`} col={c}
              filter={columnFilters.find(f => f.key === c.key)} sort={sort} source={pickSource}
              onFilter={f => onColumnFilter(c.key, f)} onSort={onSort} resizeView={resizeKey} getGuideRect={getGuideRect}
              onPreviewWidth={width => previewColumn(c.key, width)}
              onCommitWidth={width => commitWidth(c.key, width)} />)}
          </div>
        </div>
        <div role="rowgroup" className={s.body} style={{ height: virtualizer.getTotalSize() }}>
          {virtualizer.getVirtualItems().map((v) => {
            const it = items[v.index];
            const rowIndex = v.index + 2;
            const last = items[v.index + 1]?.type === "band" || v.index === items.length - 1;
            if (it.type === "inspector") {
              return (
                <div
                  key={v.key}
                  ref={virtualizer.measureElement}
                  data-inspector-key={rowKey(it.row.cluster_id, it.row.uid)}
                  data-index={v.index}
                  role="row"
                  aria-rowindex={rowIndex}
                  className={`${s.item} ${s.inspRow}${last ? ` ${s.last}` : ""}`}
                  // `top`, not a transform: what sticks inside the details needs its real position.
                  style={{ top: v.start - margin }}
                >
                  <div role="gridcell" aria-colspan={columnCount}>
                    <Inspector
                      row={it.row}
                      expectedUid={expectedUid}
                      kindKey={kind.key}
                      verbs={verbsFor(kind, it.row)}
                      intent={intent?.key === rowKey(it.row.cluster_id, it.row.uid) ? intent : null}
                      onIntentDone={intentDone}
                      provider={it.provider}
                      paneActive={paneActive}
                      onOpenLogs={onOpenLogs}
                      onOpenShell={onOpenShell}
                      onNodeShell={onNodeShell}
                      onOwnerLogs={onOwnerLogs}
                      onWorkloadLogs={onWorkloadLogs}
                      onClose={close}
                    />
                  </div>
                </div>
              );
            }
            const key = it.type === "row" ? rowKey(it.row.cluster_id, it.row.uid) : null;
            return (
              <div key={v.key} role="presentation" className={s.item} style={{ height: v.size, transform: `translateY(${v.start - margin}px)` }}>
                {it.type === "band" ? (
                  <ClusterBand
                    t={it.t}
                    kind={kind}
                    onRetry={onRetry}
                    emptyBy={emptyBy}
                    rowIndex={rowIndex}
                    columnCount={columnCount}
                    metricsNote={metrics ? metrics.why(it.t.cluster.id) : null}
                  />
                ) : (
                  <ResourceRowView
                    row={it.row}
                    kind={kind}
                    provider={it.provider}
                    last={last}
                    rowIndex={rowIndex}
                    now={now}
                    selected={key === selectedKey}
                    expanded={open && key === selectedKey}
                    focusable={key === tabKey}
                    podCounts={podCounts}
                    metrics={metrics}
                    ghost={proposals.length ? ghostFor(proposals, { kind: kind.key, cluster: it.row.cluster_id, namespace: it.row.namespace ?? undefined, name: it.row.name }) : undefined}
                    onActivate={toggle}
                    bulk={showCheckboxes ? {
                      checked: key !== null && marked.has(key),
                      onToggle: key !== null && deletableRows.has(key) && (!atLimit || marked.has(key))
                        ? (range) => toggleMarked(key, range) : undefined,
                    } : undefined}
                  />
                )}
              </div>
            );
          })}
        </div>
      </div>
      {rowMenu && menuRow && menuItems.length > 0 && (
        <ContextMenu anchor={rowMenu.anchor} label={`Actions for ${menuRow.name}`} items={menuItems}
          onClose={() => setRowMenu(null)}
          // A row scrolled out of view cannot take the keyboard back: the table's own stop does.
          returnTo={() => {
            const view = scrollRef.current?.getBoundingClientRect();
            const at = rowMenu.anchor.trigger.getBoundingClientRect();
            restoreRowFocus(view && at.bottom > view.top + HEADER_HEIGHT && at.top < view.bottom ? rowMenu.anchor.trigger : undefined);
          }} />
      )}
    </div>
  );

  return (
    <div className={s.frame}>
      {table}
      {refusal !== null && <p className={s.refusal} role="status">{refusal}</p>}
      <span className={s.selectionStatus} role="status" aria-atomic="true">
        {checked.length > 0 ? (cutOff ? cutOffText(checked.length, deletableRows.size) : `${checked.length} selected${atLimit ? ` (limit of ${MAX_DELETE_SELECTION})` : ""}`) : ""}
      </span>
      {checked.length > 0 && <div className={s.bulkBar} role="group" aria-label="Selected resources">
        <span aria-hidden="true" className={s.bulkCount} title={atLimit ? `Limit of ${MAX_DELETE_SELECTION} per batch` : undefined}>
          {cutOff ? cutOffText(checked.length, deletableRows.size) : `${checked.length} selected`}
        </span>
        <button type="button" ref={bulkButton} className={s.bulkDelete} onClick={() => setDeleteReview(checked)}>
          <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M3 6h18M8 6V4h8v2m3 0-1 14H6L5 6m5 4v6m4-6v6" />
          </svg>
          Delete selected
        </button>
        <button type="button" className={s.bulkClear} aria-label="Clear selection" onClick={() => {
          setMarked(new Set());
          scrollRef.current?.focus({ preventScroll: true });
        }}>Clear</button>
      </div>}
      {deleteReview && <BulkDeleteDialog selected={deleteReview} onClose={closeDeleteReview} restoreFocusTo={bulkButton} />}
    </div>
  );
});
