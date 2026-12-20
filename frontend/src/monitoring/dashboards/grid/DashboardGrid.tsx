// The dashboard's panels on its 24-column grid (row unit 30 px, gap 10 px). In reading order
// (top to bottom, then left to right), which is also how they stack on a narrow window. In edit
// mode (`editor`) the same grid holds tiles, so panels keep their runs and data across the switch.
import { useLayoutEffect, useMemo, useRef, type RefObject } from "react";
import { useEditableGrid, type GridEditing, type GridEditor } from "../editor/EditableGrid";
import type { ResolvedVars } from "../interpolate";
import type { DashboardOwner, RangePin } from "../runPanel";
import type { PanelSpec } from "../schema";
import type { PanelStatusStore } from "../page/useDashboardContext";
import { PanelFrame } from "./PanelFrame";
import { Ghosts } from "./Ghosts";
import { useProposals } from "../../../features/shell/assistant";
import s from "./DashboardGrid.module.css";

interface Props {
  dashboardId: string;
  panels: PanelSpec[];
  owner: DashboardOwner | null;
  ownerName: string;
  vars: ResolvedVars;
  range: { start: number; end: number; pin?: RangePin };
  waiting(panel: PanelSpec): boolean;
  /** Why a panel can't run (a variable it uses has no values), else null. */
  blocked(panel: PanelSpec): string | null;
  /** When `blocked` is because the variable's source didn't answer: that read's words, else null. */
  blockedDown?(panel: PanelSpec): string | null;
  missingWords?(panel: PanelSpec): string | null;
  refreshSeq: number;
  status: PanelStatusStore;
  /** Edit mode: the draft's panels are `panels`. */
  editor?: GridEditor;
  /** Edit mode: "+ Add panel" and `a` open the page's search instead of adding an empty panel. */
  onAddPanel?(opener: HTMLElement | null): void;
  /** Edit mode: what the page may ask of the grid (Empty panel, the live region, a tile's focus); null otherwise. */
  controls?: RefObject<GridControls | null>;
  /** Edit mode on a new dashboard with the suggestions open: the dashed "Your new dashboard" board. */
  board?: boolean;
  /** A panel's alert badge opens its rule on the Alerts page (a new workspace tab with Ctrl). */
  openRule?(ruleId: string, newTab: boolean): void;
  /** The panel to flash (a link to it arrived); `seq` rises with each arrival. */
  spotlight?: { id: string; seq: number } | null;
  /** Edit mode: a panel's settings opened (true) or closed (false). */
  onSettings?(open: boolean): void;
}

export type GridControls = Pick<GridEditing, "addEmpty" | "announce" | "focusPanel" | "openPanel" | "closeSettings">;

export function DashboardGrid({
  dashboardId, panels, owner, ownerName, vars, range, waiting, blocked, blockedDown, missingWords, refreshSeq, status, editor, onAddPanel, controls, board, openRule, spotlight, onSettings,
}: Props) {
  const gridRef = useRef<HTMLDivElement>(null);
  const proposed = useProposals("monitoring", { kind: "dashboard", id: dashboardId });
  const edit = useEditableGrid(editor ?? null, gridRef, owner, { onAddPanel });
  const addEmpty = edit?.addEmpty;
  const announce = edit?.announce;
  const focusPanel = edit?.focusPanel;
  const openPanel = edit?.openPanel;
  const closeSettings = edit?.closeSettings;
  useLayoutEffect(() => {
    if (!controls) return;
    const ref = controls as { current: GridControls | null };
    ref.current = addEmpty && announce && focusPanel && openPanel && closeSettings ? { addEmpty, announce, focusPanel, openPanel, closeSettings } : null;
    return () => { ref.current = null; };
  }, [controls, addEmpty, announce, focusPanel, openPanel, closeSettings]);
  const settingsOpen = edit?.aside != null;
  useLayoutEffect(() => { onSettings?.(settingsOpen); }, [onSettings, settingsOpen]);
  useLayoutEffect(() => () => onSettings?.(false), [onSettings]); // the grid goes (another tab): so do its settings
  const ordered = useMemo(
    () => [...panels].sort((a, b) => a.layout.y - b.layout.y || a.layout.x - b.layout.x),
    [panels],
  );
  // In edit mode a panel's badge compares its draft alert with the saved one.
  const base = editor?.state.base.panels;
  const saved = useMemo(() => (base ? new Map(base.map((p) => [p.id, p.alert])) : null), [base]);
  if (ordered.length === 0 && !edit) return <p className={s.empty}>This dashboard has no panels yet. Choose Edit to add one.</p>;
  return (
    <div className={s.frame}>
      <div ref={gridRef} className={s.grid} data-editing={edit ? "" : undefined}
        role={edit ? "group" : undefined} aria-label={edit ? "Panels" : undefined}>
        {ordered.map((panel) => (
          <PanelFrame key={panel.id} dashboardId={dashboardId} panel={panel} owner={owner} ownerName={ownerName}
            vars={vars} range={range} waiting={waiting(panel)} blocked={blocked(panel)} blockedDown={blockedDown?.(panel) ?? null} missingNote={missingWords?.(panel) ?? null} refreshSeq={refreshSeq} status={status}
            changeId={editor?.state.changes[panel.id] ?? 0} layout={edit?.layoutOf(panel)} tile={edit?.tile(panel)}
            savedAlert={saved ? saved.get(panel.id) ?? null : panel.alert} openRule={openRule}
            spotlight={spotlight?.id === panel.id ? spotlight.seq : 0} />
        ))}
        {edit && board && (
          <div className={s.board} data-board="">
            <p className={s.boardText}>
              <strong className={s.boardTitle}>Your new dashboard</strong>
              <span>Click a suggestion on the left; it flies into place.</span>
            </p>
          </div>
        )}
        {!edit && <Ghosts proposals={proposed} />}
        {edit?.layer}
      </div>
      {edit?.aside}
      {edit?.live}
    </div>
  );
}
