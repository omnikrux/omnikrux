// Add a server: first the way (a small program that reports, or a Prometheus that already knows the
// machines), then for the program a name and the commands and key, shown once.

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useCan } from "../../api/useCan";
import { getAddress } from "../../features/settings/api/hubAccounts";
import { useAddServer, type ServerCreated } from "./api";
import { KeyWindow } from "./KeyWindow";
import { NODE_EXPORTER_HELP } from "./words";
import v from "../alerts/silences/Silences.module.css";

export function AddServer({ start, back, open, sources }: { start: "install" | null; back(): void; open(id: string): void; sources(): void }) {
  const operator = useCan("monitoring", "operator");
  const add = useAddServer();
  const [way, setWay] = useState<"install" | "prom" | null>(start);
  const [name, setName] = useState("");
  // The commands call the saved public address and OmniKrux never guesses one. Not readable (no hub role): the server still answers.
  const addr = useQuery({ queryKey: ["hub", "address"], queryFn: getAddress, retry: false, enabled: operator });
  const noAddress = addr.data !== undefined && !addr.data.address;
  const [made, setMade] = useState<ServerCreated | null>(null);
  if (!operator) return <section className={v.view} aria-label="Add a server"><p className={v.empty}>Only someone who can change Monitoring can add a server.</p></section>;
  if (made) return <section className={v.view} aria-label="Add a server"><KeyWindow made={made} close={() => open(made.id)} /></section>;
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (name.trim() && !noAddress && !add.isPending) add.mutate({ name: name.trim(), paused: false }, { onSuccess: setMade });
  };
  return (
    <section className={v.view} aria-label="Add a server">
      <div className={v.head}>
        <button type="button" className={v.small} onClick={back}>Back</button>
        <h2 className={v.headTitle}>Add a server</h2>
      </div>
      {way === null && (
        <div className={v.actions}>
          <button type="button" className={v.primary} onClick={() => setWay("install")}>Install a small program</button>
          <button type="button" className={v.secondary} onClick={() => setWay("prom")}>I already use Prometheus</button>
        </div>
      )}
      {way === "install" && (
        <form className={v.form} onSubmit={submit}>
          <p className={v.empty}>The commands download a program and run it. Open OmniKrux with https when you can: over plain http, someone on the same network could change the program on its way.</p>
          {noAddress && <p className={v.problem} role="status">The commands call an address saved in Settings, and none is saved yet. <a href="#/settings/address">Save the public address in Settings</a> first.</p>}
          <label className={v.field}>
            <span className={v.label}>Name of the server</span>
            <input className={v.input} value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />
          </label>
          {add.error && <p className={v.formError} role="alert">{add.error.message}</p>}
          <div className={v.actions}>
            <button type="submit" className={v.primary} aria-disabled={!name.trim() || noAddress || add.isPending || undefined}>{add.isPending ? "Adding…" : "Add and show the commands"}</button>
          </div>
        </form>
      )}
      {way === "prom" && (
        <div className={v.note}>
          <p>{NODE_EXPORTER_HELP}</p>
          <p>Its servers appear in the list as soon as it is connected.</p>
          <div className={v.actions}><button type="button" className={v.primary} onClick={sources}>Go to Sources</button></div>
        </div>
      )}
    </section>
  );
}
