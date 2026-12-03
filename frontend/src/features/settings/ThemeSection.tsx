import { useState } from "react";
import { HelpTip } from "../chrome/HelpTip";
import { savedTheme, setTheme, type ThemeChoice } from "../../design/theme";
import s from "./SettingsView.module.css";

const CHOICES: { id: ThemeChoice; label: string }[] = [{ id: "dark", label: "Dark" }, { id: "light", label: "Light" }, { id: "system", label: "System" }];

/** Settings > General > Look: the Theme, kept in this browser only. */
export function ThemeSection() {
  const [theme, setChoice] = useState(savedTheme);
  const choose = (id: ThemeChoice) => { setTheme(id); setChoice(id); };
  return <section id="look" aria-labelledby="look-heading" className={s.section}>
    <div className={s.sh}><h2 id="look-heading">Look</h2><HelpTip label="About the theme">System follows your device. The choice is kept in this browser only.</HelpTip></div>
    <div className={s.group}><div className={s.line}><span className={s.lab}>Theme</span>
    <div className="okx-seg" role="radiogroup" aria-label="Theme">
      {CHOICES.map((c, i) => <button key={c.id} type="button" role="radio" aria-checked={theme === c.id} tabIndex={theme === c.id ? 0 : -1} onClick={() => choose(c.id)}
        onKeyDown={e => {
          const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
          if (!step) return;
          e.preventDefault();
          const j = (i + step + CHOICES.length) % CHOICES.length;
          choose(CHOICES[j].id);
          (e.currentTarget.parentElement?.children[j] as HTMLElement | undefined)?.focus();
        }}>{c.label}</button>)}
    </div></div></div>
  </section>;
}
