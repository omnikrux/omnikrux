import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { HowToGet } from "./page/HowToGet";
import { GUIDE, KUBECONFIG } from "./howto";
import { onDialogOpened } from "../chrome/dialogLifecycle";
import { useQueryClient } from "@tanstack/react-query";
import { failure, HttpError } from "../../api/http";
import { importKubeconfig } from "../../api/useClusters";
import s from "./CloudSettings.module.css";

/** The kubeconfig form; the page header (or the empty card) opens and closes it. */
export function ImportKubeconfig({ open }: { open: boolean }) {
  const client = useQueryClient();
  const id = useId();
  const readId = useRef(0);
  const importId = useRef(0); // an import answer that lands after the panel was closed is dropped
  const [kubeconfig, setKubeconfig] = useState("");
  const [reading, setReading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [added, setAdded] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  // A dialog opening over the page (Connect an account) leaves no old import error behind it.
  useEffect(() => onDialogOpened(() => setError(null)), []);

  async function read(file: File) {
    const readingId = ++readId.current;
    setReading(true);
    setKubeconfig("");
    setError(null);
    setAdded(null);
    try {
      const contents = await file.text();
      if (readId.current === readingId) setKubeconfig(contents);
    } catch {
      if (readId.current === readingId) setError("Couldn't read the kubeconfig file. Choose it again or paste its contents.");
    } finally {
      if (readId.current === readingId) setReading(false);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || reading || !kubeconfig.trim()) return;
    const mine = ++importId.current;
    setBusy(true);
    setAdded(null);
    setError(null);
    try {
      const clusters = await importKubeconfig(client, kubeconfig);
      if (mine !== importId.current) return;
      setAdded(clusters.map(cluster => cluster.name));
      setKubeconfig("");
    } catch (err) {
      if (mine !== importId.current) return;
      setError(err instanceof HttpError || err instanceof TypeError ? failure(err) : "Couldn't import the kubeconfig. Try again.");
    } finally {
      if (mine === importId.current) setBusy(false);
    }
  }

  // A kubeconfig can hold tokens and client keys: it is kept only while the import is open (also
  // after a failure, to correct it). Closing it clears it; leaving Settings unmounts it.
  function forget() {
    readId.current++;
    importId.current++;
    setBusy(false);
    setReading(false);
    setKubeconfig("");
    setError(null);
    setAdded(null);
  }

  useEffect(() => { if (!open) forget(); }, [open]);

  if (!open) return null;
  return <div className={s.import}>
    <form onSubmit={submit} autoComplete="off" className={s.importForm}>
      <HowToGet id="kubeconfig" steps={KUBECONFIG} docs={GUIDE + "cloud"} />
      <label className={s.field} htmlFor={`${id}-file`}>Choose a kubeconfig file</label>
      <input id={`${id}-file`} type="file" disabled={busy} onChange={event => {
        const file = event.currentTarget.files?.[0];
        event.currentTarget.value = "";
        if (file) void read(file);
      }} />
      <label className={s.field}>
        Or paste a kubeconfig
        <textarea value={kubeconfig} rows={5} autoComplete="off" spellCheck={false} disabled={busy} className={s.secret}
          onChange={event => {
            readId.current++;
            setReading(false);
            setKubeconfig(event.currentTarget.value);
          }} />
      </label>
      <div><button type="submit" disabled={busy || reading || !kubeconfig.trim()}>{busy ? "Importing…" : "Import kubeconfig"}</button></div>
      {reading && <p className={s.muted}>Reading the file…</p>}
      {error && <p className={s.warning} role="alert">{error}</p>}
      {added && <p className={s.result} aria-live="polite">{added.length ? `Added ${added.join(", ")}.` : "No clusters were added."}</p>}
    </form>
  </div>;
}
