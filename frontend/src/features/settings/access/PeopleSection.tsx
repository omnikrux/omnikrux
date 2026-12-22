import { Fragment, useState } from "react";
import { deleteEmpty, failure, postJson } from "../../../api/http";
import s from "../SettingsView.module.css";
import h from "../HubSettings.module.css";
import a from "./Access.module.css";
import { Drawer } from "../Drawer";
import { useConfirm } from "../../shell/ReviewSheet";
import { useSignedIn } from "../../../api/session";
import { useInvites, usePeople, useReload, useScopes, useSso } from "./data";
import { InviteDrawer, LinkResult } from "./InviteDrawer";
import { GrantChip, GrantPicker, Summary } from "./GrantPicker";
import { chips, choiceOf, emptyChoice, initials, plan, removalOrder, scopeWords, specs, type Chip, type Choice, type GrantRow, type Invite, type MadeInvite, type People, type Person, type SubjectKind } from "./model";

type Row = { kind: SubjectKind; id: string; name: string; sub: string; grants: GrantRow[]; local?: boolean; password?: boolean; invite?: Invite };
type Editing = { subject: Row | null; chip: Chip | null };
const VIEWS = [["all", "Everyone"], ["people", "People"], ["groups", "SSO groups"]] as const;

const count = (n: number) => n === 1 ? "1 person signed in" : `${n} people signed in`;
const removeGrant = (id: string) => deleteEmpty(`/api/hub/grants/${encodeURIComponent(id)}`);

const day = (iso: string) => new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

/** Groups, people, open invites and the local account as table rows. A person with only group access is listed under People. */
function rows({ users, grants }: People, invites: Invite[]) {
  const of = (kind: SubjectKind, id: string) => grants.filter(g => g.subject_kind === kind && g.subject === id);
  const sso = users.filter(u => u.kind === "sso");
  const groups: Row[] = [...new Set(grants.filter(g => g.subject_kind === "group").map(g => g.subject))].sort()
    .map(name => ({ kind: "group", id: name, name, sub: count(sso.filter(u => u.groups.includes(name)).length), grants: of("group", name) }));
  const people: Row[] = users.filter(u => u.kind !== "break_glass").map((u): Row => {
    const own = of("user", u.id);
    if (u.kind === "local") return { kind: "user", id: u.id, name: u.name, grants: own, password: true, sub: [u.email, `Signs in with a password${u.totp ? " and an authenticator" : ", sign-in reset, waiting for them"}`, own.length ? null : "No access yet"].filter(Boolean).join(". ") };
    const through = u.groups.filter(g => groups.some(r => r.id === g));
    return { kind: "user", id: u.id, name: u.name, grants: own, sub: [u.email, through.length ? `Through groups: ${through.join(", ")}` : own.length ? null : "No access yet"].filter(Boolean).join(". ") };
  }).sort((x, y) => x.name.localeCompare(y.name));
  const invited: Row[] = invites.map(i => ({ kind: "user", id: i.id, name: i.name, invite: i, grants: i.grants.map((g, n) => ({ ...g, id: `${i.id}-${n}`, subject_kind: "user", subject: i.id })),
    sub: [i.email, `${i.reset ? "Sign-in reset" : "Invited"}${i.created_by ? ` by ${i.created_by}` : ""}, the link works until ${day(i.expires_at)}`].filter(Boolean).join(". ") }));
  const local: Row[] = users.filter(u => u.kind === "break_glass").map(u => ({ kind: "user", id: u.id, name: u.username ?? u.name, sub: `Local administrator, ${u.totp ? "authenticator on" : "password only"}, ${u.last_seen_at ? "used before" : "never used"}`, grants: [], local: true }));
  return { groups, people, invited, local };
}

export function PeopleSection({ admin }: { admin: boolean }) {
  const people = usePeople();
  const sso = useSso();
  const invites = useInvites();
  const me = useSignedIn();
  const scopes = useScopes();
  const reload = useReload();
  const [view, setView] = useState<(typeof VIEWS)[number][0]>("all");
  const [find, setFind] = useState("");
  const [editing, setEditing] = useState<Editing | null>(null);
  const [more, setMore] = useState<string | null>(null);
  const [back, setBack] = useState<string | null>(null); // whose "…" takes focus back after Escape
  const [problem, setProblem] = useState<string | null>(null);
  const [ended, setEnded] = useState<string | null>(null);
  const [ask, sheet] = useConfirm();
  const [inviting, setInviting] = useState(false);
  const [link, setLink] = useState<{ made: MadeInvite; words: string } | null>(null);

  if (people.isError) return <p role="alert" className={h.err}>People and grants could not be read. {failure(people.error)}</p>;
  if (!people.data) return <p className={s.notice} role="status">Reading who has access…</p>;
  const all = rows(people.data, invites.data ?? []);
  const match = (r: Row) => `${r.name} ${r.sub}`.toLowerCase().includes(find.trim().toLowerCase());
  const label = sso.data?.label;
  const sections = ([
    [label ? `SSO groups, from ${label}` : "SSO groups", view === "people" ? [] : all.groups],
    [view === "people" ? "People" : "People with their own grants", view === "groups" ? [] : view === "people" ? all.people : all.people.filter(r => r.grants.length > 0)],
    ["Invited, not signed in yet", view === "groups" ? [] : all.invited],
    ["Local account", view === "all" ? all.local : []],
  ] as [string, Row[]][]).map(([title, list]) => [title, list.filter(match)] as const).filter(([, list]) => list.length > 0);

  // The "…" takes focus back once the question is answered.
  const closeMore = (row: Row) => { setBack(`${row.kind}-${row.id}`); setMore(null); };

  async function removeAll(row: Row) {
    closeMore(row);
    if (!await ask({ title: `Remove every grant of ${row.name}?`, text: `Access through groups stays.${row.kind === "user" && !row.local ? " To take them out of OmniKrux, use Remove person." : ""}`, confirmLabel: "Remove all grants", danger: true })) return;
    setProblem(null);
    try { for (const id of removalOrder(row.grants.map(g => g.id), row.grants)) await removeGrant(id); }
    catch (e) { setProblem(failure(e)); }
    await reload();
  }

  async function removePerson(row: Row) {
    closeMore(row);
    if (!await ask({ title: `Remove ${row.name} from OmniKrux?`, confirmLabel: "Remove person", danger: true,
      text: "Goes: their sign-in and sessions, the service tokens they made, invites and reset links (also the ones they made), every grant of their own, and the mail and calendar accounts only they use. A shared account goes to someone who already uses it and can open Accounts, or else goes too. Stays: the audit history, under their name. Email alert channels they set up stop sending until someone picks another account. If they sign in again through single sign-on, they start with no roles of their own; their groups' grants still count." })) return;
    setProblem(null);
    setEnded(null);
    try {
      await deleteEmpty(`/api/hub/people/${encodeURIComponent(row.id)}`);
      setEnded(`${row.name} was removed.`);
    } catch (e) { setProblem(failure(e)); }
    await reload();
  }

  async function endSessions(row: Row) {
    closeMore(row);
    if (!await ask({ title: `Sign ${row.name} out everywhere?`, text: "Their open pages need a new sign-in, and the service tokens they made stop working.", confirmLabel: "End sessions", danger: true })) return;
    setProblem(null);
    setEnded(null);
    try {
      await deleteEmpty(`/api/hub/people/${encodeURIComponent(row.id)}/sessions`);
      setEnded(`${row.name} is signed out everywhere.`);
    } catch (e) { setProblem(failure(e)); }
    await reload();
  }

  async function resetSignIn(row: Row) {
    closeMore(row);
    if (!await ask({ title: `Reset the sign-in of ${row.name}?`, text: "Their password and authenticator stop working and they are signed out. You get a new one-time link for them.", confirmLabel: "Reset sign-in", danger: true })) return;
    setProblem(null);
    try {
      const made = await postJson<MadeInvite>(`/api/hub/people/${encodeURIComponent(row.id)}/reset`);
      setLink({ made, words: `${row.name} can set a new password and authenticator with this link.` });
    } catch (e) { setProblem(failure(e)); }
    await reload();
  }

  async function cancelInvite(row: Row) {
    closeMore(row);
    if (!await ask({ title: `Cancel the invite for ${row.name}?`, text: "The link stops working.", confirmLabel: "Cancel invite", cancelLabel: "Keep it", danger: true })) return;
    setProblem(null);
    try { await deleteEmpty(`/api/hub/invites/${encodeURIComponent(row.id)}`); }
    catch (e) { setProblem(failure(e)); }
    await reload();
  }

  return <>
    <div className={a.bar}>
      <div className={a.seg} role="group" aria-label="Show">{VIEWS.map(([id, words]) => <button key={id} type="button" aria-pressed={view === id} onClick={() => setView(id)}>{words}</button>)}</div>
      <input className={a.find} aria-label="Find a person or group" placeholder="Find a person or group" value={find} onChange={e => setFind(e.target.value)} />
      {admin && <span className={`${a.grants} ${s.push}`}>
        <button type="button" className={h.btn} onClick={() => setInviting(true)}>Invite a person</button>
        <button type="button" className={a.primary} onClick={() => setEditing({ subject: null, chip: null })}>Add grant</button>
      </span>}
    </div>
    {problem && <p role="alert" className={h.err}>{problem}</p>}
    {ended && <p role="status" className={h.sm}>{ended}</p>}
    <div className={a.tableCard}><table className={a.table}>
      <thead><tr><th>Who</th><th>What they can do</th><th><span className={s.sr}>Actions</span></th></tr></thead>
      <tbody>
        {sections.length === 0 && <tr><td colSpan={3}>{find ? "Nobody matches." : view === "groups" ? "No group has a grant yet. Add one with the group's name as your provider sends it." : "Nobody here yet."}</td></tr>}
        {sections.map(([title, list]) => <Fragment key={title}>
          <tr className={a.sep}><td colSpan={3}>{title}</td></tr>
          {list.map(row => <tr key={`${row.kind}-${row.id}`}>
            <td><div className={a.who}><span className={a.avatar} data-kind={row.local ? "local" : row.kind}>{initials(row.name)}</span><div><b>{row.name}</b><small>{row.sub}</small></div></div></td>
            <td><span className={a.grants}>
              {row.local ? <GrantChip role="admin" words="all apps" /> : chips(row.grants).map(chip => <GrantChip key={chip.key} role={chip.role} words={scopeWords(chip.app, chip.scope, scopes.names)} onClick={admin && !row.invite ? () => setEditing({ subject: row, chip }) : undefined} />)}
              {admin && !row.local && !row.invite && <button type="button" className={a.addGrant} aria-label={`Add grant for ${row.name}`} onClick={() => setEditing({ subject: row, chip: null })}>Add grant</button>}
            </span></td>
            <td className={a.last}>{admin && (row.kind === "user" || row.grants.length > 0) && (more === `${row.kind}-${row.id}`
              ? <span onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setMore(null); }}
                onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); setBack(more); setMore(null); } }}>
                {row.invite ? <button type="button" onClick={() => void cancelInvite(row)} autoFocus>Cancel invite</button> : <>
                {row.kind === "user" && <button type="button" onClick={() => void endSessions(row)} autoFocus>End sessions</button>}
                {row.password && row.id !== me?.id && <button type="button" onClick={() => void resetSignIn(row)}>Reset sign-in</button>}
                {row.grants.length > 0 && <button type="button" onClick={() => void removeAll(row)} autoFocus={row.kind !== "user"}>Remove all grants</button>}
                {row.kind === "user" && !row.local && row.id !== me?.id && <button type="button" className={a.danger} onClick={() => void removePerson(row)}>Remove person</button>}</>}
              </span>
              :<button type="button" aria-label={`More for ${row.name}`} aria-expanded={false} autoFocus={back === `${row.kind}-${row.id}`} onClick={() => { setBack(null); setMore(`${row.kind}-${row.id}`); }}>…</button>)}</td>
          </tr>)}
        </Fragment>)}
      </tbody>
    </table></div>
    <p className={h.sm}>A person gets every grant of their groups plus their own.{admin && " Press a grant to edit it."}</p>
    {inviting && <InviteDrawer onClose={() => setInviting(false)} onGrant={() => { setInviting(false); setEditing({ subject: null, chip: null }); }} />}
    {link && <Drawer title="Sign-in reset" keep onClose={() => setLink(null)}><LinkResult {...link} onClose={() => setLink(null)} /></Drawer>}
    {editing && <GrantDrawer {...editing} data={people.data} scopes={scopes} onClose={() => setEditing(null)} />}
    {sheet}
  </>;
}

function GrantDrawer({ subject, chip, data, scopes, onClose }: Editing & { data: People; scopes: ReturnType<typeof useScopes>; onClose(): void }) {
  const reload = useReload();
  const noSso = useSso().data?.configured === false;
  const [choice, setChoice] = useState<Choice>(() => chip ? choiceOf(chip) : emptyChoice());
  const [kind, setKind] = useState<SubjectKind>("group");
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [ask, sheet] = useConfirm();

  const sso: Person[] = data.users.filter(u => u.kind !== "break_glass");
  const who = subject ? { kind: subject.kind, id: subject.id, name: subject.name } : { kind, id: typed.trim(), name: kind === "user" ? sso.find(u => u.id === typed)?.name ?? "" : typed.trim() };
  const wanted = specs(choice);
  const knownGroups = [...new Set([...sso.flatMap(u => u.groups), ...data.grants.filter(g => g.subject_kind === "group").map(g => g.subject)])].sort();
  const held = data.grants.filter(g => g.subject_kind === who.kind && g.subject === who.id);

  async function apply(work: () => Promise<void>) {
    setBusy(true);
    setProblem(null);
    try {
      await work();
      await reload();
      onClose();
    } catch (e) {
      setProblem(failure(e));
      setBusy(false);
      await reload(); // some of it may have been saved
    }
  }
  const remove = async (ids: string[]) => { for (const id of removalOrder(ids, data.grants)) await removeGrant(id); };
  const save = () => apply(async () => {
    const todo = plan(held, chip?.ids ?? [], wanted);
    for (const spec of todo.add) await postJson("/api/hub/grants", { subject_kind: who.kind, subject: who.id, ...spec });
    await remove(todo.remove);
  });

  return <><Drawer title={chip ? "Edit grant" : "Add grant"} onClose={onClose}>
    <form className={a.form} onSubmit={e => { e.preventDefault(); void save(); }}>
      {subject ? <div className={a.who}><span className={a.avatar} data-kind={subject.kind}>{initials(subject.name)}</span><div><b>{subject.name}</b><small>{subject.kind === "group" ? `SSO group, ${subject.sub}` : subject.sub}</small></div></div> : <>
        <div className={a.pills} role="group" aria-label="Give it to">
          {(["group", "user"] as const).map(k => <button key={k} type="button" className={a.pill} aria-pressed={kind === k} onClick={() => { setKind(k); setTyped(""); }}>{k === "group" ? "An SSO group" : "A person"}</button>)}
        </div>
        {kind === "group" ? <label className={h.field}>Group name
          <input value={typed} onChange={e => setTyped(e.target.value)} list="access-groups" required />
          <small>As your sign-in provider sends it.</small>
          <datalist id="access-groups">{knownGroups.map(g => <option key={g} value={g} />)}</datalist>
        </label> : <label className={h.field}>Person
          <select value={typed} onChange={e => setTyped(e.target.value)} required>
            <option value="">Choose someone</option>
            {sso.map(u => <option key={u.id} value={u.id}>{u.email ? `${u.name} (${u.email})` : u.name}</option>)}
          </select>
          <small>{noSso ? sso.length ? "Invited people appear here after they join." : "Nobody else can sign in yet. Close this and invite a person, or set up single sign-on." : "People appear here after their first sign-in."}</small>
        </label>}
      </>}
      <GrantPicker value={choice} onChange={setChoice} scopes={scopes} />
      <Summary subject={who.name} value={choice} scopes={scopes} />
      {problem && <p role="alert" className={h.err}>{problem}</p>}
      <div className={`${h.foot} ${a.stick}`}>
        {chip ? <button type="button" className={`${h.btn} ${a.danger}`} disabled={busy} onClick={() => void ask({ title: `Remove this grant from ${who.name}${chip.app.startsWith("*") ? ` on ${scopeWords(chip.app, null, scopes.names)}` : ""}?`, confirmLabel: "Remove grant", danger: true }).then(yes => { if (yes) void apply(() => remove(chip.ids)); })}>Remove grant</button> : <span />}
        <button type="button" className={h.btn} onClick={onClose}>Cancel</button>
        <button type="submit" className={h.primary} disabled={busy || !who.id || wanted.length === 0}>{busy ? "Saving…" : "Save grant"}</button>
      </div>
    </form>
  </Drawer>{sheet}</>;
}
