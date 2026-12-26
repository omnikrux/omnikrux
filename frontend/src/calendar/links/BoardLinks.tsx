import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { listLinks, makeLink, removeLink } from "../api/client";
import { SettingsCard, SettingsField, SettingsSection } from "../../features/settings/page";
import h from "../../features/settings/HubSettings.module.css";
import a from "../../features/settings/appPages.module.css";
import c from "./links.module.css";
import { day, linkUrl, OffNote, Shown, useOpenLinks, when } from "./Shown";

const MOST = 10;

/** Calendar settings, "Share the board" (Calendar Admins only): read-only board links for people without an account, each ending on its date. */
export function BoardLinks() {
  const client = useQueryClient();
  const links = useQuery({ queryKey: ["calendar", "links"], queryFn: listLinks, retry: false });
  const open = useOpenLinks();
  const [title, setTitle] = useState("");
  const [days, setDays] = useState("30");
  const [made, setMade] = useState<{ title: string; url: string } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const boards = links.data?.boards;
  if (!Array.isArray(boards)) return null;  // not a Calendar Admin, or still loading
  const on = open.data?.on === true;
  const n = Number(days);
  const fine = title.trim() !== "" && Number.isInteger(n) && n >= 1 && n <= 365 && boards.length < MOST;

  async function run(work: () => Promise<void>) {
    setProblem(null); setBusy(true);
    try { await work(); await client.invalidateQueries({ queryKey: ["calendar", "links"] }); } catch (e) { setProblem(failure(e)); } finally { setBusy(false); }
  }
  const make = () => run(async () => {
    const got = await makeLink({ kind: "board", title: title.trim(), days: n });
    setMade({ title: got.title, url: linkUrl(open.data?.address ?? "", `/shared-board/${got.secret}`) });
    setTitle(""); setDays("30");
  });

  return <SettingsSection id="share-board" title="Share the board" hint="Someone without an account can see the task board read only: column names and each task's title, label and due date. Never notes, steps, owners or files. Done tasks show for 14 days.">
    <SettingsCard>
      <OffNote q={open} />
      {on && <form className={c.board} onSubmit={e => { e.preventDefault(); if (fine && !busy) void make(); }}>
        <SettingsField label="Who it is for" hint="Shown as the page's title, up to 80 characters.">
          <input value={title} maxLength={80} placeholder="Platform team status" onChange={e => setTitle(e.target.value)} />
        </SettingsField>
        <SettingsField label="Ends after" unit="days">
          <input type="number" min={1} max={365} step={1} value={days} onChange={e => setDays(e.target.value)} />
        </SettingsField>
        <button type="submit" className={h.primary} disabled={!fine || busy}>Make board link</button>
      </form>}
      {on && boards.length >= MOST && <p className={a.note} role="status">There are {MOST} board links. Remove one to make another.</p>}
      {made && <Shown url={made.url} label={`Address for ${made.title}`} />}
      <span className={`${a.note} ${a.live}`} role="alert" data-problem="">{problem ?? ""}</span>
    </SettingsCard>
    {boards.length > 0 && <SettingsCard padded={false}>
      <div className={a.flush}><table className={`${h.table} ${a.stackRows}`}>
        <thead><tr><th>Link</th><th>Ends</th><th>Last opened</th><th><span className={a.live}>Remove</span></th></tr></thead>
        <tbody>{boards.map(b => <tr key={b.id}>
          <td>{b.title}</td>
          <td data-label="Ends">{b.ends_at ? day(b.ends_at) : ""}</td>
          <td data-label="Last opened">{b.last_used_at ? when(b.last_used_at) : "Not yet"}</td>
          <td><button type="button" className={h.btn} disabled={busy} aria-label={`Remove ${b.title}`} onClick={() => void run(() => removeLink(b.id))}>Remove</button></td>
        </tr>)}</tbody>
      </table></div>
    </SettingsCard>}
  </SettingsSection>;
}
