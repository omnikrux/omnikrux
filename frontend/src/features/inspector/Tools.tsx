import { useQueryClient } from "@tanstack/react-query";
import { Fragment, useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { failure, HttpError } from "../../api/http";
import type { ActionName, ForwardOut, ResourceRow } from "../../api/types";
import { ScaleForm, RollbackForm, previousRevision } from "../actions/forms";
import { isKeyed, keyedTools, toolsFor, TOOL_LABEL, type ToolId } from "../actions/tools";
import { useClusters } from "../../api/useClusters";
import { useOperatorDenied } from "../actions/access";
import { useStartAction, useRevisions, type ActionOutcome } from "../actions/useActions";
import { YamlEditor } from "../actions/YamlEditor";
import { capsOf, isEditable, toolShortcut } from "../chrome/shortcuts";
import { ForwardDialog } from "../portforward/ForwardDialog";
import { PORT_FORWARDS_KEY, usePortForwards } from "../portforward/usePortForwards";
import { CopyButton } from "./CopyButton";
import { textColumn } from "../territories/model";
import { useGoTo } from "../navigation/navigation";
import k from "../chrome/key.module.css";
import s from "./Inspector.module.css";

/** What the line under the toolbar says: a change's outcome, or a port-forward (running, then stopped). */
type Said = Omit<ActionOutcome, "tone"> & { tone: ActionOutcome["tone"] | "neutral"; forward?: ForwardOut };
/** A stopped port-forward's line goes away by itself after this long, unless the pointer or focus is on it. */
const STOPPED_LINE_MS = 8000;

/**
 * A key press on the row (or a palette command) that asks the details for something: a change tool,
 * or one of the inspector's own (the YAML tab, a workload's pods' logs, a Secret's keys). `seq`
 * tells two apart.
 */
export interface ToolIntent {
  tool: ToolId | ViewIntent;
  seq: number;
  /** For `tool: "tab"`: the detail tab to show, 1-based. */
  tab?: number;
}

/** What a row's key asks of the details themselves rather than of a change tool. */
export type ViewIntent = "yaml" | "workloadLogs" | "reveal" | "tab" | "unsaved";
const VIEW_INTENTS: ReadonlySet<string> = new Set<ViewIntent>(["yaml", "workloadLogs", "reveal", "tab", "unsaved"]);

/** Said when Esc would close the details over an unsaved YAML edit (Ruling R41). */
export const UNSAVED_EDIT = "Unsaved YAML edit: review or discard it first.";

/** The count a workload runs at, from its row's Ready column ("2/3" → 3); 1 when it can't tell. */
export function desiredReplicas(row: ResourceRow): number {
  const ready = textColumn(row, "ready");
  const desired = ready?.split("/")[1];
  return desired !== undefined && /^\d+$/.test(desired) ? Number(desired) : 1;
}

/**
 * The change tools of one object's details: the buttons (with their keys), the inline forms (scale,
 * rollback), the YAML editor, and a line under the tab bar saying why a plan couldn't be made or
 * what an applied change did (kept until you start another tool or leave the row). A change is
 * planned through the actions provider, which opens the review dialog on the plan; a plan that
 * comes back after these details went, or moved to another object, never opens.
 */
export function useTools({
  row,
  kindKey,
  verbs,
  onNodeShell,
  onEditing,
  intent,
  onIntentDone,
  paneActive = true,
}: {
  row: ResourceRow;
  kindKey: string;
  verbs: readonly string[];
  onNodeShell?: (row: ResourceRow, node: string) => void;
  /** Editing starts: show the YAML tab. */
  onEditing: () => void;
  intent?: ToolIntent | null;
  onIntentDone?: () => void;
  paneActive?: boolean;
}) {
  const start = useStartAction();
  const goTo = useGoTo();
  // Port-forwards need no plan, so they don't wait for the actions provider.
  const tools = toolsFor(kindKey, verbs, row).filter((t) => start || t === "portForward");
  // Without Operator here the buttons stay, disabled, with the reason on hover.
  const denied = useOperatorDenied()(row.cluster_id, row.namespace);
  // A deployment with one revision has nothing to roll back to: say so on the button, not after opening it.
  const revisions = useRevisions(row.cluster_id, row.namespace ?? "", row.name, kindKey === "deployments.apps", String(row.columns.resource_version ?? ""));
  const noEarlier = Array.isArray(revisions.data) && previousRevision(revisions.data) === null;
  // Why a button is off, said once in a visible line under the toolbar and tied to each off button.
  const whyId = useId();
  const why = tools.length === 0 ? null : denied ?? (noEarlier && tools.includes("rollback") ? "No earlier revision to roll back to." : null);
  const [open, setOpen] = useState<"edit" | "scale" | "rollback" | "forward" | null>(null);
  const forwardGeneration = useRef(0);
  const [busy, setBusy] = useState<ToolId | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** The error is a read-only cluster's refusal: an unlock answers it. */
  const refusedByLock = useRef(false);
  const unlockedUntil = useClusters(false).data?.find((c) => c.id === row.cluster_id)?.unlocked_until;
  useEffect(() => {
    if (unlockedUntil && refusedByLock.current) setError(null);
  }, [unlockedUntil]);
  const [outcome, setOutcome] = useState<Said | null>(null);
  const said = useRef<HTMLParagraphElement>(null);
  /** What had focus when the open form or editor was asked for: where focus goes back when it closes. */
  const opener = useRef<Element | null>(null);
  /** The editor's text differs from the YAML editing began with. */
  const unsaved = useRef(false);
  const shownYaml = useRef<string | undefined>(undefined);
  const baseYaml = useRef<string | undefined>(undefined); // the YAML as it was when the editor opened
  /** Esc asked to close the details over an unsaved edit: say why it didn't (Ruling R41). */
  const [unsavedNote, setUnsavedNote] = useState(false);

  /** The forward the line above announces: once it has stopped, the line must not say it still runs. */
  const [forwardId, setForwardId] = useState<string | null>(null);
  const forwardSeen = useRef(false);
  const queryClient = useQueryClient();
  const { query: forwardsQuery, stop: stopForward } = usePortForwards(forwardId !== null, forwardId !== null);
  const forwards = forwardsQuery.data;
  const [stopping, setStopping] = useState(false);
  const [held, setHeld] = useState(false);
  useEffect(() => {
    if (forwardId === null) return;
    if (forwards?.some((f) => f.id === forwardId)) forwardSeen.current = true;
    else if (forwardSeen.current) {
      setForwardId(null);
      setOutcome({ message: "That port-forward has stopped.", tone: "neutral" });
    }
  }, [forwardId, forwards]);
  // The stopped line leaves on its own, but not from under the pointer or the focus.
  useEffect(() => {
    if (outcome?.tone !== "neutral" || held) return;
    const timer = setTimeout(() => setOutcome(null), STOPPED_LINE_MS);
    return () => clearTimeout(timer);
  }, [outcome, held]);

  // A plan that returns after a pane loses focus must not open a dialog over the active pane.
  const identity = `${row.cluster_id}\n${kindKey}\n${row.uid}`;
  const generation = useRef(0);
  useLayoutEffect(() => {
    if (!paneActive) setBusy(null);
    return () => { generation.current += 1; };
  }, [identity, paneActive]);
  // Another object in the same details starts clean: no form, line or wait of the last one's.
  const [shownIdentity, setShownIdentity] = useState(identity);
  if (shownIdentity !== identity) {
    setShownIdentity(identity);
    setOpen(null);
    setBusy(null);
    setError(null);
    setOutcome(null);
    setForwardId(null);
    setUnsavedNote(false);
  }

  /** Plans a change on this object; true when it was applied (and what it did is shown). */
  const request = async (tool: ToolId, action: ActionName, params: Record<string, unknown> = {}): Promise<boolean> => {
    if (!start || !paneActive) return false;
    const mine = generation.current;
    const current = () => generation.current === mine;
    const pressed = document.activeElement;
    setBusy(tool);
    setError(null);
    try {
      const target = { cluster_id: row.cluster_id, kind_key: kindKey, namespace: row.namespace, name: row.name };
      const done = await start({ action, target, params }, { isCurrent: current });
      if (done === null || !current()) return false;
      setOutcome(done);
      return true;
    } catch (err) {
      if (current()) {
        refusedByLock.current = err instanceof HttpError && err.code === "cluster_locked";
        setError(failure(err));
      }
      return false;
    } finally {
      if (current()) {
        refocus.current = pressed;
        setBusy(null);
      }
    }
  };

  // The button that asked for a review is off while the review is open, so the review could not
  // give focus back to it: once it is on again, it gets focus if nothing else has it.
  const refocus = useRef<Element | null>(null);
  useEffect(() => {
    const back = refocus.current;
    if (busy !== null || back === null) return;
    refocus.current = null;
    const active = document.activeElement;
    if (active === document.body && back instanceof HTMLButtonElement && back.isConnected && !back.disabled) back.focus();
  }, [busy]);

  // What a change did takes focus only when focus was lost with the dialog or form that went (the
  // button that started it is gone): never pulled from wherever you have moved since.
  // Checked once the line is shown (a form closing after the apply shows it a render later).
  const focusedFor = useRef<Said | null>(null);
  useEffect(() => {
    if (outcome === null || said.current === null || focusedFor.current === outcome) return;
    focusedFor.current = outcome;
    const active = document.activeElement;
    if (active === null || active === document.body || !active.isConnected) said.current.focus();
  }, [outcome, open]);

  const run = (tool: ToolId) => {
    if (!paneActive || busy !== null || !tools.includes(tool)) return;
    // A key the person may not use says why, instead of doing nothing.
    if (denied !== null) {
      setOutcome({ message: denied, tone: "warn" });
      return;
    }
    // Every other tool would replace the editor and its unsaved text: say why not (Ruling R41).
    if (open === "edit" && unsaved.current && tool !== "edit" && tool !== "nodeShell") {
      setUnsavedNote(true);
      return;
    }
    setError(null);
    setOutcome(null);
    setForwardId(null);
    if (tool === "edit" || tool === "scale" || tool === "rollback") opener.current = document.activeElement;
    switch (tool) {
      case "edit":
        setOpen("edit");
        onEditing();
        return;
      case "scale":
      case "rollback":
        setOpen(tool);
        return;
      case "nodeShell":
        onNodeShell?.(row, row.name);
        return;
      case "portForward":
        forwardGeneration.current = generation.current;
        setOpen("forward");
        return;
      case "delete":
      case "evict":
        // Pin the row the user chose: a same-name replacement is refused at review (Plan 3 R28).
        setOpen(null);
        void request(tool, tool, { expected_uid: row.uid });
        return;
      default:
        setOpen(null);
        void request(tool, tool);
    }
  };
  const runRef = useRef(run);
  runRef.current = run;
  const openRef = useRef(open);
  openRef.current = open;

  // Once the form or editor has gone, `Frame` has already used the opener (a child's layout effect
  // runs first): a later loss of focus is not sent back to it.
  useLayoutEffect(() => {
    if (open === null) opener.current = null;
  }, [open]);

  // A tool's key pressed on the row: run it once the details are open. Esc on the row over an
  // unsaved edit says why the details stayed open.
  useEffect(() => {
    if (intent?.tool === "unsaved") {
      if (openRef.current === "edit") setUnsavedNote(true);
      onIntentDone?.();
      return;
    }
    if (!intent || VIEW_INTENTS.has(intent.tool)) return;
    runRef.current(intent.tool as ToolId);
    onIntentDone?.();
  }, [intent, onIntentDone]);

  const close = useCallback(() => {
    setOpen(null);
    setError(null);
    setUnsavedNote(false);
  }, []);

  /**
   * Tool keys pressed inside the details (Ctrl+D and Ctrl+Del or Cmd+Backspace delete), never in a
   * field, the editor or a terminal. A held delete key reviews once.
   */
  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    if (e.defaultPrevented || isEditable(e.target)) return;
    const id = toolShortcut(e, keyedTools(tools));
    if (id === undefined) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.repeat && id === "delete") return;
    run(id as ToolId);
  };

  const firstRed = tools.findIndex((t) => t === "delete" || t === "evict");
  const buttons: ReactNode = tools.map((tool, i) => {
    // A delete review can restore its opener only while the button remains focusable.
    const reviewingDelete = tool === "delete" && busy === tool;
    const caps = isKeyed(tool) ? capsOf(tool) : [];
    return (
      <Fragment key={tool}>
        {i === firstRed && (i > 0 || kindKey === "pods") && <span className={s.sep} aria-hidden="true" />}
      <button
        type="button"
        className={`${s.btn}${tool === "delete" || tool === "evict" ? ` ${s.danger}` : ""}`}
        disabled={denied !== null || (busy !== null && !reviewingDelete) || (tool === "rollback" && noEarlier)}
        aria-describedby={why !== null && (denied !== null || (tool === "rollback" && noEarlier)) ? whyId : undefined}
        aria-disabled={reviewingDelete || undefined}
        aria-pressed={open === tool ? true : undefined}
        onClick={() => run(tool)}
      >
        {busy === tool ? "Reviewing…" : TOOL_LABEL[tool]}
        {caps.map((c) => (
          <span key={c} className={`${k.k} ${s.k}`} aria-hidden="true">
            {c}
          </span>
        ))}
      </button>
      </Fragment>
    );
  });

  // Under the tab bar: a scale or rollback form, why a change couldn't be planned, or what it did.
  let strip: ReactNode = null;
  if (open === "scale") {
    strip = (
      <ScaleForm
        name={row.name}
        initial={desiredReplicas(row)}
        busy={busy === "scale"}
        error={error}
        onCancel={close}
        onReview={(replicas) => void request("scale", "scale", { replicas }).then((applied) => applied && close())}
      />
    );
  } else if (open === "rollback") {
    strip = (
      <RollbackForm
        clusterId={row.cluster_id}
        namespace={row.namespace ?? ""}
        name={row.name}
        busy={busy === "rollback"}
        error={error}
        onCancel={close}
        onReview={(revision) => void request("rollback", "rollback", { revision }).then((applied) => applied && close())}
      />
    );
  } else if (error && open === null) {
    strip = (
      <p className={s.toolError} role="alert">
        {error}
      </p>
    );
  } else if (outcome && open === null) {
    strip = (
      <div
        className={s.outcomeRow}
        data-tone={outcome.tone}
        onMouseEnter={() => setHeld(true)}
        onMouseLeave={() => setHeld(false)}
        onFocus={() => setHeld(true)}
        onBlur={() => setHeld(false)}
      >
        <p ref={said} className={s.outcome} data-tone={outcome.tone} role="status" tabIndex={-1} data-focus-after="">
          {outcome.message}
        </p>
        {outcome.link && (
          <span className={s.outcomeActions}>
            <button type="button" className={s.btn} onClick={() => goTo({ ...outcome.link!, clusterId: row.cluster_id })}>
              Open Job
            </button>
          </span>
        )}
        {outcome.forward && (
          <span className={s.outcomeActions}>
            <CopyButton text={outcome.forward.address} label="Copy address" className={s.btn} />
            <button
              type="button"
              className={s.btn}
              disabled={stopping}
              onClick={() => {
                setStopping(true);
                stopForward(outcome.forward!.id).catch(() => { refusedByLock.current = false; setError("That port-forward could not be stopped. Try again from the port-forwards menu."); }).finally(() => setStopping(false));
              }}
            >
              Stop
            </button>
          </span>
        )}
      </div>
    );
  }

  // The port-forward dialog: a start that finishes after you moved to another object is not said here
  // (the forward itself is listed in the top bar either way).
  const dialog: ReactNode =
    open === "forward" && (kindKey === "pods" || kindKey === "services") ? (
      <ForwardDialog
        target={{
          clusterId: row.cluster_id,
          namespace: row.namespace ?? "",
          kind: kindKey === "pods" ? "pod" : "service",
          name: row.name,
          version: textColumn(row, "resource_version") ?? "",
        }}
        onCancel={close}
        onStarted={(forward) => {
          if (forwardGeneration.current !== generation.current) return;
          setOpen(null);
          // In the list at once, so one that ends before the first poll still counts as stopped.
          queryClient.setQueryData<ForwardOut[]>(PORT_FORWARDS_KEY, (old) => [...(old ?? []).filter((f) => f.id !== forward.id), forward]);
          forwardSeen.current = true;
          setForwardId(forward.id);
          setOutcome({
            message: `Forwarding port ${forward.remote_port} of ${forward.kind} ${forward.name}. ${forward.published ? `Open http://${forward.address} on this computer.` : `Open it on the machine running OmniKrux, at ${forward.address}.`}`,
            tone: "ok",
            forward,
          });
        }}
      />
    ) : null;

  /** The YAML tab while editing; null otherwise. */
  const editor = (live: string | undefined): ReactNode => {
    // A refetch that fails must not unmount the editor and throw the typing away: keep the last text.
    if (open !== "edit") shownYaml.current = baseYaml.current = undefined;
    else if (live !== undefined) {
      shownYaml.current = live;
      baseYaml.current ??= live;
    }
    const yaml = shownYaml.current;
    return open === "edit" && yaml !== undefined ? (
      <YamlEditor
        yaml={yaml}
        label={`Edit ${row.kind} YAML`}
        busy={busy === "edit"}
        error={error}
        notice={unsavedNote ? UNSAVED_EDIT : null}
        onChanged={(changed) => {
          unsaved.current = changed;
        }}
        onDiscard={close}
        onReview={(text) => {
          setUnsavedNote(false);
          void request("edit", "edit", { yaml: text, base: baseYaml.current }).then((applied) => applied && close());
        }}
      />
    ) : null;
  };

  return {
    buttons,
    strip: (
      <>
        {why !== null && <p id={whyId} className={s.why}>{why}</p>}
        {strip}
        {dialog}
      </>
    ),
    editor,
    onKey,
    /**
     * The YAML editor is open: nothing may switch away from the YAML tab by key (it is shown only
     * there, so the unsaved text would go with it). Ruling R36.
     */
    editing: open === "edit",
    /** Esc inside the details over an unsaved edit: say why they stay open. */
    unsavedEscape: () => setUnsavedNote(true),
    /** Where focus goes back when the open form or editor closes itself. */
    opener,
  };
}
