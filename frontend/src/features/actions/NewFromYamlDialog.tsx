import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";
import { failure, postJson } from "../../api/http";
import type { Cluster, KindInfo, Link } from "../../api/types";
import { DialogShell } from "../dock/ConfirmDialog";
import cd from "../dock/ConfirmDialog.module.css";
import { ProviderBadge, knownProvider } from "../territories/ProviderBadge";
import ad from "./ActionDialog.module.css";
import { countDocuments, EMPTY_YAML, templateFor } from "./newYaml";
import { EDITOR_UNAVAILABLE, loadCodeMirror, type MountedEditor } from "./lazyCodeMirror";
import { ProductionChip } from "./ClusterLock";
import { ReasonField } from "./ReasonField";
import { ReviewWait } from "./ReviewWait";
import { discardPlans, useActions } from "./useActions";
import s from "./NewFromYamlDialog.module.css";

interface Row {
  kind: string;
  name: string;
  namespace: string | null;
  kind_key: string | null;
  state: "ready" | "exists" | "problem";
  message: string | null;
  plan_id: string | null;
  needs_reason?: boolean;
  number?: number;
  document?: string | null;
}

// waiting: asked, not created yet (a production change waits for a second person).
type Outcome = "created" | "waiting" | "failed" | "notCreated";

// Text not created yet, kept if the dialog goes without "Cancel" (a link, another view). In
// memory only: a pasted Secret never reaches the browser's storage.
let draft: string | null = null;

const TAG = { ready: "will be created", exists: "refused", problem: "problem", created: "created", waiting: "waiting for approval", failed: "failed", notCreated: "not created" };
const nameOf = (row: Row) => `${row.kind} ${row.name}`.trim();
const createLabel = (n: number) => (n === 0 ? "Nothing to create" : `Create ${n} ${n === 1 ? "resource" : "resources"}`);

export function NewFromYamlDialog({ clusters, clusterId, namespace, namespacesOf, from, onOpen, onClose }: {
  clusters: readonly Cluster[];
  /** The cluster in view; null when several are, and one has to be chosen. */
  clusterId: string | null;
  namespace: string;
  namespacesOf: (clusterId: string) => readonly string[];
  /** The kind whose template to start from; null for an empty editor. */
  from: KindInfo | null;
  /** Goes to an object; `edit` opens its Edit YAML. */
  onOpen: (target: Link & { clusterId: string }, edit: boolean) => void;
  onClose: () => void;
}) {
  const id = useId();
  const { apply } = useActions();
  const [start] = useState(() => draft ?? (from ? templateFor(from) : EMPTY_YAML));
  const [restored] = useState(() => draft !== null);
  const text = useRef(start);
  const [changed, setChanged] = useState(restored);
  const [documents, setDocuments] = useState(() => countDocuments(start));
  const [cluster, setCluster] = useState(clusterId ?? "");
  const [ns, setNs] = useState(namespace);
  const [rows, setRows] = useState<Row[] | null>(null);
  const [outcomes, setOutcomes] = useState<{ state: Outcome; message: string | null }[] | null>(null);
  const [reviewing, setReviewing] = useState(false);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [kept, setKept] = useState(false);
  const [reason, setReason] = useState("");
  const [editorState, setEditorState] = useState<"loading" | "ready" | "failed">("loading");
  const host = useRef<HTMLDivElement>(null);
  const editorRef = useRef<MountedEditor | null>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const primary = useRef<HTMLButtonElement>(null);
  const busyRef = useRef(false);
  // Reviews made and not yet applied; closed on the server when they leave the screen.
  const open = useRef(new Set<string>());
  const alive = useRef(true);
  const dropPlans = () => {
    discardPlans(open.current);
    open.current.clear();
  };
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      dropPlans();
    };
  }, []);

  const chosen = clusters.find((c) => c.id === cluster);
  const writing = rows === null;
  const ready = rows?.filter((r) => r.state === "ready") ?? [];
  const asks = ready.some((r) => r.needs_reason);
  const reasonOk = !asks || reason.trim() !== "";

  const review = async () => {
    if (rows || !chosen || editorState !== "ready" || busyRef.current) return;
    busyRef.current = true;
    setReviewing(true);
    setError(null);
    try {
      const out = await postJson<{ rows: Row[] }>("/api/actions/create-review", { cluster_id: cluster, namespace: ns.trim() || null, yaml: text.current });
      const plans = out.rows.flatMap((r) => r.plan_id ?? []);
      if (!alive.current) discardPlans(plans);
      else {
        plans.forEach((p) => open.current.add(p));
        setRows(out.rows);
      }
    } catch (err) {
      if (alive.current) setError(failure(err, "review the YAML"));
    }
    busyRef.current = false;
    if (alive.current) setReviewing(false);
  };

  const create = async () => {
    if (!rows || outcomes || ready.length === 0 || !reasonOk || busyRef.current) return;
    busyRef.current = true;
    setCreating(true);
    const done: { state: Outcome; message: string | null }[] = [];
    let stopped = false;
    for (const row of rows) {
      if (row.state !== "ready" || stopped) {
        done.push({ state: "notCreated", message: row.state === "ready" ? null : row.message });
        continue;
      }
      try {
        open.current.delete(row.plan_id!); // an apply uses the review up, whatever the outcome
        const out = await apply(row.plan_id!, undefined, row.needs_reason ? reason : undefined);
        done.push({ state: out.outcome === "pending" ? "waiting" : "created", message: out.message });
      } catch (err) {
        done.push({ state: "failed", message: failure(err, "create it") });
        stopped = true;
      }
    }
    dropPlans();
    if (done.every((d) => d.state === "created")) draft = null;
    busyRef.current = false;
    setOutcomes(done);
    setCreating(false);
  };

  const back = () => {
    dropPlans();
    setRows(null);
    setOutcomes(null);
  };
  const cancel = () => {
    draft = null;
    onClose();
  };
  // Esc and a click outside never throw typed text away: only a button does.
  const dismiss = () => {
    if (outcomes) onClose();
    else if (changed) {
      setKept(true);
      cancelRef.current?.focus();
    } else onClose();
  };
  const follow = (row: Row, edit: boolean) => {
    onClose();
    onOpen({ clusterId: cluster, kind_key: row.kind_key!, namespace: row.namespace, name: row.name }, edit);
  };

  const keys = useRef({ review });
  keys.current = { review };
  useEffect(() => {
    if (!writing) return;
    let editor: MountedEditor | null = null;
    let gone = false;
    setEditorState("loading");
    loadCodeMirror().then(
      (cm) => {
        if (gone || !host.current) return;
        editor = cm.editor(host.current, text.current, (next) => {
          text.current = next;
          const differs = restored || next !== start;
          draft = differs ? next : null;
          setChanged(differs);
          setDocuments(countDocuments(next));
          setKept(false);
          setError(null);
        }, "YAML to create", { onSubmit: () => void keys.current.review(), onLeave: () => primary.current?.focus() });
        editorRef.current = editor;
        setEditorState("ready");
      },
      () => { if (!gone) setEditorState("failed"); },
    );
    return () => {
      gone = true;
      editorRef.current = null;
      editor?.destroy();
    };
  }, [writing]);
  // The plan is for the text that was sent: it cannot change under a review being read.
  useEffect(() => editorRef.current?.setReadOnly(reviewing), [reviewing]);
  useEffect(() => {
    if (editorState === "ready" && writing) editorRef.current?.focus();
  }, [editorState]);
  useEffect(() => {
    if (!writing) (primary.current && !primary.current.disabled ? primary : cancelRef).current?.focus();
  }, [writing, outcomes]);

  // The editor handles its own Esc and Ctrl+Enter: neither reaches the dialog's.
  const onEditorKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape" || (e.key === "Enter" && (e.ctrlKey || e.metaKey))) e.stopPropagation();
  };

  const created = outcomes?.filter((o) => o.state === "created").length ?? 0;
  const waiting = outcomes?.filter((o) => o.state === "waiting").length ?? 0;
  const failedAt = outcomes?.findIndex((o) => o.state === "failed") ?? -1;
  const title = outcomes ? (failedAt >= 0 ? "Creating stopped" : waiting > 0 ? "Waiting for approval" : "Created") : rows ? "Review what will be created" : "New from YAML";

  return createPortal(
    <DialogShell provider={chosen?.provider ?? "onprem"} role="dialog" busy={creating} onCancel={dismiss}
      onConfirm={outcomes ? undefined : () => void (writing ? review() : create())}
      first={cancelRef} labelledBy={`${id}-title`} className={`${ad.dialog} ${s.dialog}`}>
      {chosen && <div className={cd.where}>
        <ProviderBadge provider={knownProvider(chosen.provider)} />
        <span className={ad.path}>{chosen.name}{writing && ns.trim() && <><span className={ad.sep}> / </span>{ns.trim()}</>}</span>
      </div>}
      <h2 id={`${id}-title`} className={cd.title}>{title}</h2>
      {chosen?.environment === "production" && !outcomes && <p className={ad.production}><ProductionChip /> This is a production cluster.</p>}

      <div className={ad.scroll}>
      {writing ? <>
        <div className={s.fields}>
          {clusters.length > 1 && <label>Cluster
            <select className={ad.input} value={cluster} disabled={reviewing} onChange={(e) => setCluster(e.target.value)}>
              <option value="" disabled>Choose a cluster</option>
              {clusters.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </label>}
          <label>Namespace for documents without one
            <input className={ad.input} list={`${id}-ns`} value={ns} disabled={reviewing} maxLength={63} spellCheck={false} autoComplete="off" onChange={(e) => setNs(e.target.value)} />
            <datalist id={`${id}-ns`}>{namespacesOf(cluster).map((n) => <option key={n} value={n} />)}</datalist>
          </label>
        </div>
        {restored && <p className={s.hint}>This is the YAML you had not created yet. Cancel discards it.</p>}
        {editorState === "loading" && <p className={s.hint} role="status">Loading the editor…</p>}
        {editorState === "failed" && <p className={cd.error} role="alert">{EDITOR_UNAVAILABLE}</p>}
        <div ref={host} className={`${s.editor} mono`} hidden={editorState !== "ready"} onKeyDown={onEditorKey} />
        <p className={s.hint} role="status">
          {kept ? "Your YAML is still here. Cancel discards it." : `${documents} ${documents === 1 ? "document" : "documents"} found. Nothing is created until you review and confirm.`}
        </p>
        {error && <p className={cd.error} role="alert">{error}</p>}
      </> : <>
        <p className={s.summary} role="status">
          {outcomes ? <>
            <strong>{created} of {rows.length}</strong> created.
            {waiting > 0 && ` ${waiting} waiting for a second person to approve.`}
            {failedAt >= 0 && ` Creating stopped at ${nameOf(rows[failedAt])}. Nothing is rolled back: what was created stays.`}
          </> : creating ? "Creating…" : <>
            <strong>{ready.length} of {rows.length}</strong> can be created.
          </>}
        </p>
        <ul className={s.rows}>
          {rows.map((row, i) => {
            const state = outcomes?.[i].state ?? row.state;
            const message = outcomes ? outcomes[i].message : row.message;
            return <li key={i} className={s.row} data-state={state}>
              <span className={s.shape} aria-hidden="true" />
              <span className={s.name}>
                {row.state === "problem" && row.number ? `Document ${row.number}: ` : ""}<b>{row.kind}</b> {row.name}<small>{row.namespace ?? (row.kind_key ? "cluster-wide" : "")}</small>
              </span>
              <span className={s.tag}>{TAG[state]}</span>
              {message && state !== "created" && <p>{message}</p>}
              {row.document && <details className={s.doc}><summary>Show the document</summary><pre aria-label={`Document ${row.number ?? i + 1}`}>{row.document}</pre></details>}
              {row.state === "exists" && <p><button type="button" className={s.link} disabled={creating} onClick={() => follow(row, row.kind_key !== "secrets")}>
                {row.kind_key === "secrets" ? `Open ${nameOf(row)}` : `Open the Edit YAML of ${nameOf(row)}`}
              </button></p>}
              {state === "created" && <p><button type="button" className={s.link} disabled={creating} onClick={() => follow(row, false)}>Open {nameOf(row)}</button></p>}
            </li>;
          })}
        </ul>
        {asks && !outcomes && <ReasonField value={reason} onChange={setReason} onEnter={() => void create()} disabled={creating} />}
      </>}
      </div>

      <div className={`${ad.actions} ${s.footer}`}>
        {!writing && (outcomes === null || failedAt >= 0) && <button type="button" className={`${ad.btn} ${ad.again}`} onClick={back} disabled={creating}>Back to the YAML</button>}
        <button ref={cancelRef} type="button" className={ad.btn} onClick={outcomes ? onClose : cancel} disabled={creating}>{outcomes ? "Close" : "Cancel"}</button>
        {writing && reviewing && <ReviewWait className={s.wait} />}
        {writing && <button ref={primary} type="button" className={`${ad.btn} ${ad.go}`} onClick={() => void review()} disabled={reviewing || !chosen || editorState !== "ready"}>
          {reviewing ? "Reviewing…" : "Review"}
        </button>}
        {!writing && !outcomes && <button ref={primary} type="button" className={`${ad.btn} ${ad.go}`} onClick={() => void create()} disabled={creating || ready.length === 0 || !reasonOk}>
          {createLabel(ready.length)}
        </button>}
      </div>
    </DialogShell>,
    document.body,
  );
}
