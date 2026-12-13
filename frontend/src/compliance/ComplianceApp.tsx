import { useEffect, useMemo, useState, type ReactElement } from "react";
import { failure } from "../api/http";
import { useLibrary, type Control, type Library } from "./api";
import s from "./Compliance.module.css";
import { ControlEvidence, controlHash, Overview, Risks, ScanPage } from "./Process";

type Framework = "all" | "iso" | "soc2";
const FRAMEWORKS: { id: Framework; label: string }[] = [{ id: "all", label: "All controls" }, { id: "iso", label: "ISO 27001" }, { id: "soc2", label: "SOC 2" }];
// Annex A's four themes, by the first digit of the id.
const ISO_THEMES: Record<string, string> = { "5": "Organisation", "6": "People", "7": "Physical", "8": "Technology" };

type Page = { page: "overview" | "controls" | "risks" } | { page: "control" | "scan"; id: string };
function pageOf(hash: string): Page {
  const m = /^#\/compliance\/(controls|scans|risks)(?:\/([^/?]+))?/.exec(hash);
  if (!m) return { page: "overview" };
  if (m[1] === "risks") return { page: "risks" };
  if (!m[2]) return { page: m[1] === "controls" ? "controls" : "overview" };
  return { page: m[1] === "controls" ? "control" : "scan", id: decodeURIComponent(m[2]) };
}

function Iso({ id }: { id: string }) { return <span className={s.fw} data-fw="iso">A.{id}</span>; }
function Soc({ id }: { id: string }) { return <span className={s.fw} data-fw="soc2">{id}</span>; }

export default function ComplianceApp() {
  const [hash, setHash] = useState(() => location.hash);
  useEffect(() => {
    const on = () => setHash(location.hash);
    addEventListener("hashchange", on);
    return () => removeEventListener("hashchange", on);
  }, []);
  const library = useLibrary();
  const at = pageOf(hash);
  const here = (...pages: Page["page"][]) => pages.includes(at.page) ? "page" as const : undefined;
  return (
    <div className={s.app}>
      <header className={s.top}><h1>Compliance</h1></header>
      <div className={s.body}>
        <nav className={`${s.island} ${s.side}`} aria-label="Compliance menu">
          <a href="#/compliance" aria-current={here("overview", "scan")}>Overview</a>
          <h3>Compliance</h3>
          <a href="#/compliance/controls" aria-current={here("controls", "control")}>Controls{library.data && <b>{library.data.controls.length}</b>}</a>
          <a href="#/compliance/risks" aria-current={here("risks")}>Risks</a>
        </nav>
        <div className={s.main}>
          {at.page === "overview" ? <Overview /> : at.page === "risks" ? <Risks /> : at.page === "scan" ? <ScanPage id={at.id} /> : library.isError ? (
            <div className={s.alert} role="alert"><div><b>The controls could not be loaded</b>{failure(library.error)}</div><button type="button" className={s.btn} onClick={() => void library.refetch()}>Try again</button></div>
          ) : !library.data ? (
            <p className={s.hint} role="status">Loading the controls…</p>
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
  const q = text.trim().toLowerCase();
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
    for (const c of library.controls) if (hit(c.id, c.title, c.guidance, ...c.iso, ...c.soc2)) add(library.areas[c.area] ?? c.area,
      <li key={c.id}><a className={s.row} href={controlHash(c.id)}><span className={s.id}>{c.id}</span><b>{c.title}</b><span className={s.maps}>{c.iso.map(i => <Iso key={i} id={i} />)}{c.soc2.map(i => <Soc key={i} id={i} />)}</span></a></li>);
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
        <label className={s.search}><span className={s.sr}>Find a control</span>
          <input type="search" value={text} onChange={e => setText(e.target.value)} placeholder="Find by id or words" /></label>
      </div>
      <p className={s.lede}>
        {fw === "all" ? "Each control is written once and counts for both frameworks: one piece of evidence covers every id it maps to."
          : fw === "iso" ? `${iso.title}: every control id, and the OmniKrux controls that cover it.`
          : `${soc2.title}, all five categories, and the OmniKrux controls that cover each criterion.`}
        <span className={s.count}>{shown === total ? `${total} ${noun}` : `${shown} of ${total} ${noun}`}</span>
      </p>
      {groups.length === 0 ? <p className={s.empty}>Nothing matches “{text.trim()}”. Try an id such as 8.13 or CC6.1.</p> : groups.map(g => (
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
    </>
  );
}
