import { useAssistantContext } from "../features/shell/assistant";
import { useEffect, useMemo, useState, type ReactElement } from "react";
import { failure } from "../api/http";
import { useMe } from "../api/session";
import { useCan } from "../api/useCan";
import { useFrameworks, useLibrary, useProcess, type Control, type Library } from "./api";
import s from "./Compliance.module.css";
import { Audits, ControlDocuments, Evidence, ISO_THEMES, Mine, Policies, Records, Soa } from "./Isms";
import { ControlEvidence, controlHash, Overview, ownerDue, Risks, ScanPage } from "./Process";
import { ControlStatus, controlState, stateWord } from "./Readiness";
import { useInstalled } from "../features/shell/installedApps";
import { Security, SECURITY, SECURITY_TITLE, SUMMARY, useSecops } from "./Security";
import { Access, ACCESS, ACCESS_TITLE } from "./Access";
import { FrameworkPage, Frameworks } from "./Frameworks";
import { TaskPage } from "./TaskPage";
import { PageTabs, type TabGroup, type TabPage } from "../design/PageTabs";

type Framework = "all" | "iso" | "soc2";
const FRAMEWORKS: { id: Framework; label: string }[] = [{ id: "all", label: "All controls" }, { id: "iso", label: "ISO 27001" }, { id: "soc2", label: "SOC 2" }];

const PLAIN = ["mine", "task", "risks", "policies", "records", "soa", "evidence", "audits", "frameworks", ...SECURITY, SUMMARY, ...ACCESS] as const;
type Page = { page: "overview" | "controls" | (typeof PLAIN)[number]; id?: string } | { page: "control" | "scan"; id: string };
function pageOf(hash: string): Page {
  const m = /^#\/compliance\/([a-z]+)(?:\/([^/?]+))?/.exec(hash);
  if (!m) return { page: "overview" };
  if (m[1] === "control") m[1] = "controls"; // the singular is what people type
  const plain = PLAIN.find(p => p === m[1]);
  if (plain) return { page: plain, id: m[2] && decodeURIComponent(m[2]) }; // a policy to open
  if (m[1] !== "controls" && m[1] !== "scans") return { page: "overview" };
  if (!m[2]) return { page: m[1] === "controls" ? "controls" : "overview" };
  return { page: m[1] === "controls" ? "control" : "scan", id: decodeURIComponent(m[2]) };
}

const isAccess = (page: Page["page"]): page is (typeof ACCESS)[number] => (ACCESS as readonly string[]).includes(page);
const isSecurity = (page: Page["page"]): page is (typeof SECURITY)[number] | typeof SUMMARY => (SECURITY as readonly string[]).includes(page) || page === SUMMARY;

function Iso({ id }: { id: string }) { return <span className={s.fw} data-fw="iso">A.{id}</span>; }
function Soc({ id }: { id: string }) { return <span className={s.fw} data-fw="soc2">{id}</span>; }

const title = <h1 className={s.sr}>Compliance</h1>;
// The company's records that have no page of their own.
const OWN_PAGE = new Set(["risk", "audit-period", "soa"]);

function useHash() {
  const [hash, setHash] = useState(() => location.hash);
  useEffect(() => {
    const on = () => setHash(location.hash);
    addEventListener("hashchange", on);
    return () => removeEventListener("hashchange", on);
  }, []);
  return hash;
}

export default function ComplianceApp() {
  const me = useMe();
  const viewer = useCan("compliance", "viewer");
  // A Member has only their own tasks: no menu, and nothing else is asked for.
  const hash = useHash();
  const task = /^#\/compliance\/task\/([^/?]+)/.exec(hash);
  if (!viewer) return <div className={s.app}>{title}<div className={s.main}>{!me.data ? <p className={s.hint} role="status">Loading…</p> : task ? <TaskPage id={decodeURIComponent(task[1])} /> : <Mine />}</div></div>;
  return <Full />;
}

function Full() {
  const hash = useHash();
  const library = useLibrary();
  const auditor = useCan("compliance", "auditor");
  const operator = useCan("compliance", "operator");
  const at = pageOf(hash);
  useAssistantContext({ app: "compliance", page: at.page });
  const { summary } = useSecops();
  const installed = useInstalled();
  const link = (id: string, label: string, count?: number): TabPage => ({ id, label, href: id === "overview" ? "#/compliance" : `#/compliance/${id}`, count });
  const groups: TabGroup[] = [
    { name: "Overview", pages: [link("overview", "Overview")] },
    { name: "Work", pages: [link("mine", "My tasks"), link("risks", "Risks"), link("records", "Records"), link("audits", "Audits")] },
    { name: "Library", pages: [link("controls", "Controls", library.data?.controls.length), link("policies", "Policies"), link("soa", "Applicability"), link("frameworks", "Own frameworks"), link("evidence", "Evidence")] },
    { name: "Security findings", pages: [...(summary ? [link(SUMMARY, "Summary")] : []), ...SECURITY.filter(p => p !== "cloud" || installed.has("infra")).map(p => link(p, SECURITY_TITLE[p]))] },
    ...(auditor || operator ? [{ name: "Who has access", pages: ACCESS.filter(p => auditor || (operator && p === "reviews")).map(p => link(p, ACCESS_TITLE[p])) }] : []),
  ];
  return (
    <div className={s.app}>
      {title}
      <div className={s.body}>
        <PageTabs label="Compliance sections" current={at.page === "scan" ? "overview" : at.page === "control" ? "controls" : at.page === "task" ? "mine" : at.page} groups={groups} />
        <div className={s.main}>
          {at.page === "overview" ? <Overview /> : at.page === "risks" ? <><Records title="Risks" only={id => id === "risk"} /><Risks /></>
            : at.page === "records" ? <Records title="Records" only={id => !OWN_PAGE.has(id)} /> : at.page === "policies" ? <Policies key={at.id} open={at.id} /> : at.page === "frameworks" ? (at.id ? <FrameworkPage key={at.id} id={at.id} /> : <Frameworks />) : at.page === "mine" ? <Mine /> : at.page === "task" ? <TaskPage id={at.id ?? ""} />
            : at.page === "scan" ? <ScanPage id={at.id} /> : isSecurity(at.page) ? <Security page={at.page} /> : isAccess(at.page) ? <Access page={at.page} /> : library.isError ? (
            <div className={s.alert} role="alert"><div><b>The controls could not be loaded</b>{failure(library.error)}</div><button type="button" className={s.btn} onClick={() => void library.refetch()}>Try again</button></div>
          ) : !library.data ? (
            <p className={s.hint} role="status">Loading the controls…</p>
          ) : at.page === "soa" ? (
            <Soa library={library.data} />
          ) : at.page === "evidence" ? (
            <Evidence library={library.data} />
          ) : at.page === "audits" ? (
            <Audits library={library.data} />
          ) : at.page === "control" ? (
            <ControlPage library={library.data} id={at.id} />
          ) : (
            <Controls library={library.data} />
          )}
        </div>
      </div>
    </div>
  );
}

function Controls({ library }: { library: Library }) {
  const [fw, setFw] = useState<Framework>("all");
  const [text, setText] = useState("");
  // "A.8.24", as the chips show it, finds 8.24.
  const q = text.trim().toLowerCase().replace(/^a\.\s*/, "");
  const [open, setOpen] = useState(false);
  const process = useProcess();
  const own = useFrameworks();
  const state = (id: string) => process.data?.scan ? controlState(process.data, id) : undefined;
  const { iso27001: iso, soc2 } = library.frameworks;
  // Which neutral controls cover each framework id.
  const covers = useMemo(() => {
    const by = new Map<string, Control[]>();
    for (const c of library.controls) for (const id of [...c.iso.map(i => `iso:${i}`), ...c.soc2.map(i => `soc2:${i}`)]) by.set(id, [...by.get(id) ?? [], c]);
    return by;
  }, [library]);
  const hit = (...words: string[]) => !q || words.some(w => w.toLowerCase().includes(q));

  const owners = new Map(process.data?.control_tasks?.map(t => [t.check, t]));
  const groups: { title: string; rows: ReactElement[] }[] = [];
  const add = (title: string, row: ReactElement) => { const g = groups.at(-1); if (g?.title === title) g.rows.push(row); else groups.push({ title, rows: [row] }); };
  if (fw === "all") {
    for (const c of library.controls) if (hit(c.id, c.title, c.guidance, ...c.iso, ...c.soc2) && (!open || state(c.id)?.kind === "open")) add(library.areas[c.area] ?? c.area,
      <li key={c.id}><a className={s.row} href={controlHash(c.id)}><span className={s.id}>{c.id}</span><span><b>{c.title}</b>{owners.has(c.id) && <span className={s.hint}> {ownerDue(owners.get(c.id)!)}</span>}</span><span className={s.stcol}>{state(c.id) && <span className={s.badge} data-g={state(c.id)!.kind === "met" ? "done" : state(c.id)!.kind === "open" ? "warn" : undefined}>{stateWord(state(c.id)!)}</span>}</span><span className={s.maps}>{c.iso.map(i => <Iso key={i} id={i} />)}{c.soc2.map(i => <Soc key={i} id={i} />)}</span></a></li>);
  } else {
    const items = fw === "iso" ? Object.entries(iso.items).map(([id, title]) => ({ id, title, group: ISO_THEMES[id.split(".")[0]] ?? "" }))
      : Object.entries(soc2.items).map(([id, it]) => ({ id, title: it.title, group: soc2.categories[it.category] ?? it.category }));
    for (const it of items) {
      const by = covers.get(`${fw}:${it.id}`) ?? [];
      if (!hit(it.id, it.title, ...by.map(c => c.id))) continue;
      add(it.group, <li key={it.id} className={s.row}>{fw === "iso" ? <Iso id={it.id} /> : <Soc id={it.id} />}<span>{it.title}</span>
        <span className={s.maps}>{by.map(c => <a key={c.id} href={controlHash(c.id)} title={c.title}>{c.id}</a>)}</span></li>);
    }
  }
  const shown = groups.reduce((n, g) => n + g.rows.length, 0);
  const total = fw === "all" ? library.controls.length : fw === "iso" ? Object.keys(iso.items).length : Object.keys(soc2.items).length;
  const noun = fw === "all" ? "controls" : fw === "iso" ? "Annex A controls" : "criteria";

  return (
    <section className={s.island} aria-labelledby="cmp-controls">
      <div className={s.head}>
        <h2 id="cmp-controls">Controls</h2>
        <div className={s.chips} role="group" aria-label="Framework">
          {FRAMEWORKS.map(f => <button key={f.id} type="button" className={s.chip} aria-pressed={fw === f.id} onClick={() => setFw(f.id)}>{f.label}</button>)}
          {own.data?.map(f => <a key={f.id} className={s.chip} href={`#/compliance/frameworks/${f.id}`}>{f.title}</a>)}
        </div>
        {fw === "all" && !!process.data?.scan && <button type="button" className={s.btn} aria-pressed={open} onClick={() => setOpen(!open)}>With open issues</button>}
        <label className={s.search}><span className={s.sr}>Find a control</span>
          <input type="search" value={text} onChange={e => setText(e.target.value)} placeholder="Find by id or words" /></label>
      </div>
      <p className={s.lede}>
        {fw === "all" ? "Each control is written once and counts for both frameworks: one piece of evidence covers every id it maps to."
          : fw === "iso" ? `${iso.title}: every control id, and the OmniKrux controls that cover it.`
          : `${soc2.title}, all five categories, and the OmniKrux controls that cover each criterion.`}
        <span className={s.count}>{shown === total ? `${total} ${noun}` : `${shown} of ${total} ${noun}`}</span>
      </p>
      {groups.length === 0 ? <p className={s.empty}>{open && !q ? "No control has an open issue." : `Nothing matches “${text.trim()}”. Try an id such as 8.13 or CC6.1.`}</p> : groups.map(g => (
        <div key={g.title} className={s.group}>
          <h3>{g.title}<span>{g.rows.length}</span></h3>
          <ul className={s.list} data-fw={fw}>{g.rows}</ul>
        </div>
      ))}
      <p className={s.note}>Titles and guidance are OmniKrux’s own short wording. The official ISO and AICPA text is not included; a company that owns the standards can keep that text alongside.</p>
    </section>
  );
}

function ControlPage({ library, id }: { library: Library; id: string }) {
  const c = library.controls.find(x => x.id === id);
  if (!c) return (
    <section className={s.island}><div className={s.empty}><b>There is no control {id}</b><p>It may have been renamed in a newer version. <a href="#/compliance/controls">See all controls</a></p></div></section>
  );
  const { iso27001: iso, soc2 } = library.frameworks;
  return (
    <>
      <section className={`${s.island} ${s.hero}`}>
        <div className={s.crumb}><a href="#/compliance/controls">Controls</a> / {library.areas[c.area] ?? c.area}</div>
        <h2>{c.title}</h2>
        <div className={s.maps}><span className={s.id}>{c.id}</span>{c.iso.map(i => <Iso key={i} id={i} />)}{c.soc2.map(i => <Soc key={i} id={i} />)}</div>
      </section>
      <div className={s.split}>
        <section className={`${s.island} ${s.card}`}><h3>What it asks</h3><p>{c.guidance}</p></section>
        <section className={`${s.island} ${s.card}`}><h3>Where it is covered</h3>
          <ul className={s.plain}>
            {c.iso.map(i => <li key={i} className={s.li}><Iso id={i} /><span>{iso.items[i]}</span><span className={s.r}>ISO 27001</span></li>)}
            {c.soc2.map(i => <li key={i} className={s.li}><Soc id={i} /><span>{soc2.items[i]?.title}</span><span className={s.r}>SOC 2, {soc2.categories[soc2.items[i]?.category] ?? ""}</span></li>)}
          </ul>
        </section>
      </div>
      <ControlStatus key={c.id} id={c.id} iso={c.iso} />
      <section id="cmp-control-evidence" tabIndex={-1} className={`${s.island} ${s.card}`}><h3>Evidence</h3><ControlEvidence id={c.id} /></section>
      <ControlDocuments id={c.id} />
    </>
  );
}
