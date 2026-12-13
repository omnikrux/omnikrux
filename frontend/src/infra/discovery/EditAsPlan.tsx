import { useEffect, useRef, useState } from "react";
import { failure, getJson, postJson } from "../../api/http";
import { setMode } from "../code/mode";
import base from "../Infra.module.css";
import type { Inspected } from "./api";
import { useChange, type Run } from "./codify";
import { accept, move, propose, type Split } from "./split";

type Target = Inspected["resource"];

const BASE = "/api/infra";
const wait = () => new Promise(done => setTimeout(done, 2000));
const readSplit = () => getJson<Split>(`${BASE}/split`);
const readOne = (id: string) => getJson<Inspected>(`${BASE}/resources/${encodeURIComponent(id)}`).then(x => x.resource);
// a state's name is lower case letters, digits and dashes, at most 90
const slug = (name: string) => name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 80).replace(/-+$/, "") || "resource";

/** The resource alone in an accepted state: the one it is in if that will do, else its own. */
async function acceptedState(r: Target, say: (s: string) => void): Promise<string> {
  let split = await readSplit();
  let now = await readOne(r.id);
  if (split.status === "none" || split.status === "out_of_date" || split.status === "failed" || !now.state_id) {
    say("Splitting what was found…");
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
  if (state?.accepted) return state.id;
  say("Accepting its state…");
  if (state?.count === 1) {
    await accept({ state_ids: [state.id] });
    return state.id;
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
  return own;
}

/** Writes the code and waits until this state's part of the run ends. */
async function write(r: Target, state_id: string) {
  const run = await postJson<Run>(`${BASE}/codify/adopt`, { resource_id: r.id, state_id });
  let now = run;
  for (;;) {
    const mine = now.states.find(s => s.state_id === state_id);
    if (mine && ["done", "needs_you", "failed", "cancelled"].includes(mine.step)) return mine;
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
    const state_id = await acceptedState(r, setStep);
    setStep("Writing the code…");
    const mine = await write(r, state_id);
    if (mine.step === "failed" || mine.step === "cancelled") throw new Error(mine.message ?? "The code was not written.");
    if (!open.current) return; // the drawer was closed: the run is on the Code screen
    if (mine.step === "needs_you") location.hash = "#/infra/code";
    else openPlan(mine.environment_id ?? (await readOne(r.id)).ownership!.environment_id!);
  });
  const own = r.ownership;
  const written = own?.environment_id && (own.status === "omnikrux" || r.status === "in_code" || r.status === "exceptions") ? own.environment_id : null;
  const codable = own?.status === "codable" && (!r.status || r.status === "not_yet");
  if (!written && !codable && !job.isPending && !job.isError) return null;
  return (
    <>
      <button type="button" className={`${base.btn} ${base.btnSm}`} disabled={job.isPending} onClick={() => (written ? openPlan(written) : job.mutate(undefined))}>Edit as a plan</button>
      {job.isPending && <p className={base.hint} role="status"><span className={base.spin} aria-hidden="true" /> {step} <a href="#/infra/code">Follow it on Code</a></p>}
      {job.isError && <p className={base.alert} data-tone="bad" role="alert"><span>{failure(job.error)} {r.name} is not in code yet.</span></p>}
    </>
  );
}
