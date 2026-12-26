import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { listLinks, makeLink, removeLink, type LinkPart } from "../api/client";
import { SettingsCard, SettingsSection } from "../../features/settings/page";
import h from "../../features/settings/HubSettings.module.css";
import a from "../../features/settings/appPages.module.css";
import c from "./links.module.css";
import { linkUrl, OffNote, Shown, useOpenLinks, when } from "./Shown";

const PARTS: [LinkPart, string][] = [
  ["tasks", "My open tasks that have a due date"],
  ["oncall", "My on-call shifts"],
  ["daysoff", "My days off"],
  ["team", "The Team calendar"],
];
const ALL = PARTS.map(([p]) => p);

function Steps({ open }: { open: boolean }) {
  return <details className={c.steps} open={open}>
    <summary>How to add it to a phone</summary>
    <div className={c.phones}>
      <div><h4>iPhone</h4><ol>
        <li>Open Settings, then Apps, Calendar, Calendar Accounts.</li>
        <li>Choose Add Account, Other, then Add Subscribed Calendar.</li>
        <li>Paste the address and choose Next, then Save.</li>
      </ol></div>
      <div><h4>Android</h4><ol>
        <li>On a computer, open Google Calendar in the browser.</li>
        <li>Next to Other calendars, choose the plus, then From URL.</li>
        <li>Paste the address and choose Add calendar. Your phone shows it after its next sync.</li>
      </ol></div>
    </div>
  </details>;
}

/** Calendar settings, "On your phone": one private address per person with their own tasks, shifts, days off and the Team calendar. */
export function PhoneLink() {
  const client = useQueryClient();
  const links = useQuery({ queryKey: ["calendar", "links"], queryFn: listLinks, retry: false });
  const open = useOpenLinks();
  const mine = links.data?.feed ?? null;
  const [picked, setPicked] = useState<LinkPart[] | null>(null);
  const chosen = picked ?? mine?.parts ?? ALL;
  const [made, setMade] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const on = open.data?.on === true;

  async function run(work: () => Promise<void>) {
    setProblem(null); setBusy(true);
    try { await work(); await client.invalidateQueries({ queryKey: ["calendar", "links"] }); } catch (e) { setProblem(failure(e)); } finally { setBusy(false); }
  }
  const make = () => run(async () => {
    const got = await makeLink({ kind: "feed", parts: chosen });
    setMade(linkUrl(open.data?.address ?? "", `/calendar-feed/${got.secret}.ics`));
    setPicked(null);
  });
  const remove = (id: string) => run(async () => { await removeLink(id); setMade(null); });
  const toggle = (p: LinkPart, yes: boolean) => setPicked(yes ? ALL.filter(x => x === p || chosen.includes(x)) : chosen.filter(x => x !== p));

  return <SettingsSection id="phone" title="On your phone" hint="A private address your phone's calendar reads about once an hour. It shows only your own items, by title and time. Calendars from your connected accounts are not in it: your phone can add those itself.">
    <SettingsCard>
      <OffNote q={open} />
      {links.isError ? <p className={a.note} role="alert">{failure(links.error)} <button type="button" className={a.link} onClick={() => void links.refetch()}>Retry</button></p>
        : links.isPending ? <p className={a.note}>Loading…</p>
        : <>
          {mine && <p className={a.note} role="status">Your link was made on {when(mine.created_at)}. {mine.last_used_at ? `A phone last read it on ${when(mine.last_used_at)}.` : "No phone has read it yet."}</p>}
          {on && <fieldset className={c.parts}>
            <legend>Show on the phone</legend>
            {PARTS.map(([p, label]) => <label key={p}><input type="checkbox" checked={chosen.includes(p)} onChange={e => toggle(p, e.target.checked)} /> {label}</label>)}
          </fieldset>}
          {made && <Shown url={made} label="Your calendar address" />}
          {(on || mine) && <div className={c.actions}>
            {on && <button type="button" className={h.primary} disabled={busy || chosen.length === 0} onClick={() => void make()}>{mine ? "Replace link" : "Make link"}</button>}
            {mine && <button type="button" className={h.btn} disabled={busy} onClick={() => void remove(mine.id)}>Remove link</button>}
            {on && mine && <span className={a.note}>Replacing or removing it stops the old address at once.</span>}
          </div>}
          {on && chosen.length === 0 && <p className={a.note} role="status">Choose at least one thing to show.</p>}
          {(made || mine) && <Steps open={!!made} />}
          <span className={`${a.note} ${a.live}`} role="alert" data-problem="">{problem ?? ""}</span>
        </>}
    </SettingsCard>
  </SettingsSection>;
}
