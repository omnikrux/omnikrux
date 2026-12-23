import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure, HttpError } from "../../api/http";
import { ChangedNotice, GoneNotice, isChanged, isGone } from "../../api/Changed";
import { createSource, listSources, testNewSource, testSource, updateSource } from "../api/client";
import { invalidateMonitoring } from "../api/hooks";
import { markAlertForm } from "../alerts/rules/formSessions";
import type { MonitoringView } from "../shell/tabState";
import type { AuthIn, AuthType, HeaderIn, SourceIn, SourceOut, SourcePatch, SourceType, TestOut } from "../api/types";
import { escapeCloses } from "../focus";
import { ADDRESS_EXAMPLE, autoTypeName, sourceTypeLabel } from "./sourceLabels";
import s from "./SourceForm.module.css";
import { HowToGet } from "../../features/settings/page/HowToGet";
import { SOURCE, GUIDE as MON_GUIDE } from "../howto";

const MAX_HEADERS = 20;
const KEEP = "Saved. Leave empty to keep it.";

/** Said after a source was saved although its last test failed. */
export const savedAfterFailedTest = (name: string) =>
  `Saved ${name}. It didn't answer the last test, so its panels say so until it does.`;
export const AUTH_LABELS: Record<AuthType, string> = {
  none: "None", basic: "Basic", bearer: "Bearer token", api_key: "API key header", mtls: "Client certificate (mTLS)",
};

interface HeaderRow { key: number; name: string; value: string; saved: boolean }

/** The fields an error can be said under. */
type Field = "url" | "name" | "username" | "password" | "token" | "headerName" | "apiKey" | "certPem" | "keyPem" | "headers" | "ca";
/** What is wrong, said under `field` (at the foot of the form when null); `header`: the row it is about. */
interface Problem { field: Field | null; text: string; header?: number }

/** Said under the CA field when the address is http: the certificate only counts over https. */
export const CA_UNUSED = "Not used while the address is http: a CA certificate only counts over https.";

/** Where the server's words about a source belong (its rules in `sources/rules.py` and `transport.py`). */
function fieldOf(err: unknown, authType: AuthType): Field | null {
  const text = err instanceof Error ? err.message : "";
  if ((err instanceof HttpError && err.status === 409) || text.startsWith("Names are")) return "name";
  if (text.startsWith("The CA certificate")) return "ca";
  if (text.startsWith("The client certificate")) return "certPem";
  if (/address|\bURL\b/.test(text)) return "url";
  if (/^A header (name|value)/.test(text)) return authType === "api_key" ? "headerName" : "headers";
  if (/custom header|the \S+ header/.test(text)) return "headers";
  return null;
}

/** The address as the server reads it (`validate_url`), or the words for what is wrong. */
function addressProblem(url: string, example: string): string | null {
  if (url === "") return `Enter the address of the source, for example ${example}.`;
  let parsed: URL;
  try { parsed = new URL(url); } catch { return `Use an http or https address with a host, like ${example}.`; }
  if (/\s/.test(url) || !/^https?:$/.test(parsed.protocol) || parsed.hostname === "") return `Use an http or https address with a host, like ${example}.`;
  if (url.includes("@") || url.includes("?") || url.includes("#")) return "The address can't contain a user name, password, query or fragment. Put credentials under Authentication.";
  return null;
}

interface CommonProps {
  initial?: SourceOut;
  /** The list no longer holds it: someone else deleted it while the form was open. */
  gone?: boolean;
  onCancel(): void;
  /** Shown as an inline panel: Esc cancels it, as Cancel does. */
  closeOnEscape?: boolean;
  /**
   * The Monitoring tab and page it is shown on: while a field differs from its start, closing the
   * tab or leaving the page asks first (the form keeps nothing outside its page).
   */
  tabId?: string;
  page?: MonitoringView["page"];
  /** The item that page is about (a source's or a project's own page): another one's page asks too. */
  pageId?: string;
}

/** `save` stores the source and reports it; `collect` hands the entered source to `onCollect` and stores nothing. */
export type SourceFormProps = CommonProps & (
  /** The form stays busy until a promise `onSaved` returns has settled: Save can't be pressed twice. */
  | { mode: "save"; onSaved(source: SourceOut, info?: { failedTest: boolean }): void | Promise<void>; onCollect?: never }
  | { mode: "collect"; onCollect?(body: SourceIn): void; onSaved?: never }
);

type Secrets = { password: string; token: string; apiKey: string; certPem: string; keyPem: string };

/** The auth part of a request, or what is missing. Stored secrets are never sent back. */
function buildAuth(type: AuthType, username: string, headerName: string, v: Secrets, stored: SourceOut["auth"] | undefined): AuthIn | Problem {
  const same = stored !== undefined && stored.type === type;
  const need = (value: string, has: boolean | undefined, what: string, field: Field): Problem | null =>
    value.trim() !== "" || (same && has) ? null : { field, text: `Enter the ${what}. A source can't be saved with an empty one.` };
  const auth: AuthIn = { type };
  let problem: Problem | null = null;
  if (type === "basic") {
    problem = username.trim() === "" ? { field: "username", text: "Enter the user name for basic sign-in." } : need(v.password, stored?.has_password, "password", "password");
    auth.username = username.trim();
    if (v.password !== "") auth.password = v.password;
  } else if (type === "bearer") {
    problem = need(v.token, stored?.has_token, "token", "token");
    if (v.token !== "") auth.token = v.token;
  } else if (type === "api_key") {
    problem = headerName.trim() === "" ? { field: "headerName", text: "Enter the header name the key is sent in." } : need(v.apiKey, stored?.has_api_key, "key", "apiKey");
    auth.header_name = headerName.trim();
    if (v.apiKey !== "") auth.api_key = v.apiKey;
  } else if (type === "mtls") {
    problem = need(v.certPem, stored?.has_client_cert, "client certificate", "certPem") ?? need(v.keyPem, stored?.has_client_key, "client key", "keyPem");
    if (v.certPem !== "") auth.client_cert_pem = v.certPem;
    if (v.keyPem !== "") auth.client_key_pem = v.keyPem;
  }
  return problem ?? auth;
}

function hostOf(url: string): string {
  try { return new URL(url.trim()).hostname; } catch { return ""; }
}

function Secret({ label, value, onChange, saved, multiline = false, error, fieldRef }: {
  label: string; value: string; onChange(v: string): void; saved: boolean; multiline?: boolean;
  error: string | null; fieldRef(el: HTMLElement | null): void;
}) {
  const id = useId();
  const described = [saved ? `${id}-h` : "", error ? `${id}-e` : ""].filter(Boolean).join(" ") || undefined;
  const common = {
    id, autoComplete: "off", spellCheck: false, "aria-describedby": described, "aria-invalid": error ? true : undefined, value,
  } as const;
  return (
    <div className={s.field}>
      <label htmlFor={id}>{label}</label>
      {multiline
        ? <textarea {...common} ref={fieldRef} className={`${s.input} ${s.pem}`} rows={4} onChange={(e) => onChange(e.target.value)} />
        : <input {...common} ref={fieldRef} className={s.input} type="password" onChange={(e) => onChange(e.target.value)} />}
      {saved && <span id={`${id}-h`} className={s.hint}>{KEEP}</span>}
      {error && <p id={`${id}-e`} className={s.fieldError}>{error}</p>}
    </div>
  );
}

/** Loading the saved one starts the form again from a fresh copy of the source. */
export function SourceForm(props: SourceFormProps) {
  const [seed, setSeed] = useState(props.initial);
  const [round, setRound] = useState(0);
  const saved = async () => {
    const fresh = (await listSources()).find((x) => x.id === props.initial?.id);
    if (!fresh) throw new HttpError(404, "This source is gone.");
    return fresh;
  };
  const adopt = async () => { setSeed(await saved()); setRound((r) => r + 1); };
  return <SourceFormBody key={round} {...props} initial={seed} saved={props.initial ? saved : undefined} adopt={adopt} />;
}

function SourceFormBody(props: SourceFormProps & { saved?: () => Promise<SourceOut>; adopt: () => Promise<void> }) {
  const { initial, onCancel, mode, closeOnEscape = false, tabId, page, pageId } = props;
  const client = useQueryClient();
  const ids = useId();
  const address = useRef<HTMLInputElement>(null);
  const nameInput = useRef<HTMLInputElement>(null);
  const keyCounter = useRef(0);
  const busyRef = useRef(false);
  const byCluster = initial?.reach === "cluster";
  const stored = initial?.auth;
  // The record as it was when the form opened: a refresh behind the form never changes what counts as changed.
  const opened = useRef(initial);
  const versionRef = useRef(initial?.version);
  const [changedErr, setChangedErr] = useState<unknown>(null);
  // Someone else deleted it while this form was open: the text stays, Save is off, Close works.
  const [deleted, setDeleted] = useState(false);
  const gone = deleted || !!props.gone;

  const [type, setType] = useState<SourceType>(initial?.type ?? "prometheus");
  const [url, setUrl] = useState(initial?.url ?? "");
  const [name, setName] = useState(initial?.name ?? "");
  const [authType, setAuthType] = useState<AuthType>(initial?.auth.type ?? "none");
  const [username, setUsername] = useState(initial?.auth.username ?? "");
  const [headerName, setHeaderName] = useState(initial?.auth.header_name ?? "");
  const [secrets, setSecrets] = useState<Secrets>({ password: "", token: "", apiKey: "", certPem: "", keyPem: "" });
  const [headers, setHeaders] = useState<HeaderRow[]>(() =>
    (initial?.headers ?? []).map((h) => ({ key: ++keyCounter.current, name: h.name, value: "", saved: h.has_value })));
  const [ca, setCa] = useState("");
  const [removeCa, setRemoveCa] = useState(false);
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const actions = useRef<HTMLDivElement>(null);

  useEffect(() => { (byCluster ? nameInput : address).current?.focus(); }, [byCluster]);

  // What every field holds, to tell whether one differs from its start. Secrets start empty and
  // are never copied here: only whether one was typed.
  const fields = JSON.stringify([
    type, url, name, authType, username, headerName, Object.values(secrets).map((v) => v !== ""),
    headers.map((h) => [h.name, h.value !== ""]), ca, removeCa,
  ]);
  const [start] = useState(fields);
  // A test answers for what was entered when it ran: changing what is reached or how clears it.
  const reached = JSON.stringify([type, url, authType, username, headerName, Object.values(secrets).map((v) => v !== ""), headers, ca, removeCa]);
  useEffect(() => { setResult(null); }, [reached]);
  // An error or a test answer is brought into view above any sticky footer (its scroll margin).
  // The buttons are what must stay visible; the message above them comes along.
  useEffect(() => { if ((problem && problem.field === null) || result) actions.current?.scrollIntoView?.({ block: "nearest" }); }, [problem, result]);
  // The keyboard goes to the field that is wrong (its words are tied to it).
  const fieldEls = useRef(new Map<string, HTMLElement>());
  const fieldRef = (key: string) => (el: HTMLElement | null) => { if (el) fieldEls.current.set(key, el); else fieldEls.current.delete(key); };
  useEffect(() => {
    if (!problem || problem.field === null) return;
    let key: string | undefined = problem.field;
    if (problem.field === "headers") {
      // The row it is about (the first one when the server didn't say): its name when that is empty, else its value.
      const row = headers.find((h) => h.key === problem.header) ?? headers[0];
      key = row ? `header-${row.key}-${row.name.trim() === "" ? "name" : "value"}` : undefined;
    }
    if (key !== undefined) fieldEls.current.get(key)?.focus();
    // Only a new problem moves the keyboard, not later edits.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [problem]);
  /** The words under `field`, while it is the one that is wrong. */
  const err = (field: Field, header?: number) =>
    problem && problem.field === field && (header === undefined || problem.header === undefined || problem.header === header) ? problem.text : null;
  /** A field that changes is being fixed: its words go. */
  const fix = (field: Field) => setProblem((now) => (now?.field === field ? null : now));
  // Saved or cancelled: the form is done and holds the tab no more, whatever it still shows.
  const [done, setDone] = useState(false);
  const formId = useId();
  const changed = !done && fields !== start;
  const title = initial?.name ?? "New source";
  useEffect(() => {
    if (tabId === undefined || page === undefined) return;
    markAlertForm(tabId, formId, changed ? { title, page, ...(pageId !== undefined ? { id: pageId } : {}) } : null);
    return () => markAlertForm(tabId, formId, null);
  }, [tabId, page, pageId, formId, changed, title]);
  /** Lets the tab go before the caller moves on (its navigation would otherwise ask about this form). */
  const release = () => {
    setDone(true);
    if (tabId !== undefined) markAlertForm(tabId, formId, null);
  };

  const setSecret = (k: keyof Secrets) => (v: string) => { fix(k as Field); setSecrets((cur) => ({ ...cur, [k]: v })); };
  const sameType = stored?.type === authType;
  const autoName = `${autoTypeName(type)} · ${hostOf(url) || "address"}`;
  // A CA (typed, or saved and kept) does nothing for an http address.
  const caUnused = /^http:/i.test(url.trim()) && (ca.trim() !== "" || (!!initial?.has_ca && !removeCa));

  /** The source as entered, or what is wrong. */
  function build(): { body: SourceIn; patch: SourcePatch } | Problem {
    const badAddress = byCluster ? null : addressProblem(url.trim(), ADDRESS_EXAMPLE[type]);
    if (badAddress) return { field: "url", text: badAddress };
    let auth: AuthIn | undefined;
    let hdrs: HeaderIn[] | undefined;
    if (!byCluster) {
      const a = buildAuth(authType, username, headerName, secrets, stored);
      if ("text" in a) return a;
      auth = a;
      const named = headers.filter((h) => h.name.trim() !== "" || h.value !== "");
      for (const h of named) {
        if (h.name.trim() === "") return { field: "headers", header: h.key, text: "Give every custom header a name, or remove the row." };
        if (h.value === "" && !h.saved) return { field: "headers", header: h.key, text: `Enter a value for the ${h.name.trim()} header, or remove the row.` };
      }
      hdrs = named.map((h) => (h.value === "" ? { name: h.name.trim() } : { name: h.name.trim(), value: h.value }));
    }
    const typed = name.trim();
    const body: SourceIn = {
      type, reach: byCluster ? "cluster" : "url", ...(typed ? { name: typed } : {}),
      ...(byCluster ? { cluster_id: initial?.cluster_id } : { url: url.trim() }),
      ...(auth ? { auth } : {}), ...(hdrs ? { headers: hdrs } : {}), ...(ca.trim() ? { ca_pem: ca } : {}),
    };
    const caPatch = removeCa ? { ca_pem: "" } : ca.trim() ? { ca_pem: ca } : {};
    // Only what was changed goes: a save never puts back what someone else saved in the meantime.
    const base = opened.current;
    const typedSecret = Object.values(secrets).some((v) => v !== "");
    const authSame = !!base && !typedSecret && authType === base?.auth.type
      && username === (base?.auth.username ?? "") && headerName === (base?.auth.header_name ?? "");
    const headersSame = !!base && JSON.stringify(headers.map((h) => [h.name, h.value !== ""]))
      === JSON.stringify(base?.headers.map((h) => [h.name, false]));
    const patch: SourcePatch = {
      ...(typed && typed !== base?.name ? { name: typed } : {}),
      ...(byCluster ? {} : {
        ...(url.trim() !== base?.url ? { url: url.trim() } : {}),
        ...(authSame ? {} : { auth }), ...(headersSame ? {} : { headers: hdrs, version: versionRef.current }),
      }), ...caPatch,
    };
    return { body, patch };
  }

  async function save(e?: FormEvent) {
    e?.preventDefault();
    // One save at a time, until the caller has finished with it: a second press would add the source twice.
    if (busyRef.current || gone) return;
    setProblem(null);
    setChangedErr(null);
    const built = build();
    if ("text" in built) return setProblem(built);
    if (props.mode === "collect") {
      release();
      return props.onCollect?.(built.body);
    }
    busyRef.current = true;
    setBusy(true);
    try {
      // A plain call, not a mutation: TanStack would keep this body (secrets in it) in its cache.
      const saved = initial ? await updateSource(initial.id, built.patch) : await createSource(built.body);
      // Nothing typed stays in the form, whatever the caller does next.
      setSecrets({ password: "", token: "", apiKey: "", certPem: "", keyPem: "" });
      setHeaders((cur) => cur.map((h) => ({ ...h, value: "" })));
      setCa("");
      await invalidateMonitoring(client);
      release();
      await props.onSaved?.(saved, { failedTest: !initial && result !== null && !result.ok });
    } catch (caught) {
      if (isGone(caught)) { setChangedErr(null); setDeleted(true); }
      else if (isChanged(caught)) { setChangedErr(caught); void invalidateMonitoring(client); }
      else setProblem({ field: fieldOf(caught, authType), text: failure(caught) });
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  async function loadSaved() {
    setBusy(true);
    try { await props.adopt(); } catch (caught) {
      setChangedErr(null);
      if (isGone(caught)) setDeleted(true); else setProblem({ field: null, text: failure(caught) });
    } finally { setBusy(false); }
  }

  // The choices wait for a fresh read of the saved copy; a deleted one turns the notice into the deleted one.
  async function reread() {
    try { await props.saved?.(); } catch (caught) { if (!isGone(caught)) throw caught; setChangedErr(null); setDeleted(true); }
  }

  async function keepMine() {
    setBusy(true);
    try { versionRef.current = (await props.saved?.())?.version; } catch (caught) {
      setChangedErr(null);
      if (isGone(caught)) setDeleted(true); else setProblem({ field: null, text: failure(caught) });
      return;
    } finally { setBusy(false); }
    await save();
  }

  async function test() {
    if (busyRef.current || testing) return;
    setProblem(null);
    setResult(null);
    const built = build();
    if ("text" in built) return setProblem(built);
    setTesting(true);
    try {
      const out: TestOut = initial ? await testSource(initial.id, built.patch) : await testNewSource(built.body);
      setResult(out.ok
        ? { ok: true, text: `Connected · version ${out.version ?? "unknown"}` }
        : { ok: false, text: out.message ?? "The source didn't answer. Check the address and sign-in, then test again." });
    } catch (caught) {
      setResult({ ok: false, text: failure(caught, "test again") });
    } finally {
      setTesting(false);
    }
  }

  const addHeader = () => setHeaders((cur) =>
    (cur.length >= MAX_HEADERS ? cur : [...cur, { key: ++keyCounter.current, name: "", value: "", saved: false }]));
  const editHeader = (key: number, patch: Partial<HeaderRow>) => { fix("headers"); setHeaders((cur) => cur.map((h) => (h.key === key ? { ...h, ...patch } : h))); };

  return (
    <form className={s.form} onSubmit={save} noValidate onKeyDown={closeOnEscape ? escapeCloses(() => { release(); onCancel(); }, busy) : undefined} aria-label={initial ? `Edit ${initial.name}` : "Add a source by hand"}>
      <h2 className={s.title}>{initial ? `Edit ${initial.name}` : "Add a source by hand"}</h2>
      {initial ? (
        <div className={s.field}>
          <span className={s.fixedLabel}>Type</span>
          <span className={s.fixedValue} data-fixed-type>{sourceTypeLabel(type)}</span>
        </div>
      ) : (
        <div className={s.field}>
          <label htmlFor={`${ids}-type`}>Type</label>
          <select id={`${ids}-type`} className={s.input} value={type} onChange={(e) => setType(e.target.value as SourceType)}>
            <option value="prometheus">{sourceTypeLabel("prometheus")}</option>
            <option value="loki">{sourceTypeLabel("loki")}</option>
            <option value="alertmanager">{sourceTypeLabel("alertmanager")}</option>
          </select>
        </div>
      )}
      {!initial && !byCluster && <HowToGet key={type} id={`source-${type}`} steps={SOURCE[type]} docs={MON_GUIDE} />}
      {byCluster ? (
        <p className={s.fixed}>Reached inside the cluster. Its address and sign-in can&apos;t be changed here.</p>
      ) : (
        <div className={s.field}>
          <label htmlFor={`${ids}-url`}>Address</label>
          <input id={`${ids}-url`} ref={(el) => { address.current = el; fieldRef("url")(el); }} className={s.input} type="text" inputMode="url" autoComplete="off" spellCheck={false}
            aria-invalid={err("url") ? true : undefined} aria-describedby={err("url") ? `${ids}-url-e` : undefined}
            placeholder={ADDRESS_EXAMPLE[type]} value={url} onChange={(e) => { fix("url"); setUrl(e.target.value); }} />
          {err("url") && <p id={`${ids}-url-e`} className={s.fieldError}>{err("url")}</p>}
        </div>
      )}
      <div className={s.field}>
        <label htmlFor={`${ids}-name`}>Name</label>
        <input id={`${ids}-name`} ref={(el) => { nameInput.current = el; fieldRef("name")(el); }} className={s.input} type="text" autoComplete="off" placeholder={initial ? initial.name : autoName}
          aria-invalid={err("name") ? true : undefined} aria-describedby={err("name") ? `${ids}-name-e` : undefined}
          value={name} onChange={(e) => { fix("name"); setName(e.target.value); }} />
        {initial && name.trim() === "" && <span className={s.hint}>Leave empty to keep the name.</span>}
        {err("name") && <p id={`${ids}-name-e`} className={s.fieldError}>{err("name")}</p>}
      </div>

      {!byCluster && (
        <>
          <fieldset className={s.group}>
            <legend>Sign-in</legend>
            <div className={s.field}>
              <label htmlFor={`${ids}-auth`}>Authentication</label>
              <select id={`${ids}-auth`} className={s.input} value={authType} onChange={(e) => { setProblem(null); setAuthType(e.target.value as AuthType); }}>
                {(Object.keys(AUTH_LABELS) as AuthType[]).map((k) => <option key={k} value={k}>{AUTH_LABELS[k]}</option>)}
              </select>
            </div>
            {authType === "basic" && (
              <>
                <div className={s.field}>
                  <label htmlFor={`${ids}-user`}>User name</label>
                  <input id={`${ids}-user`} ref={fieldRef("username")} className={s.input} type="text" autoComplete="off" value={username}
                    aria-invalid={err("username") ? true : undefined} aria-describedby={err("username") ? `${ids}-user-e` : undefined}
                    onChange={(e) => { fix("username"); setUsername(e.target.value); }} />
                  {err("username") && <p id={`${ids}-user-e`} className={s.fieldError}>{err("username")}</p>}
                </div>
                <Secret label="Password" value={secrets.password} onChange={setSecret("password")} saved={sameType && !!stored?.has_password} error={err("password")} fieldRef={fieldRef("password")} />
              </>
            )}
            {authType === "bearer" && <Secret label="Token" value={secrets.token} onChange={setSecret("token")} saved={sameType && !!stored?.has_token} error={err("token")} fieldRef={fieldRef("token")} />}
            {authType === "api_key" && (
              <>
                <div className={s.field}>
                  <label htmlFor={`${ids}-hname`}>Header name</label>
                  <input id={`${ids}-hname`} ref={fieldRef("headerName")} className={s.input} type="text" autoComplete="off" spellCheck={false} placeholder="X-API-Key"
                    aria-invalid={err("headerName") ? true : undefined} aria-describedby={err("headerName") ? `${ids}-hname-e` : undefined}
                    value={headerName} onChange={(e) => { fix("headerName"); setHeaderName(e.target.value); }} />
                  {err("headerName") && <p id={`${ids}-hname-e`} className={s.fieldError}>{err("headerName")}</p>}
                </div>
                <Secret label="Key" value={secrets.apiKey} onChange={setSecret("apiKey")} saved={sameType && !!stored?.has_api_key} error={err("apiKey")} fieldRef={fieldRef("apiKey")} />
              </>
            )}
            {authType === "mtls" && (
              <>
                <Secret label="Client certificate (PEM)" multiline value={secrets.certPem} onChange={setSecret("certPem")} saved={sameType && !!stored?.has_client_cert} error={err("certPem")} fieldRef={fieldRef("certPem")} />
                <Secret label="Client key (PEM)" multiline value={secrets.keyPem} onChange={setSecret("keyPem")} saved={sameType && !!stored?.has_client_key} error={err("keyPem")} fieldRef={fieldRef("keyPem")} />
              </>
            )}
          </fieldset>

          <fieldset className={s.group}>
            <legend>Custom headers</legend>
            {headers.map((h, i) => {
              const wrong = err("headers", h.key);
              return (
                <div key={h.key} className={s.headerRow}>
                  <input ref={fieldRef(`header-${h.key}-name`)} className={s.input} type="text" aria-label={`Header ${i + 1} name`} autoComplete="off" spellCheck={false} placeholder="Name"
                    aria-invalid={wrong ? true : undefined} aria-describedby={wrong ? `${ids}-h${h.key}-e` : undefined}
                    value={h.name} onChange={(e) => editHeader(h.key, { name: e.target.value })} />
                  <input ref={fieldRef(`header-${h.key}-value`)} className={s.input} type="password" aria-label={`Header ${i + 1} value`} autoComplete="off" spellCheck={false}
                    aria-invalid={wrong ? true : undefined} aria-describedby={wrong ? `${ids}-h${h.key}-e` : undefined}
                    placeholder={h.saved ? "Saved. Leave empty to keep it." : "Value"} value={h.value} onChange={(e) => editHeader(h.key, { value: e.target.value })} />
                  <button type="button" className={s.quiet} onClick={() => { fix("headers"); setHeaders((cur) => cur.filter((x) => x.key !== h.key)); }}
                    aria-label={`Remove header ${i + 1}`}>Remove</button>
                  {wrong && <p id={`${ids}-h${h.key}-e`} className={`${s.fieldError} ${s.headerError}`}>{wrong}</p>}
                </div>
              );
            })}
            <div>
              <button type="button" className={s.quiet} onClick={addHeader} aria-disabled={headers.length >= MAX_HEADERS || undefined}>Add header</button>
              {headers.length >= MAX_HEADERS && <span className={s.hint}> The most is {MAX_HEADERS} headers.</span>}
            </div>
          </fieldset>
        </>
      )}

      {!byCluster && <div className={s.field}>
        <label htmlFor={`${ids}-ca`}>CA certificate (PEM, optional)</label>
        <textarea id={`${ids}-ca`} ref={fieldRef("ca")} className={`${s.input} ${s.pem}`} rows={3} autoComplete="off" spellCheck={false} value={ca} disabled={removeCa}
          aria-invalid={err("ca") ? true : undefined}
          aria-describedby={[initial?.has_ca ? `${ids}-cah` : "", caUnused ? `${ids}-cau` : "", err("ca") ? `${ids}-ca-e` : ""].filter(Boolean).join(" ") || undefined}
          onChange={(e) => { fix("ca"); setCa(e.target.value); }} />
        {initial?.has_ca && <span id={`${ids}-cah`} className={s.hint}>{removeCa ? "The saved certificate is removed when you save." : KEEP}</span>}
        {caUnused && <span id={`${ids}-cau`} className={s.hint}>{CA_UNUSED}</span>}
        {err("ca") && <p id={`${ids}-ca-e`} className={s.fieldError}>{err("ca")}</p>}
        {initial?.has_ca && (
          <label className={s.check}>
            <input type="checkbox" checked={removeCa} onChange={(e) => setRemoveCa(e.target.checked)} /> Remove saved CA
          </label>
        )}
      </div>}

      {changedErr !== null && <ChangedNotice error={changedErr} busy={busy} reread={reread} onLoad={() => void loadSaved()} onKeep={() => void keepMine()} />}
      <GoneNotice on={gone} onClose={() => { release(); void invalidateMonitoring(client); onCancel(); }} />
      {problem && problem.field === null && <p className={s.error} role="alert">{problem.text}</p>}
      {result && <p className={result.ok ? s.ok : s.error} role="status">{result.text}</p>}
      <div ref={actions} className={s.actions}>
        {/* aria-disabled, not disabled: a pressed button keeps the keyboard while it waits. */}
        <button type="button" className={s.secondary} onClick={() => void test()} aria-disabled={busy || testing || undefined}>
          {testing ? "Testing…" : "Test connection"}
        </button>
        <span className={s.spacer} />
        <button type="button" className={s.secondary} onClick={() => { if (!busyRef.current) { release(); onCancel(); } }} aria-disabled={busy || undefined}>Cancel</button>
        <button type="submit" className={s.primary} aria-disabled={busy || gone || undefined}>{mode === "collect" ? "Use this source" : busy ? "Saving…" : "Save source"}</button>
      </div>
    </form>
  );
}
