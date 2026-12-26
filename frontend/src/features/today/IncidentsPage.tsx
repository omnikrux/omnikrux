import { useCan } from "../../api/useCan";
import { ago } from "../shell/NoticeBell";
import { incidentWords, useIncidentLines, type IncidentLine } from "./today";
import s from "./TodayView.module.css";

const when = (iso: string) => new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });

function Title({ i, link }: { i: IncidentLine; link: boolean }) {
  return link ? <a href={`#/monitoring/incidents/${encodeURIComponent(i.id)}`}><b>{i.title}</b></a> : <b>{i.title}</b>;
}

/** What is going on: open incidents and the ones closed in the last 7 days, for every signed-in person. Titles and lines are text, never HTML. */
export function IncidentsPage() {
  const q = useIncidentLines();
  const viewer = useCan("monitoring", "viewer");
  const reply = q.data;
  const open = reply?.state === "answered" ? reply.items.filter((i) => i.state !== "fixed") : [];
  const fixed = reply?.state === "answered" ? reply.items.filter((i) => i.state === "fixed") : [];
  const note = (text: string, retry = false) => <p className={retry ? s.problem : s.quiet} role={retry ? "alert" : "status"}>{text}{retry && <> <button type="button" className="okx-btn okx-btn--sm" onClick={() => void q.refetch()}>Try again</button></>}</p>;
  return <div className={s.page}>
    <header className={s.top}><h1>What is going on</h1><p>Everybody with an account can read this page.</p></header>
    <div className={s.grid}><div className={s.main}>
      {!reply && !q.isError && note("Asking Monitoring…")}
      {!reply && q.isError && note("OmniKrux did not answer, so incidents are not known now.", true)}
      {reply?.state === "off" && note("An admin turned this page off.")}
      {reply?.state === "not_installed" && note("Monitoring is not installed, so there are no incidents here.")}
      {reply?.state === "not_answered" && note("Monitoring did not answer, so open incidents are not known now.", true)}
      {reply && q.isError && <p className={s.problem} role="alert">Couldn't refresh: showing what was read {ago(reply.read_at)}. <button type="button" className="okx-btn okx-btn--sm" onClick={() => void q.refetch()}>Try again</button></p>}
      {reply?.state === "answered" && <>
        <section className={s.card} aria-label="Open incidents">
          <div className={s.cardHead}><h2>Open now</h2></div>
          {open.length === 0 ? <p className={s.quiet}>No open incidents.</p>
            : <ul className={s.feed}>{open.map((i) => <li key={i.id}><time dateTime={i.since}>{ago(i.since)}</time><span><Title i={i} link={viewer} />. {incidentWords(i, ago)}.</span></li>)}</ul>}
        </section>
        {fixed.length > 0 && <section className={s.card} aria-label="Closed lately">
          <div className={s.cardHead}><h2>Closed lately</h2></div>
          <ul className={s.feed}>{fixed.map((i) => <li key={i.id}><time dateTime={i.since}>{ago(i.since)}</time>
            <span><Title i={i} link={viewer} />. {incidentWords(i, ago)}.
              <span className={s.faint}>From {when(i.since)}{i.until && ` to ${when(i.until)}`}{i.who && `, handled by ${i.who}`}</span></span></li>)}</ul>
        </section>}
      </>}
    </div></div>
  </div>;
}
