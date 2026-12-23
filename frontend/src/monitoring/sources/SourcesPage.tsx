import { useCan } from "../../api/useCan";
import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure, HttpError } from "../../api/http";
import { deleteSource, sourceDeleteReview, testSource } from "../api/client";
import { invalidateMonitoring, useSourceHealth, useSources } from "../api/hooks";
import type { HealthOut, SourceDeleteReviewOut, SourceOut } from "../api/types";
import { ageNote, stateOf } from "../home/ProjectCard";
import { GrafanaConnections } from "../transfer/GrafanaConnections";
import type { MonitoringPageProps } from "../MonitoringApp";
import type { MonitoringView } from "../shell/tabState";
import { SourceDeleteReview } from "./SourceDeleteReview";
import { useLastSeen } from "../../api/Changed";
import { CA_UNUSED, SourceForm, savedAfterFailedTest } from "./SourceForm";
import { sourceTypeLabel, stateWords, whereLabel } from "./sourceLabels";
import { MadeBy } from "../MadeBy";
import s from "./SourcesPage.module.css";

const UNKNOWN: HealthOut = { state: "unknown", message: null, version: null, checked_at: null };
const STALE_REVIEW = "Something changed since the review. Review it again.";

type Editing = { kind: "new" } | { kind: "edit"; id: string } | null;
type TestState = { ok: boolean; text: string } | "busy";

/** The Test button of a stored source: its answer in words, kept per source. */
function useSourceTests() {
  const client = useQueryClient();
  const [tests, setTests] = useState<Record<string, TestState>>({});
  const run = async (x: SourceOut) => {
    setTests((t) => ({ ...t, [x.id]: "busy" }));
    try {
      const out = await testSource(x.id);
      setTests((t) => ({ ...t, [x.id]: out.ok
        ? { ok: true, text: `Connected · version ${out.version ?? "unknown"}` }
        : { ok: false, text: out.message ?? "The source didn't answer. Check the address and sign-in, then test again." } }));
      void invalidateMonitoring(client);
    } catch (err) {
      setTests((t) => ({ ...t, [x.id]: { ok: false, text: failure(err, "test again") } }));
    }
  };
  const clear = (id: string) => setTests((t) => { const { [id]: _gone, ...rest } = t; return rest; });
  return { tests, run, clear };
}

/** Delete… for a stored source: the review, the confirm, and a stale review read again. */
function useSourceDelete(sources: SourceOut[] | undefined, afterDelete: (id: string) => void) {
  const client = useQueryClient();
  const opener = useRef<HTMLElement | null>(null);
  const [review, setReview] = useState<{ id: string; data: SourceDeleteReviewOut } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pageError, setPageError] = useState<string | null>(null);

  const ask = async (x: SourceOut, from: HTMLElement) => {
    opener.current = from;
    setPageError(null);
    setError(null);
    try {
      setReview({ id: x.id, data: await sourceDeleteReview(x.id) });
    } catch (err) {
      setPageError(failure(err));
    }
  };
  const confirm = async () => {
    if (!review || busy) return;
    setBusy(review.id);
    setError(null);
    try {
      await deleteSource(review.id, review.data.token);
      setReview(null);
      setBusy(null);
      await invalidateMonitoring(client);
      afterDelete(review.id);
    } catch (err) {
      setBusy(null);
      if (err instanceof HttpError && err.status === 409) {
        setError(STALE_REVIEW);
        try {
          setReview({ id: review.id, data: await sourceDeleteReview(review.id) });
        } catch (again) {
          setError(failure(again));
        }
      } else {
        setError(failure(err, "try again"));
      }
    }
  };
  const cancel = () => { setReview(null); setError(null); };
  // The list changes under the review (the source went elsewhere): there is nothing left to ask about.
  useEffect(() => {
    if (review && sources && !sources.some((x) => x.id === review.id)) setReview(null);
  }, [review, sources]);
  return { review, busy, error, pageError, opener, ask, confirm, cancel };
}

export default function SourcesPage({ nav, openInNewTab, tabId }: MonitoringPageProps) {
  const admin = useCan("monitoring", "admin");
  const sources = useSources();
  const healthQuery = useSourceHealth();
  const title = useRef<HTMLHeadingElement>(null);
  const [editing, setEditing] = useState<Editing>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const { tests, run: runTest, clear: clearTest } = useSourceTests();
  const del = useSourceDelete(sources.data, (id) => { setEditing((e) => (e?.kind === "edit" && e.id === id ? null : e)); returnFocus(); });

  /** Put the keyboard back where the user was working; if that is gone, on the page title. */
  const returnFocus = useCallback(() => {
    // After the form has closed and the page has drawn again.
    setTimeout(() => {
      const back = del.opener.current;
      (back && back.isConnected && !(back as HTMLButtonElement).disabled ? back : title.current)?.focus();
    }, 0);
  }, [del.opener]);

  const openForm = (next: Editing, from: HTMLElement) => { del.opener.current = from; setSaved(null); setEditing(next); };
  const closeForm = () => { setEditing(null); returnFocus(); };
  const savedForm = (done: SourceOut, info?: { failedTest: boolean }) => {
    clearTest(done.id);
    setSaved(info?.failedTest ? savedAfterFailedTest(done.name) : null);
    closeForm();
  };

  const list = sources.data;
  const health = healthQuery.data ?? {};
  // Until the first health read answers, a row says it is being read, not that nothing was checked.
  const reading = healthQuery.data === undefined && !healthQuery.isError;
  const found = editing?.kind === "edit" ? list?.find((x) => x.id === editing.id) : undefined;
  // A source someone else deleted stays in its open form, with the notice, until the form is closed.
  const { seen: editingSource, gone: editingGone } = useLastSeen(found, editing?.kind === "edit");

  return (
    <section className={s.page} aria-labelledby="monitoring-sources-title">
      <header className={s.head}>
        <h1 id="monitoring-sources-title" ref={title} tabIndex={-1} className={s.title}>Sources</h1>
        {admin && <button type="button" className={s.primary} disabled={editing !== null} onClick={(e) => openForm({ kind: "new" }, e.currentTarget)}>Add a source</button>}
      </header>

      {editing?.kind === "new" && (
        <SourceForm mode="save" closeOnEscape tabId={tabId} page="sources" onSaved={savedForm} onCancel={closeForm} />
      )}
      {editing?.kind === "edit" && editingSource && (
        <SourceForm key={editingSource.id} mode="save" closeOnEscape tabId={tabId} page="sources" initial={editingSource} gone={editingGone} onSaved={savedForm} onCancel={closeForm} />
      )}

      {saved && <p className={s.note} role="status">{saved}</p>}
      {del.pageError && <p className={s.note} role="alert">{del.pageError}</p>}
      {sources.isError && !list && (
        <div className={s.note} role="alert">
          <p>{failure(sources.error, "try again")}</p>
          <button type="button" className={s.secondary} onClick={() => void sources.refetch()}>Try again</button>
        </div>
      )}
      {!list && !sources.isError && <p className={s.note} role="status">Loading sources…</p>}
      {list && list.length === 0 && !editing && (
        <p className={s.empty}>No sources yet. Add one here or while setting up a project.</p>
      )}

      {list && list.length > 0 && (
        <ul className={s.list}>
          {list.map((x) => {
            const test = tests[x.id];
            return (
              <li key={x.id} className={s.row}>
                <div className={s.main}>
                  <span className={s.name}>{x.name}</span>
                  <span className={s.kind}>{sourceTypeLabel(x.type)}</span>
                  <span className={s.where} title={whereLabel(x)}>{whereLabel(x)}</span>
                  {x.installed_by_omnikrux && (
                    <span className={s.ours}>
                      <span className={s.chip}>Installed by OmniKrux</span>
                      {x.cluster_id && (
                        <button type="button" className={s.link} onClick={(e) => {
                          const target = { page: "tools", clusterId: x.cluster_id as string } as const;
                          if (e.ctrlKey || e.metaKey) openInNewTab(target);
                          else nav.navigate(target, "push");
                        }}>Monitoring tools</button>
                      )}
                    </span>
                  )}
                </div>
                <SourceFacts source={x} health={health[x.id] ?? UNKNOWN} reading={reading} />
                {admin && <div className={s.buttons}>
                  <button type="button" className={s.quiet} aria-label={`Test ${x.name}`} disabled={test === "busy"} onClick={() => { setSaved(null); void runTest(x); }}>
                    {test === "busy" ? "Testing…" : "Test"}
                  </button>
                  <button type="button" className={s.quiet} aria-label={`Edit ${x.name}`} onClick={(e) => openForm({ kind: "edit", id: x.id }, e.currentTarget)}>Edit</button>
                  <button type="button" className={s.quiet} aria-label={`Delete ${x.name}`} onClick={(e) => { setSaved(null); void del.ask(x, e.currentTarget); }}>Delete</button>
                </div>}
                {test && test !== "busy" && <p className={test.ok ? s.ok : s.bad} role="status">{test.text}</p>}
              </li>
            );
          })}
        </ul>
      )}

      <GrafanaConnections tabId={tabId} />

      {del.review && (
        <SourceDeleteReview review={del.review.data} busy={del.busy !== null} error={del.error} restoreFocusTo={del.opener}
          onCancel={del.cancel} onConfirm={() => void del.confirm()} />
      )}
    </section>
  );
}

/** A source's state and who uses it: the middle of a list row. */
function SourceFacts({ source: x, health: h, reading }: { source: SourceOut; health: HealthOut; reading: boolean }) {
  const state = reading ? "unknown" : stateOf(h);
  const age = state === "unknown" ? null : ageNote(h.checked_at, Date.now());
  const used = x.used_by.length > 0 ? `Used by ${x.used_by.map((p) => p.name).join(", ")}` : "Not used by a project";
  return (
    <div className={s.meta}>
      <span className={s.health} data-state={state} title={state === "down" ? (h.message ?? undefined) : undefined}>
        <i className={s.pip} aria-hidden="true" />{reading ? "Checking…" : stateWords(h, x.type)}{age ? ` · ${age}` : ""}
      </span>
      <span className={s.used} title={used}>{used}</span>
      {state === "down" && h.message && <span className={s.why}>{h.message}</span>}
    </div>
  );
}

/** What a stored secret reads as: never its value. */
const setWords = (has: boolean) => (has ? "set" : "not set");

/** How a source signs in, in words: the type, the names it sends, and whether each secret is set. */
function signInWords(x: SourceOut): string {
  if (x.reach === "cluster") return "Through the cluster's own connection";
  const a = x.auth;
  switch (a.type) {
    case "none": return "None";
    case "basic": return `Basic, as ${a.username ?? "no user"}, password ${setWords(a.has_password)}`;
    case "bearer": return `Bearer token, ${setWords(a.has_token)}`;
    case "api_key": return `API key in the ${a.header_name ?? "unnamed"} header, ${setWords(a.has_api_key)}`;
    case "mtls": return `Client certificate ${setWords(a.has_client_cert)}, key ${setWords(a.has_client_key)}`;
  }
}

/** One source's page: what it is and how it is reached, read first; Edit opens its form in place. */
export function SourcePage({ view, nav, tabId, openInNewTab }: MonitoringPageProps) {
  const admin = useCan("monitoring", "admin");
  const sources = useSources();
  const healthQuery = useSourceHealth();
  const { tests, run, clear } = useSourceTests();
  const id = view.page === "source" ? view.id : "";
  const editButton = useRef<HTMLButtonElement>(null);
  const [editing, setEditing] = useState(false);
  const { seen: source, gone: sourceGone } = useLastSeen(sources.data?.find((x) => x.id === id), editing);
  const [saved, setSaved] = useState<string | null>(null);
  const del = useSourceDelete(sources.data, () => nav.navigate({ page: "sources" }, "replace"));
  // Leaving the form puts the keyboard back on Edit, once the read view has drawn again.
  const wasEditing = useRef(false);
  useEffect(() => {
    if (!editing && wasEditing.current) editButton.current?.focus();
    wasEditing.current = editing;
  }, [editing]);
  if (!source && sources.isError && !sources.data) {
    return (
      <section className={s.page}>
        <div className={s.note} role="alert">
          <p>{failure(sources.error, "try again")}</p>
          <button type="button" className={s.secondary} onClick={() => void sources.refetch()}>Try again</button>
        </div>
      </section>
    );
  }
  if (!source) return <section className={s.page} aria-busy="true"><p className={s.note} role="status">Loading source…</p></section>;
  const test = tests[source.id];
  const reading = healthQuery.data === undefined && !healthQuery.isError;
  const health = healthQuery.data?.[source.id] ?? UNKNOWN;
  const state = reading ? "unknown" : stateOf(health);
  const age = state === "unknown" ? null : ageNote(health.checked_at, Date.now());
  const open = (target: MonitoringView, e: { ctrlKey: boolean; metaKey: boolean }) =>
    e.ctrlKey || e.metaKey ? openInNewTab(target) : nav.navigate(target, "push");
  const act = () => setSaved(null);
  const byAddress = source.reach === "url";
  const caUnused = byAddress && source.has_ca && /^http:/i.test(source.url ?? "");
  return (
    <section className={s.page} aria-labelledby="monitoring-source-title">
      <header className={s.sourceHead}>
        <h1 id="monitoring-source-title" tabIndex={-1} className={s.title}>{source.name}</h1>
        <p className={s.sub}>
          {`${sourceTypeLabel(source.type)}, ${byAddress ? "reached by its address" : `reached inside ${source.cluster_name ?? "a cluster OmniKrux no longer knows"}`}`}{" "}
          <MadeBy kind="source" id={source.id} />
        </p>
        {source.installed_by_omnikrux && (
          <span className={s.ours}>
            <span className={s.chip}>Installed by OmniKrux</span>
            {source.cluster_id && (
              <button type="button" className={s.link} onClick={(e) => open({ page: "tools", clusterId: source.cluster_id as string }, e)}>Monitoring tools</button>
            )}
          </span>
        )}
      </header>

      <div className={s.stateRow}>
        <span className={s.health} data-state={state}>
          <i className={s.pip} aria-hidden="true" />{reading ? "Checking…" : stateWords(health, source.type)}{age ? ` · ${age}` : ""}
          {state === "up" && health.version ? ` · version ${health.version}` : ""}
        </span>
        {admin && !editing && (
          <div className={s.buttons}>
            <button ref={editButton} type="button" className={s.secondary} onClick={() => { act(); setEditing(true); }}>Edit</button>
            <button type="button" className={s.secondary} aria-label={`Test connection to ${source.name}`} disabled={test === "busy"}
              onClick={() => { act(); void run(source); }}>
              {test === "busy" ? "Testing…" : "Test connection"}
            </button>
          </div>
        )}
      </div>
      {state === "down" && health.message && <p className={s.bad}>{health.message}</p>}
      {test && test !== "busy" && <p className={test.ok ? s.ok : s.bad} role="status">{test.text}</p>}
      {saved && <p className={s.note} role="status">{saved}</p>}
      {del.pageError && <p className={s.note} role="alert">{del.pageError}</p>}

      {editing ? (
        <SourceForm key={source.id} mode="save" closeOnEscape tabId={tabId} page="source" pageId={source.id} initial={source} gone={sourceGone}
          onSaved={(done, info) => { clear(done.id); setSaved(info?.failedTest ? savedAfterFailedTest(done.name) : `Saved ${done.name}.`); setEditing(false); }}
          onCancel={() => { setEditing(false); if (sourceGone) nav.navigate({ page: "sources" }, "replace"); }} />
      ) : (
        <dl className={s.facts}>
          {byAddress ? (
            <><dt>Address</dt><dd className={s.mono}>{source.url}</dd></>
          ) : (
            <>
              <dt>Cluster</dt><dd>{source.cluster_name ?? "No longer connected"}</dd>
              <dt>Service</dt><dd className={s.mono}>{`${source.namespace ?? ""}/${source.service ?? ""}:${source.port ?? ""} over ${source.scheme}`}</dd>
            </>
          )}
          {source.path_prefix && <><dt>Path prefix</dt><dd className={s.mono}>{source.path_prefix}</dd></>}
          <dt>Sign-in</dt><dd>{signInWords(source)}</dd>
          {byAddress && (
            <>
              <dt>Custom headers</dt>
              <dd>{source.headers.length === 0 ? "None" : source.headers.map((h) => `${h.name} (value ${setWords(h.has_value)})`).join(", ")}</dd>
              <dt>CA certificate</dt>
              <dd>{source.has_ca ? (caUnused ? `Set, but ${CA_UNUSED.charAt(0).toLowerCase()}${CA_UNUSED.slice(1)}` : "Set") : "Not set: the usual trusted authorities are used"}</dd>
            </>
          )}
        </dl>
      )}

      <section aria-labelledby="monitoring-source-used" className={s.usedSection}>
        <h2 id="monitoring-source-used" className={s.heading}>Used by</h2>
        {source.used_by.length === 0 ? <p className={s.muted}>No project uses it yet.</p> : (
          <ul className={s.useChips}>
            {source.used_by.map((p) => (
              <li key={p.id}><button type="button" className={s.useChip} onClick={(e) => open({ page: "project", id: p.id }, e)}>{p.name}</button></li>
            ))}
          </ul>
        )}
      </section>

      <footer className={s.foot}>
        {admin && <button type="button" className={s.dangerQuiet} onClick={(e) => { act(); void del.ask(source, e.currentTarget); }}>Delete source…</button>}
      </footer>
      {del.review && (
        <SourceDeleteReview review={del.review.data} busy={del.busy !== null} error={del.error} restoreFocusTo={del.opener}
          onCancel={del.cancel} onConfirm={() => void del.confirm()} />
      )}
    </section>
  );
}
