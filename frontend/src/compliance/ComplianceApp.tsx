import { useAssistantContext } from "../features/shell/assistant";
import { useEffect, useMemo, useState, type ReactElement } from "react";
import { failure } from "../api/http";
import { useMe } from "../api/session";
import { useCan } from "../api/useCan";
import { useLibrary, useProcess, type Control, type Library } from "./api";
import s from "./Compliance.module.css";
import { Audits, ControlDocuments, Evidence, ISO_THEMES, Mine, Policies, Records, Soa } from "./Isms";
import { ControlEvidence, controlHash, Overview, Risks, ScanPage } from "./Process";
import { Security, SECURITY, SECURITY_TITLE, SUMMARY, useSecops } from "./Security";
import { Access, ACCESS, ACCESS_TITLE } from "./Access";

type Framework = "all" | "iso" | "soc2";
const FRAMEWORKS: { id: Framework; label: string }[] = [{ id: "all", label: "All controls" }, { id: "iso", label: "ISO 27001" }, { id: "soc2", label: "SOC 2" }];

const PLAIN = ["mine", "risks", "policies", "records", "soa", "evidence", "audits", ...SECURITY, SUMMARY, ...ACCESS] as const;
type Page = { page: "overview" | "controls" | (typeof PLAIN)[number]; id?: string } | { page: "control" | "scan"; id: string };
function pageOf(hash: string): Page {
  const m = /^#\/compliance\/([a-z]+)(?:\/([^/?]+))?/.exec(hash);
  if (!m) return { page: "overview" };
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

const title = <header className={s.top}><h1>Compliance</h1></header>;
// The company's records that have no page of their own.
const OWN_PAGE = new Set(["risk", "audit-period", "soa"]);

export default function ComplianceApp() {
  const me = useMe();
  const viewer = useCan("compliance", "viewer");
  // A Member has only their own tasks: no menu, and nothing else is asked for.
  if (!viewer) return <div className={s.app}>{title}<div className={s.main}>{me.data ? <Mine /> : <p className={s.hint} role="status">Loading…</p>}</div></div>;
  return <Full />;
}

function Full() {
  const [hash, setHash] = useState(() => location.hash);
  useEffect(() => {
    const on = () => setHash(location.hash);
    addEventListener("hashchange", on);
    return () => removeEventListener("hashchange", on);
  }, []);
  const library = useLibrary();
  const auditor = useCan("compliance", "auditor");
  const operator = useCan("compliance", "operator");
  const at = pageOf(hash);
  useAssistantContext({ app: "compliance", page: at.page });
  const { summary } = useSecops();
  const here = (...pages: Page["page"][]) => pages.includes(at.page) ? "page" as const : undefined;
  return (
    <div className={s.app}>
      {title}
      <div className={s.body}>
        <nav className={`${s.island} ${s.side} okx-menu`} aria-label="Compliance menu">
          <div className="okx-menu__group okx-menu__group--bare">
            <a className="okx-menu__item" href="#/compliance" aria-current={here("overview", "scan")}>Overview</a>
            <a className="okx-menu__item" href="#/compliance/mine" aria-current={here("mine")}>My tasks</a>
          </div>
          <div className="okx-menu__group" role="group" aria-labelledby="cm-ms">
            <p className="okx-menu__name" id="cm-ms">Management system</p>
            <a className="okx-menu__item" href="#/compliance/controls" aria-current={here("controls", "control")}>Controls{library.data && <b className="okx-menu__count">{library.data.controls.length}</b>}</a>
            <a className="okx-menu__item" href="#/compliance/risks" aria-current={here("risks")}>Risks</a>
            <a className="okx-menu__item" href="#/compliance/policies" aria-current={here("policies")}>Policies</a>
            <a className="okx-menu__item" href="#/compliance/records" aria-current={here("records")}>Records</a>
            <a className="okx-menu__item" href="#/compliance/soa" aria-current={here("soa")}>Applicability</a>
            <a className="okx-menu__item" href="#/compliance/evidence" aria-current={here("evidence")}>Evidence</a>
            <a className="okx-menu__item" href="#/compliance/audits" aria-current={here("audits")}>Audits</a>
          </div>
          <div className="okx-menu__group" role="group" aria-labelledby="cm-sf">
            <p className="okx-menu__name" id="cm-sf">Security findings</p>
            {summary && <a className="okx-menu__item" href={`#/compliance/${SUMMARY}`} aria-current={here(SUMMARY)}>Summary</a>}
            {SECURITY.map(p => <a className="okx-menu__item" key={p} href={`#/compliance/${p}`} aria-current={here(p)}>{SECURITY_TITLE[p]}</a>)}
          </div>
          {(auditor || operator) && <div className="okx-menu__group" role="group" aria-labelledby="cm-wa">
            <p className="okx-menu__name" id="cm-wa">Who has access</p>
            {ACCESS.filter(p => auditor || (operator && p === "reviews")).map(p => <a className="okx-menu__item" key={p} href={`#/compliance/${p}`} aria-current={here(p)}>{ACCESS_TITLE[p]}</a>)}
          </div>}
        </nav>
        <div className={s.main}>
          {at.page === "overview" ? <Overview /> : at.page === "risks" ? <><Records title="Risks" only={id => id === "risk"} /><Risks /></>
            : at.page === "records" ? <Records title="Records" only={id => !OWN_PAGE.has(id)} /> : at.page === "policies" ? <Policies key={at.id} open={at.id} /> : at.page === "mine" ? <Mine />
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
  const issues = (id: string) => process.data?.issues.filter(i => !i.risk && i.controls.includes(id)).length ?? 0;
  const { iso27001: iso, soc2 } = library.frameworks;
  // Which neutral controls cover each framework id.
  const covers = useMemo(() => {
    const by = new Map<string, Control[]>();
    for (const c of library.controls) for (const id of [...c.iso.map(i => `iso:${i}`), ...c.soc2.map(i => `soc2:${i}`)]) by.set(id, [...by.get(id) ?? [], c]);
    return by;
  }, [library]);
  const hit = (...words: string[]) => !q || words.some(w => w.toLowerCase().includes(q));

  const groups: { title: string; rows: ReactElement[] }[] = [];
  const add = (title: string, row: ReactElement) => { const g = groups.at(-1); if (g?.title === title) g.rows.push(row); else groups.push({ title, rows: [row] }); };
  if (fw === "all") {
    for (const c of library.controls) if (hit(c.id, c.title, c.guidance, ...c.iso, ...c.soc2) && (!open || issues(c.id) > 0)) add(library.areas[c.area] ?? c.area,
      <li key={c.id}><a className={s.row} href={controlHash(c.id)}><span className={s.id}>{c.id}</span><b>{c.title}</b><span className={s.maps}>{issues(c.id) > 0 && <span className={s.badge} data-g="warn">{issues(c.id)} open</span>}{c.iso.map(i => <Iso key={i} id={i} />)}{c.soc2.map(i => <Soc key={i} id={i} />)}</span></a></li>);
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
      <section className={`${s.island} ${s.card}`}><h3>Evidence</h3><ControlEvidence id={c.id} /></section>
      <ControlDocuments id={c.id} />
    </>
  );
}
