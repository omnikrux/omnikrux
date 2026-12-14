import { useState, type FormEvent } from "react";
import { useCanChange } from "../roles";
import { useQuery } from "@tanstack/react-query";
import { failure, getJson } from "../../api/http";
import type { Environment } from "../build/api";
import { Failed, Skeleton } from "../discovery/parts";
import shared from "../Infra.module.css";
import { editFields, openPlan, planCode, refusalOf, saveKey, useCode, useFields, type Field, type Fields } from "./api";
import styles from "./Code.module.css";
import CodeText from "./CodeText";
import { useMode, type Mode } from "./mode";
import ModeToggle from "./ModeToggle";
import { blockRange, splitAddress } from "./text";

const asText = (f: Field) => (f.value === null || f.value === undefined ? "" : typeof f.value === "object" ? JSON.stringify(f.value, null, 2) : String(f.value));

/** The typed text as the field's kind, or why it is not one. */
export function parseField(kind: Field["kind"], text: string): { value: unknown } | { wrong: string } {
  if (kind === "string") return { value: text };
  if (kind === "bool") return { value: text === "true" };
  if (kind === "number") return text.trim() !== "" && Number.isFinite(Number(text)) ? { value: Number(text) } : { wrong: "Needs a number." };
  try {
    const v: unknown = JSON.parse(text);
    if (kind === "list" ? Array.isArray(v) : !!v && typeof v === "object" && !Array.isArray(v)) return { value: v };
  } catch { /* said below */ }
  return { wrong: kind === "list" ? 'Needs a list, like ["a", "b"].' : 'Needs names and values, like {"team": "shop"}.' };
}

function Problem({ error, onReload }: { error: unknown; onReload(): void }) {
  if (!error) return null;
  return refusalOf(error).code === "changed"
    ? <p className={shared.alert} data-tone="warn" role="alert"><span><b>Someone else changed this code.</b></span><button type="button" className={shared.btn} onClick={onReload}>Reload</button></p>
    : <p className={shared.alert} data-tone="bad" role="alert">{failure(error)}</p>;
}

function Form({ envId, data, can, reload }: { envId: string; data: Fields; can: boolean; reload(): void }) {
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const set: Record<string, unknown> = {};
  const wrong: Record<string, string> = {};
  for (const f of data.fields) {
    if (!f.editable || f.sensitive || typed[f.name] === undefined || typed[f.name] === asText(f)) continue;
    const r = parseField(f.kind, typed[f.name]);
    if ("wrong" in r) wrong[f.name] = r.wrong;
    else set[f.name] = r.value;
  }
  const dirty = Object.keys(set).length > 0 && Object.keys(wrong).length === 0;
  const save = (e?: FormEvent) => {
    e?.preventDefault();
    if (!dirty || busy) return;
    setBusy(true);
    setError(null);
    editFields(envId, data.address, set, data.version).then(p => openPlan(envId, p.id), setError).finally(() => setBusy(false));
  };
  return (
    <form className={styles.form} onSubmit={save} onKeyDown={saveKey(save)}>
      {data.fields.map(f => {
        const id = `infra-field-${f.name}`;
        const text = typed[f.name] ?? asText(f);
        const change = (v: string) => { setError(null); setTyped(t => ({ ...t, [f.name]: v })); };
        const input = { id, value: text, "aria-invalid": !!wrong[f.name] || undefined };
        return (
          <div key={f.name} className={styles.field}>
            <label htmlFor={id}><code>{f.name}</code></label>
            {f.sensitive ? <p id={id} className={shared.hint}>Sensitive, so the value is not shown.</p>
              : !f.editable || !can ? <p id={id} className={styles.fixed}>{f.kind === "block" ? "A nested block" : asText(f) || "Not set"}</p>
              : f.kind === "bool" ? <select {...input} onChange={e => change(e.target.value)}>{text !== "true" && text !== "false" && <option value="">Not set</option>}<option value="true">true</option><option value="false">false</option></select>
              : f.kind === "list" || f.kind === "map" ? <textarea {...input} rows={Math.min(8, text.split("\n").length)} spellCheck={false} onChange={e => change(e.target.value)} />
              : <input {...input} inputMode={f.kind === "number" ? "decimal" : undefined} spellCheck={false} onChange={e => change(e.target.value)} />}
            {!f.editable && !f.sensitive && f.why_not && <small className={shared.hint}>{f.why_not}</small>}
            {wrong[f.name] && <small role="alert">{wrong[f.name]}</small>}
          </div>
        );
      })}
      <Problem error={error} onReload={reload} />
      {can && <div className={styles.row}>
        <button type="submit" className={`${shared.btn} ${shared.btnPrimary}`} disabled={!dirty || busy}>{busy ? "Planning…" : "Save as a plan"}</button>
        <span className={shared.hint}>Nothing changes until you apply the plan.</span>
      </div>}
    </form>
  );
}

function FieldsView({ envId, address, can }: { envId: string; address: string; can: boolean }) {
  const q = useFields(envId, address);
  const [round, setRound] = useState(0);
  if (q.isPending) return <Skeleton what="the fields" />;
  if (!q.data) return <Failed error={q.error} kept={false} retry={() => void q.refetch()} />;
  return <Form key={round} envId={envId} can={can} data={q.data} reload={() => void q.refetch().then(() => setRound(r => r + 1))} />;
}

/** The resource's own block as text: the same edit, made as lines. */
function Block({ envId, address, can }: { envId: string; address: string; can: boolean }) {
  const q = useCode(envId);
  const [typed, setTyped] = useState<{ text: string; version: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (q.isPending) return <Skeleton what="the code" />;
  if (!q.data) return <Failed error={q.error} kept={false} retry={() => void q.refetch()} />;
  const code = q.data;
  const [type, name] = splitAddress(address);
  const found = code.files.map(f => ({ f, range: blockRange(f.text, type, name) })).find(x => x.range);
  if (!found) return <p className={shared.hint}>Its block was not found in the files. <a href={`#/infra/build/${encodeURIComponent(envId)}`}>Open the environment</a></p>;
  const lines = found.f.text.split("\n");
  const [from, to] = found.range!;
  const block = lines.slice(from, to + 1).join("\n");
  const dirty = typed !== null && typed.text !== block;
  const changed = dirty && typed.version !== code.version;
  const plan = () => {
    if (!dirty || changed || busy) return;
    setBusy(true);
    setError(null);
    const text = [...lines.slice(0, from), typed.text, ...lines.slice(to + 1)].join("\n");
    planCode(envId, code.files.map(f => (f.name === found.f.name ? { ...f, text } : f)), code.version)
      .then(p => openPlan(envId, p.id), setError).finally(() => setBusy(false));
  };
  const reload = () => { setTyped(null); setError(null); void q.refetch(); };
  return (
    <div className={styles.resource} onKeyDown={saveKey(plan)}>
      <p className={shared.hint}>{found.f.name}, from line {from + 1}</p>
      <div className={styles.block}><CodeText label={`Code of ${address}`} text={typed?.text ?? block} readOnly={!code.editable || !can || busy} onChange={text => { setError(null); setTyped({ text, version: typed?.version ?? code.version }); }} /></div>
      {!code.editable && code.why_not && <p className={shared.hint}>{code.why_not}</p>}
      {changed
        ? <p className={shared.alert} data-tone="warn" role="alert"><span><b>Someone else changed this code.</b></span><button type="button" className={shared.btn} onClick={reload}>Reload</button></p>
        : <Problem error={error} onReload={reload} />}
      <div className={styles.row}>
        {can && code.editable && <button type="button" className={`${shared.btn} ${shared.btnPrimary}`} disabled={!dirty || changed || busy} onClick={plan}>{busy ? "Planning…" : "Make plan"}</button>}
        <a href={`#/infra/build/${encodeURIComponent(envId)}`}>Open all files</a>
      </div>
    </div>
  );
}

/** The Inspector's code section: shown for a resource that is in the written code of its environment. */
export default function ResourceCode({ environmentId, resourceId }: { environmentId?: string | null; resourceId: string }) {
  const q = useQuery({
    queryKey: ["infra", "environment", environmentId, "members"], gcTime: 0, enabled: !!environmentId,
    queryFn: () => getJson<Environment>(`/api/infra/environments/${encodeURIComponent(environmentId!)}`),
  });
  const can = useCanChange(q.data);
  const global = useMode();
  const [own, setOwn] = useState<Mode | null>(null);
  // Both ways of editing stay once opened, so switching keeps what was typed.
  const [seen, setSeen] = useState<Mode[]>([]);
  const address = q.data?.resources?.find(r => r.id === resourceId)?.address;
  const mode = own ?? global;
  if (!environmentId || !address) {
    if (q.isError) return <Failed error={q.error} kept={false} retry={() => void q.refetch()} />;
    // Still looking: say nothing yet. In code mode an empty space would read as a broken switch.
    if (global !== "code" || (environmentId && q.isPending)) return null;
    return (
      <section className={styles.resource}>
        <h3>Written code</h3>
        <p className={shared.hint}>This resource is not in written code yet. <a href="#/infra/code">Write the code</a></p>
      </section>
    );
  }
  if (!seen.includes(mode)) setSeen([...seen, mode]);
  return (
    <section className={styles.resource}>
      <div className={styles.row}><h3>Written code</h3><ModeToggle value={mode} onChange={setOwn} label="Edit this resource as" /></div>
      {seen.includes("code") && <div hidden={mode !== "code"}><Block envId={environmentId} address={address} can={can} /></div>}
      {seen.includes("interactive") && <div hidden={mode !== "interactive"}><FieldsView envId={environmentId} address={address} can={can} /></div>}
    </section>
  );
}
