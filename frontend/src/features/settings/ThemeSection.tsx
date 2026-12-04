import { useState, type KeyboardEvent } from "react";
import { HelpTip } from "../chrome/HelpTip";
import { ACCENTS, THEMES, savedAccent, savedTheme, setAccent, setTheme, type AccentId, type ThemeChoice, type ThemeId } from "../../design/theme";
import s from "./ThemeSection.module.css";
import st from "./SettingsView.module.css";

const THEME_NAMES: Record<ThemeChoice, string> = { dark: "Dark", light: "Light", dim: "Dim", hc: "High contrast", system: "System" };
const ACCENT_NAMES: Record<AccentId, string> = { green: "Green", blue: "Blue", violet: "Violet", amber: "Amber" };
/** The swatch colour of each accent as the Dark theme paints it, so the swatches look the same under every theme. */
const SWATCH: Record<AccentId, string> = { green: "#3ddc97", blue: "#6c9bff", violet: "#a78bfa", amber: "#f2b14a" };
const TILES: ThemeChoice[] = [...THEMES, "system"];

/** A tiny app screen. data-theme on it makes it paint with that theme's own tokens, whatever the page uses. */
function Mini({ theme, accent, half }: { theme: ThemeId; accent: AccentId; half?: boolean }) {
  return <div className={`${s.mini} ${half ? s.half : ""}`} data-theme={theme} data-accent={accent} aria-hidden="true">
    <div className={s.side}><b className={s.logo} /><i className={`${s.nav} ${s.on}`} /><i className={s.nav} /><i className={s.nav} /></div>
    <div className={s.main}><div className={s.top}><i className={`${s.line} ${s.w40}`} /><i className={s.pill} /></div>
      <div className={s.body}>
        <div className={s.card}><i className={`${s.line} ${s.w70}`} /><i className={`${s.line} ${s.f} ${s.w50}`} /><span className={s.btn} /></div>
        <div className={s.card}><i className={`${s.line} ${s.w60}`} /><i className={`${s.line} ${s.f} ${s.w40}`} /><span className={s.dots}><u className={s.s} /><u className={s.w} /><u className={s.d} /></span></div>
      </div></div>
  </div>;
}

/** Arrow keys move a radio group's choice and focus, as the other radio groups do. */
function arrows<T>(items: readonly T[], i: number, pick: (v: T) => void) {
  return (e: KeyboardEvent<HTMLButtonElement>) => {
    const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const j = (i + step + items.length) % items.length;
    pick(items[j]);
    (e.currentTarget.parentElement?.children[j] as HTMLElement | undefined)?.focus();
  };
}

/** Settings > General > Look: the Theme and the Accent, kept in this browser only. */
export function ThemeSection() {
  const [theme, setChoice] = useState(savedTheme);
  const [accent, setAccentChoice] = useState(savedAccent);
  const chooseTheme = (id: ThemeChoice) => { setTheme(id); setChoice(id); };
  const chooseAccent = (id: AccentId) => { setAccent(id); setAccentChoice(id); };
  return <section id="look" aria-labelledby="look-heading" className={`${st.section} okx-card`} style={{ padding: 24 }}>
    <div className={s.lab} style={{ display: "flex", alignItems: "center", gap: 8 }}><h2 id="look-heading" style={{ margin: 0, fontSize: 18 }}>Look</h2><HelpTip label="About the look">System follows your device between Dark and Light. The choice is kept in this browser only.</HelpTip></div>
    <p className={s.lab} id="theme-label" style={{ marginTop: 14 }}>Theme</p>
    <p className={s.sub}>Each tile is a small picture of the app in that theme.</p>
    <div className={s.tiles} role="radiogroup" aria-labelledby="theme-label">
      {TILES.map((id, i) => <button key={id} type="button" role="radio" aria-checked={theme === id} tabIndex={theme === id ? 0 : -1} className={s.tile}
        onClick={() => chooseTheme(id)} onKeyDown={arrows(TILES, i, chooseTheme)}>
        <span className={s.shot}>
          {id === "system" ? <><Mini theme="dark" accent={accent} /><Mini theme="light" accent={accent} half /></> : <Mini theme={id} accent={accent} />}
        </span>
        <span className={s.cap}>{THEME_NAMES[id]}<span className={s.tick} /></span>
      </button>)}
    </div>
    <hr className={s.rule} />
    <p className={s.lab} id="accent-label">Accent color</p>
    <p className={s.sub}>Used for buttons, the current item and selected rows.</p>
    <div className={s.swatches} role="radiogroup" aria-labelledby="accent-label">
      {ACCENTS.map((id, i) => <button key={id} type="button" role="radio" aria-checked={accent === id} tabIndex={accent === id ? 0 : -1} className={s.sw}
        style={{ ["--sw" as string]: SWATCH[id] }} onClick={() => chooseAccent(id)} onKeyDown={arrows(ACCENTS, i, chooseAccent)}><i />{ACCENT_NAMES[id]}</button>)}
    </div>
  </section>;
}
