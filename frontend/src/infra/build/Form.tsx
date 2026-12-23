import { useEffect, useId, useState } from "react";
import { Swap } from "../../design/Swap";
import { failure, needsReason } from "../../api/http";
import { ReasonField } from "../../features/actions/ReasonField";
import { providerOf } from "../api";
import { Mark } from "../Landing";
import { reveal, type Definition, type Environment, type Saved } from "./api";
import { blank, exampleOf, keyProblem, labelOf, LINKS, topField, type Example, type Field, typesFor } from "./model";
import shared from "../Infra.module.css";
import styles from "./Build.module.css";

type Rec = Record<string, unknown>;

function Input({ f, value, onChange, certificates, invalid, example }: { f: Field; value: unknown; onChange(v: unknown): void; certificates: string[]; invalid?: string; example?: Example }) {
  const id = useId();
  const common = { "aria-invalid": invalid ? true : undefined, "aria-describedby": [example && `${id}-hint`, invalid].filter(Boolean).join(" ") || undefined };
  if (f.type === "bool") return <input type="checkbox" checked={value === true} onChange={e => onChange(e.target.checked)} {...common} />;
  if (f.type === "select") {
    const options = f.options ?? ["", ...certificates];
    const now = String(value ?? "");
    return (
      <select className={shared.field} value={now} onChange={e => onChange(e.target.value)} {...common}>
        {(options.includes(now) ? options : [...options, now]).map(o => <option key={o} value={o}>{o || "none"}</option>)}
      </select>
    );
  }
  // A list is typed as one line; it is split when the field is left, so commas and spaces can be typed.
  if (f.type === "list") {
    const joined = Array.isArray(value) ? value.join(", ") : "";
    return <input className={shared.field} key={joined} defaultValue={joined} placeholder="Separate with commas" onBlur={e => { const next = e.target.value.split(",").map(s => s.trim()).filter(Boolean); if (next.join(", ") !== joined) onChange(next); }} {...common} />;
  }
  return (
    <>
      <input className={shared.field} type={f.type === "number" ? "number" : "text"} value={String(value ?? "")} spellCheck={false} {...common} list={example && `${id}-list`} placeholder={example?.placeholder}
        onChange={e => onChange(f.type === "number" && e.target.value !== "" ? Number(e.target.value) : e.target.value)} />
      {example && <>
        <datalist id={`${id}-list`}>{example.values.map(v => <option key={v} value={v} />)}</datalist>
        <small id={`${id}-hint`} className={styles.example} aria-hidden="true">{example.hint}</small>
      </>}
    </>
  );
}

// "Subnets" names the list, "Subnet" one row of it
const one = (label: string) => label.replace(/s$/, "");
/** "core.subnets.0.cidr" belongs to the row it names: [list, row, column]. */
const inRow = (field: string | null) => /^(?:core\.)?([^.[]+)[.[](\d+)\]?\.([^.]+)/.exec(field ?? "")?.slice(1);

function Rows({ f, value, onChange, certificates, path, provider, why, ids }: { f: Field; value: unknown; onChange(v: Rec[]): void; certificates: string[]; path: string; provider: string; why: Saved["problems"]; ids: string }) {
  const rows = Array.isArray(value) ? value as Rec[] : [];
  return (
    <>
      {rows.map((row, i) => (
        <fieldset key={i} className={styles.row}>
          <legend>{one(f.label)} {i + 1}</legend>
          {f.fields!.map(c => {
            const said = why.filter(p => { const m = inRow(p.field); return m && m[0] === f.name && Number(m[1]) === i && m[2] === c.name; });
            const errorId = said.length ? `${ids}-${i}-${c.name}` : undefined;
            return (
              <div key={c.name}>
                <label className={styles.fl}>
                  <span>{c.label}</span>
                  <Input f={c} value={row[c.name]} certificates={certificates} invalid={errorId} example={exampleOf(`${path}.${c.name}`, provider)} onChange={v => onChange(rows.map((r, j) => (j === i ? { ...r, [c.name]: v } : r)))} />
                </label>
                {errorId && <p className={styles.bad} id={errorId}>{said.map(p => p.message).join(" ")}</p>}
              </div>
            );
          })}
          <button type="button" className={`${shared.btn} ${shared.btnSm} ${shared.btnGhost}`} aria-label={`Remove ${one(f.label)} ${i + 1}`} onClick={() => onChange(rows.filter((_, j) => j !== i))}>Remove</button>
        </fieldset>
      ))}
      <button type="button" className={`${shared.btn} ${shared.btnSm}`} onClick={() => onChange([...rows, blank(f.fields!)])}>Add to {f.label.toLowerCase()}</button>
    </>
  );
}

/** Native provider arguments, passed through. A value that reads as JSON is kept as JSON. */
// the plain words for the extras a cloud asks for (codegen/check.py says the same)
const EXTRA_LABELS: Record<string, string> = {
  resource_pool_id: "Resource pool", datastore_id: "Datastore", distributed_virtual_switch_uuid: "Distributed switch",
  key_vault_id: "Key Vault id", issuer_name: "Issuer name", issuer_certificate_authority_id: "Certificate authority id",
  node_image_id: "Node image id", delegated_subnet_id: "Subnet delegated to the database", private_dns_zone_id: "Private DNS zone id",
};

function Extras({ value, provider, needed, onChange }: { value: Rec; provider: string; needed: string[]; onChange(v: Rec): void }) {
  const [name, setName] = useState("");
  const parse = (s: string) => { try { return JSON.parse(s) as unknown; } catch { return s; } };
  const add = () => { const n = name.trim(); if (n && !n.startsWith("_") && !(n in value)) onChange({ ...value, [n]: "" }); setName(""); };
  // Names starting with _ belong to OmniKrux (the import id): not shown, kept on save.
  // What the cloud still needs has its own row, so nobody has to know the argument's name.
  const shown: [string, unknown][] = [...Object.entries(value).filter(([k]) => !k.startsWith("_")), ...needed.filter(k => !(k in value)).map(k => [k, ""] as [string, unknown])];
  return (
    <details className={styles.extras} open={shown.length > 0 || undefined}>
      <summary>Extras for {providerOf(provider).label} <small>only used there</small></summary>
      {shown.map(([k, v]) => {
        const text = typeof v === "string" ? v : JSON.stringify(v);
        const label = EXTRA_LABELS[k] ?? k;
        return (
          <div key={k} className={styles.extra}>
            <label className={styles.fl}><span>{label}</span><input className={shared.field} key={text} defaultValue={text} spellCheck={false} onBlur={e => { if (e.target.value !== text) onChange({ ...value, [k]: parse(e.target.value) }); }} /></label>
            {k in value && <button type="button" className={`${shared.btn} ${shared.btnSm} ${shared.btnGhost}`} aria-label={`Remove ${label}`} onClick={() => onChange(Object.fromEntries(Object.entries(value).filter(([x]) => x !== k)))}>Remove</button>}
          </div>
        );
      })}
      <div className={styles.extra}>
        <input className={shared.field} aria-label="New extra argument" placeholder="Argument name" value={name} onChange={e => setName(e.target.value)} onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); add(); } }} />
        <button type="button" className={`${shared.btn} ${shared.btnSm}`} onClick={add}>Add</button>
      </div>
    </details>
  );
}

/** Shown on demand, audited by the server, gone after 30 seconds. Held only here, never cached. */
function Secret({ id, name }: { id: string; name: string }) {
  const [value, setValue] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { if (value === null) return; const t = setTimeout(() => setValue(null), 30_000); return () => clearTimeout(t); }, [value]);
  const [reason, setReason] = useState<string | null>(null); // null: none asked
  const get = () => {
    setError(null);
    reveal(id, reason?.trim()).then(r => setValue(r.value), err => { if (needsReason(err)) setReason(w => w ?? ""); else setError(failure(err)); });
  };
  return (
    <div className={styles.secret}>
      <span>{name}</span>
      <code>{value ?? "••••••••"}</code>
      <button type="button" className={`${shared.btn} ${shared.btnSm}`} aria-label={`${value === null ? "Show" : "Hide"} ${name}`} onClick={() => (value === null ? get() : setValue(null))}><Swap face={value === null ? "show" : "hide"} faces={{ show: "Show", hide: "Hide" }} /></button>
      {value === null && reason !== null && <ReasonField value={reason} onChange={setReason} onEnter={() => reason.trim() && get()} />}
      {value !== null && <small className={shared.hint}>Hidden again in 30 seconds. This was recorded in the audit log.</small>}
      {error && <small className={styles.bad} role="alert">{error}</small>}
    </div>
  );
}

export default function Form({ def, defs, before, env, problems, onChange, onRename, onDelete }: {
  def: Definition; defs: Definition[]; before: Definition | undefined; env: Environment; problems: Saved["problems"];
  onChange(d: Definition): void; onRename(to: string): void; onDelete(): void;
}) {
  const id = useId();
  const [name, setName] = useState(def.key);
  const [nameError, setNameError] = useState<string | null>(null);
  const fields = typesFor(def.provider).find(t => t.id === def.type)?.fields ?? [];
  const certificates = defs.filter(d => d.type === "certificate").map(d => d.key);
  const mine = problems.filter(p => p.key === def.key);
  const known = new Set([...fields.map(f => f.name), "key"]);
  const secrets = env.secrets.filter(s => s.key === def.key);
  const rename = () => {
    if (name === def.key) { setNameError(null); return; }
    const why = keyProblem(defs, def.key, name);
    setNameError(why);
    if (!why) onRename(name);
  };
  const setLinks = (kind: string, to: string[]) => onChange({ ...def, links: [...def.links.filter(l => l.kind !== kind), ...to.map(t => ({ to: t, kind: kind as Definition["links"][number]["kind"] }))] });

  return (
    <>
      <h2><Mark provider={def.provider} />{def.key}<span className={`${shared.badge} ${shared.push}`}>{labelOf(def.type)}</span></h2>
      {mine.filter(p => !known.has(topField(p.field))).map((p, i) => <p key={i} className={styles.bad}>{p.message}</p>)}
      <label className={styles.fl}>
        <span>Name</span>
        <input className={shared.field} value={name} spellCheck={false} onChange={e => setName(e.target.value)} onBlur={rename} onKeyDown={e => { if (e.key === "Enter") rename(); }} aria-invalid={nameError ? true : undefined} />
      </label>
      {nameError && <p className={styles.bad} role="alert">{nameError}</p>}
      {mine.filter(p => p.field === "key").map((p, i) => <p key={i} className={styles.bad}>{p.message}</p>)}
      {env.last_apply_at && <p className={shared.hint}>Renaming something already applied destroys it and creates a new one. The plan shows it first.</p>}
      {fields.map(f => {
        const why = mine.filter(p => topField(p.field) === f.name);
        const rest = f.type === "rows" ? why.filter(p => { const m = inRow(p.field); return !m || !f.fields?.some(c => c.name === m[2]); }) : why; // a row's own problems are said beside its fields
        const errorId = rest.length ? `${id}-${f.name}` : undefined;
        const set = (v: unknown) => onChange({ ...def, core: { ...def.core, [f.name]: v } });
        const was = before && f.type !== "rows" && JSON.stringify(before.core[f.name]) !== JSON.stringify(def.core[f.name]) ? before.core[f.name] : undefined;
        return (
          <div key={f.name}>
            {f.type === "rows"
              ? <><h3>{f.label}</h3><Rows f={f} value={def.core[f.name]} certificates={certificates} onChange={set} path={`${def.type}.${f.name}`} provider={def.provider} why={why} ids={`${id}-${f.name}`} /></>
              : (
                <label className={styles.fl} data-changed={was !== undefined || undefined}>
                  <span>{f.label}{f.unit ? ` (${f.unit})` : ""}</span>
                  <Input f={f} value={def.core[f.name]} certificates={certificates} onChange={set} invalid={errorId} example={exampleOf(`${def.type}.${f.name}`, def.provider)} />
                  {was !== undefined && <small>was {Array.isArray(was) ? was.join(", ") : String(was === "" ? "empty" : was)}</small>}
                </label>
              )}
            {errorId && rest.length > 0 && <p className={styles.bad} id={errorId}>{rest.map(p => p.message).join(" ")}</p>}
          </div>
        );
      })}
      {LINKS[def.type].filter(rule => typesFor(def.provider).some(t => t.id === rule.to)).map(rule => {
        const options = defs.filter(d => d.type === rule.to && d.key !== def.key);
        const now = def.links.filter(l => l.kind === rule.kind).map(l => l.to);
        if (options.length === 0) return <p key={rule.kind} className={shared.hint}>{rule.label}: add a {labelOf(rule.to).toLowerCase()} first.</p>;
        return rule.many
          ? (
            <fieldset key={rule.kind} className={styles.checks}>
              <legend>{rule.label}</legend>
              {options.map(o => <label key={o.key}><input type="checkbox" checked={now.includes(o.key)} onChange={e => setLinks(rule.kind, e.target.checked ? [...now, o.key] : now.filter(k => k !== o.key))} />{o.key}</label>)}
            </fieldset>
          )
          : (
            <label key={rule.kind} className={styles.fl}>
              <span>{rule.label}</span>
              <select className={shared.field} value={now[0] ?? ""} onChange={e => setLinks(rule.kind, e.target.value ? [e.target.value] : [])}>
                <option value="">none</option>
                {options.map(o => <option key={o.key} value={o.key}>{o.key}</option>)}
              </select>
            </label>
          );
      })}
      <Extras value={def.extras} provider={def.provider} needed={mine.map(p => (p.field ?? "").split(".")).filter(([top, name]) => top === "extras" && name in EXTRA_LABELS).map(([, name]) => name)} onChange={extras => onChange({ ...def, extras })} />
      {secrets.length > 0 && <div><h3>Secrets</h3>{secrets.map(s => <Secret key={s.id} id={s.id} name={s.name} />)}</div>}
      <button type="button" className={`${shared.btn} ${styles.removeDef}`} onClick={onDelete}>Remove from environment</button>
    </>
  );
}
