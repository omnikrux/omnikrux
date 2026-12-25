import { useState } from "react";
import { useInstalled } from "../../features/shell/installedApps";
import { failure } from "../../api/http";
import type { Plan } from "../../api/types";
import s from "../Secops.module.css";
import { Empty, Head } from "../parts";
import { HostsView } from "./Hosts";
import { AgentPlanDialog, KubePlanDialog } from "./PlanDialogs";
import { FoundWazuh } from "./Found";
import { InstallFlow, LinkForm } from "./SetUp";
import { SourcesView } from "./Sources";
import { Dialog } from "./Dialog";
import { clock, machineId, useAgentPlan, useHosts, useNodesPlan, useReadNow, useSourcePlan, useSources, useStatus, useUnlink, type AgentPlan, type Source, type Status } from "./api";
import i from "./Siem.module.css";

// shortcut: the agent group is always "default", add a picker when people ask for groups.
const GROUP = "default";

function AddToWazuh({ x, onPlan, onClose }: { x: Source; onPlan: (p: Plan) => void; onClose: () => void }) {
  const mk = useSourcePlan(), [v, setV] = useState<Record<string, string>>({});
  return (
    <Dialog title={`Add ${x.name} to Wazuh`} onClose={onClose} wide>
      <pre className={i.pre}>{x.block}</pre>
      {x.secret_names.map(n => <label key={n}>{n}<input className="okx-input" type="password" autoComplete="off" value={v[n] ?? ""} onChange={e => setV({ ...v, [n]: e.target.value })} /></label>)}
      <p className={s.tiny} style={{ margin: 0 }}>Secrets are write-only and stored encrypted. The Wazuh server restarts, about 1 minute.</p>
      {mk.error && <p className={s.err} role="alert">{failure(mk.error)}</p>}
      <div className={i.foot}><button className="okx-btn" onClick={onClose}>Cancel</button>
        <button className="okx-btn okx-btn--primary" disabled={mk.isPending || x.secret_names.some(n => !v[n])} onClick={() => mk.mutateAsync({ id: x.id, secrets: v }).then(onPlan, () => undefined)}>Show the plan</button></div>
    </Dialog>
  );
}

function Line({ st }: { st: Status }) {
  const w = st.wazuh, c = st.coverage;
  if (!w) return null;
  return (
    <div className={i.line}>
      <b>Wazuh{w.version ? ` ${w.version}` : ""} {st.mode === "linked" || st.mode === "found" ? "linked" : st.mode === "installing" ? "installing" : "installed"}</b>
      {c && <span>{c.machines} machines, {c.covered} covered, {c.disconnected} disconnected</span>}
      <span>Last read {clock(w.last_read ?? st.read_at)}</span>
    </div>
  );
}

export function SiemPage({ admin }: { admin: boolean }) {
  const hasKube = useInstalled().has("kubernetes");
  const st = useStatus(), [view, setView] = useState<"hosts" | "sources">("hosts"), [setup, setSetup] = useState<"" | "link" | "install">("");
  const mode = st.data?.mode, on = mode === "linked" || mode === "found" || mode === "installed";
  const hosts = useHosts(on && view === "hosts"), sources = useSources(on && view === "sources"), read = useReadNow();
  const agents = useAgentPlan(), nodes = useNodesPlan(), reset = useUnlink();
  const [agentPlan, setAgentPlan] = useState<AgentPlan | null>(null), [kube, setKube] = useState<{ plan: Plan; done: string; abandon?: boolean } | null>(null), [add, setAdd] = useState<Source | null>(null);
  // A failed "Read now" is old news once any later read has succeeded.
  const readError = Date.parse(st.data?.wazuh?.last_read ?? "") > read.submittedAt ? null : read.error;
  const err = agents.error ?? nodes.error ?? readError;
  if (st.isPending) return <><Head title="SIEM" /><p className={s.tiny}>Loading</p></>;
  if (st.error || !st.data) return <><Head title="SIEM" /><p className={s.err} role="alert">{failure(st.error)}</p></>;
  const status = st.data, bad = status.wazuh?.status === "error";
  if (mode === "none" || mode === "installing") {
    return (
      <div className={i.root}>
        <Head title="SIEM" />
        {mode === "installing" && <Empty title="Wazuh is installing">It shows here when it answers. Open the Kubernetes app to follow the pods. Changed your mind, or closed the plan without applying it? Start over forgets OmniKrux's record only. It removes nothing from the cluster.
          <div className={i.acts}><button className="okx-btn" disabled={!admin || reset.isPending} onClick={() => reset.mutate(undefined)}>Start over</button></div>
          {reset.error && <p className={s.err} role="alert">{failure(reset.error)}</p>}</Empty>}
        {mode === "none" && !setup && <FoundWazuh admin={admin} />}
        {mode === "none" && !setup && <Empty title="No SIEM linked">Findings, Exposure and Identity keep working without one. Link a Wazuh server you already run by its addresses{hasKube ? ", or install one in a cluster" : ""}.
          <div className={i.acts}><button className="okx-btn okx-btn--primary" disabled={!admin} title={admin ? undefined : "Only an Admin links a SIEM"} onClick={() => setSetup("link")}>Link my Wazuh</button></div>
          {hasKube && <><p className={s.lbl} style={{ marginTop: 12 }}>No Wazuh yet? Install it</p>
          <div className={i.acts}><button className="okx-btn" disabled={!admin} title={admin ? undefined : "Only an Admin installs a SIEM"} onClick={() => setSetup("install")}>Install Wazuh</button></div></>}{!admin && <p className={s.tiny} style={{ marginTop: 8 }}>Only an Admin links{hasKube ? " or installs" : ""} a SIEM.</p>}</Empty>}
        {mode === "none" && setup === "link" && <LinkForm onDone={() => setSetup("")} onCancel={() => setSetup("")} />}
        {mode === "none" && setup === "install" && <InstallFlow onCancel={() => setSetup("")} onPlan={plan => setKube({ plan, done: "Wazuh is installed. It shows here once it has been read.", abandon: true })} />}
        {kube && <KubePlanDialog key="kube" plan={kube.plan} done={kube.done} onAbandon={kube.abandon ? () => reset.mutate(undefined) : undefined} onClose={() => setKube(null)} />}
      </div>
    );
  }
  const data = view === "hosts" ? hosts : sources;
  return (
    <div className={i.root}>
      <Head title="SIEM" action={<>
        <div className={s.seg} role="group" aria-label="View"><button aria-pressed={view === "hosts"} onClick={() => setView("hosts")}>Hosts</button><button aria-pressed={view === "sources"} onClick={() => setView("sources")}>Log sources</button></div>
        <button className="okx-btn okx-btn--sm" disabled={read.isPending} onClick={() => read.mutate(undefined)}>{read.isPending ? "Reading" : "Read now"}</button></>} />
      <Line st={status} />
      {bad && <p className={i.banner} role="alert">Alerts not read. {status.wazuh?.error ?? "The indexer is unreachable."} Numbers from before are marked with their time. Agents are still shown.</p>}
      {data.data?.stale && <p className={s.tiny}>Showing the read of {clock(data.data.read_at)}.</p>}
      {err && <p className={s.err} role="alert">{failure(err)}</p>}
      {data.isPending && <div className={i.skel} aria-busy="true"><span /><span /><span /></div>}
      {data.error && <p className={s.err} role="alert">{failure(data.error)}</p>}
      {view === "hosts" && hosts.data && <HostsView data={hosts.data} status={status} admin={admin} onInstall={ids => agents.mutate({ machine_ids: ids.map(machineId), agent_group: GROUP }, { onSuccess: setAgentPlan })} onNodes={c => nodes.mutate(c, { onSuccess: plan => setKube({ plan, done: "Agents are running on every node. They show as connected once they report." }) })} />}
      {view === "sources" && sources.data && <SourcesView data={sources.data} status={status} admin={admin} onAdd={setAdd} />}
      {agentPlan && <AgentPlanDialog plan={agentPlan} group={GROUP} onClose={() => setAgentPlan(null)} />}
      {kube && <KubePlanDialog plan={kube.plan} done={kube.done} onClose={() => setKube(null)} />}
      {add && !kube && <AddToWazuh x={add} onPlan={plan => { setKube({ plan, done: "Added. Waiting for the first event." }); setAdd(null); }} onClose={() => setAdd(null)} />}
    </div>
  );
}
