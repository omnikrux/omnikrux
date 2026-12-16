import { useEffect, useRef, useState } from "react";
import { failure, getJson, postJson } from "../../api/http";
import { setMode } from "../code/mode";
import base from "../Infra.module.css";
import type { Inspected } from "./api";
import styles from "./Discovery.module.css";
import { useChange, type Run } from "./codify";
import { accept, move, propose, type Split } from "./split";

type Target = Inspected["resource"];

const BASE = "/api/infra";
const ENDED = ["done", "needs_you", "failed", "cancelled"];
const wait = () => new Promise(done => setTimeout(done, 2000));
const readSplit = () => getJson<Split>(`${BASE}/split`);
const readOne = (id: string) => getJson<Inspected>(`${BASE}/resources/${encodeURIComponent(id)}`).then(x => x.resource);
// a state's name is lower case letters, digits and dashes, at most 90
const slug = (name: string) => name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 80).replace(/-+$/, "") || "resource";

/** The resource in an accepted state: the one it is in if that will do, else one of its own. */
async function acceptedState(r: Target, say: (s: string) => void): Promise<{ id: string; writing: string }> {
  let split = await readSplit();
  let now = await readOne(r.id);
  if (split.status === "none" || split.status === "out_of_date" || split.status === "failed" || !now.state_id) {
    say("Proposing the split again for all accounts…");
    if (split.status !== "running") await propose();
    split = await readSplit();
  }
  while (split.status === "running") {
    await wait();
    split = await readSplit();
  }
  if (split.status === "failed") throw new Error(split.error?.message ?? "The split could not be proposed.");
  now = await readOne(r.id);
  const state = split.states.find(s => s.id === now.state_id);
  // Writing an accepted state writes everything in it not in code yet, as "Adopt into a state" does.
  if (state?.accepted) return { id: state.id, writing: state.count > 1 ? `Writing the code for ${state.name}…` : "Writing the code…" };
  say("Accepting its state…");
  if (state?.count === 1) {
    await accept({ state_ids: [state.id] });
    return { id: state.id, writing: "Writing the code…" };
  }
  // It shares its proposed state (or has none): it gets one of its own, so nothing else is accepted.
  for (let n = 1; ; n++) {
    try {
      await move({ resource_ids: [r.id] }, "new", n === 1 ? slug(r.name) : `${slug(r.name)}-${n}`);
      break;
    } catch (err) {
      if (n > 8 || !failure(err).includes("is already used")) throw err;
    }
  }
  const own = (await readOne(r.id)).state_id!;
  await accept({ state_ids: [own] });
  return { id: own, writing: "Writing the code…" };
}

/** Writes the code and waits until this state's part of the run ends. */
async function write(r: Target, state_id: string) {
  const run = await postJson<Run>(`${BASE}/codify/adopt`, { resource_id: r.id, state_id });
  let now = run;
  // A state mid-step when we asked is written once more after it: only the run's end counts then.
  const first = run.states.find(s => s.state_id === state_id)?.step;
  const midStep = !!first && first !== "waiting" && !ENDED.includes(first);
  for (;;) {
    const mine = now.states.find(s => s.state_id === state_id);
    if (mine && ENDED.includes(mine.step) && (!midStep || now.status !== "running")) return mine;
    if (now.status !== "running") throw new Error("The code was not written. Try again.");
    await wait();
    now = await getJson<Run>(`${BASE}/codify/${run.id}`);
  }
}

const openPlan = (environment: string) => {
  setMode("code");
  location.hash = `#/infra/build/${encodeURIComponent(environment)}`;
};

/** One resource Build can write, straight to the plan editor with its code. */
export default function EditAsPlan({ resource: r }: { resource: Target }) {
  const open = useRef(true);
  useEffect(() => { open.current = true; return () => { open.current = false; }; }, []);
  const [step, setStep] = useState("");
  const job = useChange(async () => {
    setStep("Reading the split…");
    const state = await acceptedState(r, setStep);
    setStep(state.writing);
    const mine = await write(r, state.id);
    if (mine.step === "failed" || mine.step === "cancelled") throw new Error(mine.message ?? "The code was not written.");
    if (!open.current) return; // the drawer was closed: the run is on the Code screen
    if (mine.step === "needs_you" || !mine.environment_id) location.hash = "#/infra/code";
    else openPlan(mine.environment_id);
  });
  const own = r.ownership;
  const written = own?.environment_id && (own.status === "omnikrux" || r.status === "in_code" || r.status === "exceptions") ? own.environment_id : null;
  const codable = own?.status === "codable" && (!r.status || r.status === "not_yet");
  // Writing code changes the split and runs OpenTofu, so it is asked first.
  const [asking, setAsking] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const cancel = () => { setAsking(false); setTimeout(() => button.current?.focus(), 0); };
  if (!written && !codable && !job.isPending && !job.isError) return null;
  return (
    <>
      <button ref={button} type="button" className={`${base.btn} ${base.btnSm}`} disabled={job.isPending || asking} onClick={() => (written ? openPlan(written) : setAsking(true))}>Edit as a plan</button>
      {asking && !job.isPending && (
        <div className={styles.ownRow} role="group" aria-label={`Write the code for ${r.name}`} onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); cancel(); } }}>
          <p>OmniKrux first accepts where <b>{r.name}</b> belongs in the split, proposing the split again for all accounts if it is out of date, then runs OpenTofu to write the code. A state that is already accepted has all of its missing resources written. Nothing in the cloud changes. The first run downloads a provider, and a run stops only after its current step.</p>
          <button type="button" className={`${base.btn} ${base.btnSm} ${base.btnPrimary}`} autoFocus onClick={() => { setAsking(false); job.mutate(undefined); }}>Write the code</button>{" "}
          <button type="button" className={`${base.btn} ${base.btnSm}`} onClick={cancel}>Cancel</button>
        </div>
      )}
      {job.isPending && <p className={`${base.hint} ${styles.ownRow}`} role="status"><span className={base.spin} aria-hidden="true" /> {step} <a href="#/infra/code">Follow it on Code</a></p>}
      {job.isError && <p className={`${base.alert} ${styles.ownRow}`} data-tone="bad" role="alert"><span>{failure(job.error)} {r.name} is not in code yet.</span></p>}
    </>
  );
}
