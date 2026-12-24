import { useCan } from "../../api/useCan";
import { useEffect, useId, useRef, useState } from "react";
import { markAlertForm } from "../alerts/rules/formSessions";
import { useQueryClient } from "@tanstack/react-query";
import { ChangedNotice, GoneNotice, isChanged, isGone, useLastSeen } from "../../api/Changed";
import { failure, HttpError } from "../../api/http";
import { OwnerRuleLines, waitsForClusterRules } from "../alerts/reviews/OwnerRuleLines";
import { deleteGroup, groupDeleteReview, listGroups, updateGroup } from "../api/client";
import { invalidateMonitoring, useGroups, useProjects, useSourceHealth } from "../api/hooks";
import type { GroupDeleteReviewOut, GroupOut, HealthOut, ProjectOut } from "../api/types";
import { takeHeadingFocus } from "../dashboards/create/arrival";
import { OwnerDashboards } from "../dashboards/OwnerDashboards";
import { DeleteReviewDialog } from "../DeleteReviewDialog";
import { EditableName } from "../EditableName";
import { MadeBy } from "../MadeBy";
import { escapeCloses } from "../focus";
import { ageNote, projectDot, stateOf } from "../home/ProjectCard";
import type { MonitoringPageProps } from "../MonitoringApp";
import { MONITORING_HOME, type MonitoringView } from "../shell/tabState";
import { ExportButton, ImportButton } from "../transfer/ExportButton";
import { toldApart } from "../projects/ProjectDeleteReview";
import { ProjectPicker } from "./GroupForm";
import s from "./GroupPage.module.css";

/** A member's health: down when any of its sources is down, up when all are up, else unknown. A reading gone stale is never shown as current. */
function memberHealth(p: ProjectOut, health: Record<string, HealthOut> | undefined): "up" | "down" | "unknown" {
  const now = Date.now();
  if (p.links.some((l) => ageNote(health?.[l.source_id]?.checked_at ?? null, now) !== null)) return "unknown";
  const states = p.links.map((l) => stateOf(health?.[l.source_id]));
  if (states.includes("down")) return "down";
  return states.length > 0 && states.every((x) => x === "up") ? "up" : "unknown";
}

/** The panel behind Edit projects: tick the projects the group combines, then Save. */
/** `gone`: someone else deleted the group while this was open; `onGone` closes the panel and leaves the page. */
function EditProjects({ group, tabId, gone: goneProp, onDone, onGone }: { group: GroupOut; tabId: string; gone: boolean; onDone(): void; onGone(): void }) {
  const client = useQueryClient();
  const projects = useProjects();
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set(group.project_ids));
  // The list's stamp as it was when the panel opened (or last loaded): a background refresh never moves it.
  const [shown, setShown] = useState(group.version);
  // The saved ticks as opened (or last loaded): what "typed something" is measured against, so a refresh by someone else's save is not a change of mine.
  const [base, setBase] = useState(group.project_ids);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [deleted, setDeleted] = useState(false);
  const gone = deleted || goneProp;
  const first = useRef<HTMLFormElement>(null);
  // Ticks that differ from the saved ones hold the tab (and keep this page even if the group is deleted meanwhile).
  const formId = useId();
  const changed = picked.size !== base.length || base.some((id) => !picked.has(id));
  useEffect(() => {
    markAlertForm(tabId, formId, changed ? { title: group.name, page: "group", id: group.id } : null);
    return () => markAlertForm(tabId, formId, null);
  }, [tabId, formId, changed, group.name, group.id]);
  const cancel = useRef<HTMLButtonElement>(null);
  // The first project, or Cancel when there are none to tick: the button that opened this is gone.
  useEffect(() => { (first.current?.querySelector("input") ?? cancel.current)?.focus(); }, [projects.data?.length]);

  const save = async (version: string | undefined = shown) => {
    if (busy || gone || !projects.data) return;
    setBusy(true);
    setError(null);
    try {
      const project_ids = projects.data.filter((p) => picked.has(p.id)).map((p) => p.id);
      await updateGroup(group.id, { project_ids, ...(version !== undefined ? { version } : {}) });
      await invalidateMonitoring(client);
      onDone();
    } catch (err) {
      if (isGone(err)) setDeleted(true); else setError(err);
      setBusy(false);
    }
  };
  /** The saved list as it is now (read fresh, not from the page's last refresh). */
  const saved = async () => {
    await invalidateMonitoring(client);
    const now = (await listGroups()).find((g) => g.id === group.id);
    if (!now) throw new HttpError(404, "This group is gone.");
    return now;
  };
  /** The saved list, shown in place of what was ticked. */
  const loadSaved = async () => {
    setBusy(true);
    try {
      const now = await saved();
      setPicked(new Set(now.project_ids));
      setBase(now.project_ids);
      setShown(now.version);
      setError(null);
    } catch (err) { if (isGone(err)) setDeleted(true); else setError(err); }
    setBusy(false);
  };
  /** Keep what was ticked: save it against the list as it is now. */
  const keepMine = async () => {
    setBusy(true);
    let version: string | undefined;
    try { version = (await saved()).version; } catch (err) { if (isGone(err)) setDeleted(true); else setError(err); setBusy(false); return; }
    setBusy(false);
    await save(version);
  };

  // Once the group is gone, every way out (Close, Cancel, Escape) leaves the page: it has nothing left to show.
  const closeGone = () => { markAlertForm(tabId, formId, null); void invalidateMonitoring(client); onGone(); };
  const leave = gone ? closeGone : onDone;
  return (
    <form ref={first} className={s.panel} onSubmit={(e) => e.preventDefault()} onKeyDown={escapeCloses(leave, busy)}>
      {projects.isError && !projects.data && <p className={s.bad} role="alert">{failure(projects.error)}</p>}
      {projects.data && (
        <ProjectPicker projects={projects.data} picked={picked} legend="Pick the projects"
          onToggle={(id, on) => setPicked((cur) => { const next = new Set(cur); if (on) next.add(id); else next.delete(id); return next; })} />
      )}
      <ChangedNotice error={gone ? null : error} busy={busy} onLoad={() => void loadSaved()} onKeep={() => void keepMine()} />
      <GoneNotice on={gone} onClose={closeGone} />
      {error !== null && !isChanged(error) && <p className={s.bad} role="alert">{failure(error, "try again")}</p>}
      <div className={s.actions}>
        <button type="button" className={s.primary} aria-disabled={busy || gone || !projects.data || undefined} onClick={() => void save()}>{busy ? "Saving…" : "Save"}</button>
        <button ref={cancel} type="button" className={s.secondary} aria-disabled={busy || undefined} onClick={() => { if (!busy) leave(); }}>Cancel</button>
      </div>
    </form>
  );
}

const STALE_REVIEW = "Something changed since the review. Review it again.";

export default function GroupPage({ view, tabId, nav, openInNewTab, leaveDeleted }: MonitoringPageProps) {
  const operator = useCan("monitoring", "operator");
  const admin = useCan("monitoring", "admin");
  const id = view.page === "group" ? view.id : "";
  const client = useQueryClient();
  const groups = useGroups();
  const projects = useProjects();
  const healthQuery = useSourceHealth();
  const editButton = useRef<HTMLButtonElement>(null);
  const deleteButton = useRef<HTMLButtonElement>(null);
  const wasEditing = useRef(false);
  const [editing, setEditing] = useState(false);
  useEffect(() => setEditing(false), [id]); // another group in this tab never inherits an open panel
  const [review, setReview] = useState<GroupDeleteReviewOut | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pageError, setPageError] = useState<string | null>(null);

  useEffect(() => {
    if (!editing && wasEditing.current) editButton.current?.focus();
    wasEditing.current = editing;
  }, [editing]);

  // Deleted by someone else while Edit projects is open: the panel stays, with what was ticked.
  const { seen: group, gone: groupGone } = useLastSeen(groups.data?.find((g) => g.id === id), editing);
  // Back here after one of its dashboards was deleted: the keyboard goes to the group's name.
  const loaded = !!group;
  useEffect(() => {
    if (loaded && takeHeadingFocus("group", id)) document.getElementById("monitoring-group-title")?.focus({ preventScroll: true });
  }, [loaded, id]);
  if (!group) {
    if (groups.isError && !groups.data) {
      return (
        <section className={s.page}>
          <div className={s.note} role="alert">
            <p>{failure(groups.error, "try again")}</p>
            <button type="button" className={s.secondary} onClick={() => void groups.refetch()}>Try again</button>
          </div>
        </section>
      );
    }
    return <section className={s.page} aria-busy="true"><p className={s.note} role="status">Loading group…</p></section>;
  }

  const byId = new Map((projects.data ?? []).map((p) => [p.id, p]));
  const members = group.project_ids.flatMap((pid) => byId.get(pid) ?? []);

  const open = (target: MonitoringView, e: { ctrlKey: boolean; metaKey: boolean }) =>
    e.ctrlKey || e.metaKey ? openInNewTab(target) : nav.navigate(target, "push");

  const rename = async (name: string) => {
    await updateGroup(group.id, { name });
    await invalidateMonitoring(client);
  };

  // What deleting it takes (its dashboards) is read first; the delete carries that review's token.
  const askDelete = async () => {
    setPageError(null);
    setError(null);
    try {
      setReview(await groupDeleteReview(group.id));
    } catch (err) {
      setPageError(failure(err));
    }
  };

  /** After a cluster rule's removal: the review is read again; a read that fails says so in the dialog. */
  const rereadReview = async () => {
    try {
      setReview(await groupDeleteReview(group.id));
      setError(null);
    } catch (err) {
      setError(`${STALE_REVIEW} ${failure(err, "try again")}`);
    }
  };

  const confirmDelete = async () => {
    if (busy || !review) return;
    setBusy(true);
    setError(null);
    try {
      await deleteGroup(group.id, review.token);
      // Joins a Home tab that is open already, as a deleted project does.
      if (leaveDeleted) leaveDeleted();
      else nav.navigate(MONITORING_HOME, "replace");
      void invalidateMonitoring(client);
    } catch (err) {
      setBusy(false);
      if (err instanceof HttpError && err.status === 409) {
        setError(STALE_REVIEW);
        try {
          setReview(await groupDeleteReview(group.id));
        } catch (again) {
          setError(`${STALE_REVIEW} ${failure(again, "try again")}`);
        }
      } else {
        setError(failure(err, "try again"));
      }
    }
  };

  return (
    <section className={s.page} aria-labelledby="monitoring-group-title">
      <header className={s.head}>
        <EditableName key={group.id} name={group.name} titleId="monitoring-group-title" onRename={admin ? rename : undefined} />
        <p className={s.sub}>{members.length === 1 ? "1 project" : `${members.length} projects`} <MadeBy kind="group" id={group.id} /></p>
      </header>

      <section aria-labelledby="monitoring-group-projects" className={s.section}>
        <h2 id="monitoring-group-projects" className={s.heading}>Projects</h2>
        {!projects.data && group.project_ids.length > 0 ? (
          projects.isError ? <p className={s.bad} role="alert">{failure(projects.error)}</p> : <p className={s.muted}>Loading the projects…</p>
        ) : members.length === 0 ? <p className={s.muted}>No projects in this group yet. Use Edit projects to add some.</p> : (
          <ul className={s.shortcuts} aria-label="Projects in this group">
            {members.map((p) => (
              <li key={p.id}>
                <button type="button" className={s.shortcut} data-health={memberHealth(p, healthQuery.data)}
                  aria-describedby={memberHealth(p, healthQuery.data) === "down" ? `member-${p.id}-trouble` : undefined}
                  onClick={(e) => open({ page: "project", id: p.id }, e)}>
                  <span aria-hidden="true">↗</span>
                  <i className={s.dot} style={{ background: projectDot(p) }} aria-hidden="true" />
                  {p.name}
                  <i className={s.healthDot} aria-hidden="true" />
                  <span className={s.healthWord}>{{ up: "up", down: "down", unknown: "not checked" }[memberHealth(p, healthQuery.data)]}</span>
                </button>
                {memberHealth(p, healthQuery.data) === "down" && <span id={`member-${p.id}-trouble`} hidden>A source of this project is down.</span>}
              </li>
            ))}
          </ul>
        )}
        {editing ? <EditProjects key={group.id} group={group} tabId={tabId} gone={groupGone} onDone={() => setEditing(false)}
          onGone={() => { setEditing(false); if (leaveDeleted) leaveDeleted(); else nav.navigate(MONITORING_HOME, "replace"); }} /> : admin && (
          <button ref={editButton} type="button" className={s.secondary} onClick={() => setEditing(true)}>Edit projects</button>
        )}
      </section>

      <section aria-labelledby="monitoring-group-dashboards" className={s.section}>
        <div className={s.headRow}>
          <h2 id="monitoring-group-dashboards" className={s.heading}>Dashboards</h2>
          <ExportButton kind="group" id={group.id} label="Export group" name={group.name} />
          <ImportButton off={!operator} onOpen={(e) => open({ page: "import", target: { kind: "group", id: group.id } }, e)} />
        </div>
        <OwnerDashboards owner={{ kind: "group", id: group.id, name: group.name }} tabId={tabId} nav={nav} openInNewTab={openInNewTab} />
      </section>

      <footer className={s.foot}>
        {pageError && <p className={s.bad} role="alert">{pageError}</p>}
        {admin && <button ref={deleteButton} type="button" className={s.dangerQuiet} onClick={() => void askDelete()}>Delete group…</button>}
      </footer>

      {review && (
        <DeleteReviewDialog title={`Delete group ${group.name}?`} action="Delete group" busy={busy} blocked={waitsForClusterRules(review)} error={error} restoreFocusTo={deleteButton}
          onCancel={() => { if (!busy) { setReview(null); setError(null); } }} onConfirm={() => void confirmDelete()}>
          <p>{group.project_ids.length === 0 ? "It has no projects." : "Its projects stay as they are."}</p>
          {review.dashboards.length > 0 && <p>Its dashboards go with it: {review.dashboards.map((d) => d.title).join(", ")}.</p>}
          <OwnerRuleLines alertRules={toldApart(review.alert_rules)} clusterRules={toldApart(review.cluster_rules)} owner={{ kind: "group", id: group.id }}
            clusterOf={(pid) => byId.get(pid)?.cluster_name ?? null} fallbackCluster="a cluster"
            onOpenRule={(rule) => nav.navigate({ page: "alerts", rule }, "replace")} onReviewed={rereadReview} />
        </DeleteReviewDialog>
      )}
    </section>
  );
}
