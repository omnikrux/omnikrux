import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { plural } from "../discovery/parts";
import type { Environment } from "./api";
import { Panel } from "./Environments";
import { getSaveForm, saveAsTemplate, type SaveField } from "./templatesApi";
import shared from "../Infra.module.css";
import styles from "./Build.module.css";

/** Sizes, counts and names are what people change between uses; everything else stays as designed. */
const USUAL = /(size|count|min|max|nodes|desired|replicas|disk|storage|domain)/;
const id = (f: SaveField) => `${f.key}:${f.path}`;

export default function SaveTemplate({ env, onClose }: { env: Environment; onClose(): void }) {
  const form = useQuery({ queryKey: ["infra", "environment", env.id, "template"], queryFn: () => getSaveForm(env.id), retry: false });
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [prefix, setPrefix] = useState(false);
  const [chosen, setChosen] = useState<Set<string> | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const qc = useQueryClient();
  const fields = form.data?.fields ?? [];
  const picks = chosen ?? new Set(fields.filter(f => USUAL.test(f.path)).map(id));
  const toggle = (f: SaveField) => setChosen(() => { const next = new Set(picks); if (!next.delete(id(f))) next.add(id(f)); return next; });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setFailed(null);
    saveAsTemplate(env.id, { name, description, prefix, params: fields.filter(f => picks.has(id(f))).map(f => ({ key: f.key, path: f.path })) }).then(() => {
      void qc.invalidateQueries({ queryKey: ["infra", "templates"] });
      setSaved(true);
      setBusy(false);
    }, err => { setFailed(failure(err)); setBusy(false); });
  };
  return (
    <Panel title={`Save ${env.service} / ${env.name} as a template`} onClose={onClose}>
      {saved ? (
        <div className={shared.pathForm}>
          <p role="status">Saved {name}. {env.name} is not changed.</p>
          <a className={`${shared.btn} ${shared.btnPrimary}`} href="#/infra/build/templates">Open templates</a>
        </div>
      ) : (
        <form className={shared.pathForm} onSubmit={submit}>
          <p className={shared.hint}>A template keeps the design, never the secrets: each use makes new ones. The values you tick become parameters, asked for every time the template is used.</p>
          {form.isPending && <p className={shared.hint} role="status">Reading the environment…</p>}
          {form.isError && <p className={shared.alert} data-tone="bad" role="alert">{failure(form.error)}</p>}
          {form.data && (
            <>
              <label className={styles.fl}><span>Template name</span><input className={shared.field} required maxLength={80} placeholder="Web service with a database" value={name} onChange={e => setName(e.target.value)} /></label>
              <label className={styles.fl}><span>Description</span><textarea className={shared.field} maxLength={500} rows={2} value={description} onChange={e => setDescription(e.target.value)} /></label>
              <label><input type="checkbox" checked={prefix} onChange={e => setPrefix(e.target.checked)} /> Ask for a name prefix for the resources</label>
              {fields.length > 0 ? (
                <fieldset className={styles.replicaFields}>
                  <legend>Parameters</legend>
                  {fields.map(f => (
                    <label key={id(f)}><input type="checkbox" checked={picks.has(id(f))} onChange={() => toggle(f)} /> {f.key} {f.label.toLowerCase()} <small>now {String(f.value)}</small></label>
                  ))}
                </fieldset>
              ) : <p className={shared.hint}>This environment has no values to make parameters of. It saves as it is.</p>}
              {form.data.not_carried.length > 0 && (
                <section aria-label="Not kept">
                  <h3 className={styles.adoptHead}>Not kept in the template</h3>
                  <ul className={shared.plain}>{form.data.not_carried.map((n, i) => <li key={i} className={styles.adoptRow}><span><b>{n.key}: {n.what}</b><small>{n.reason}</small></span></li>)}</ul>
                </section>
              )}
              {failed && <p className={shared.alert} data-tone="bad" role="alert">{failed}</p>}
              <button type="submit" className={`${shared.btn} ${shared.btnPrimary}`} disabled={busy || !name.trim()}>{busy ? "Saving…" : `Save template with ${plural(picks.size, "parameter")}`}</button>
            </>
          )}
        </form>
      )}
    </Panel>
  );
}
