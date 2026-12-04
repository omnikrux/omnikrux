import { useState } from "react";
import type { Template } from "./api";
import s from "./EmailApp.module.css";

export function TemplatePicker({ templates, onPick, onClose }: { templates: Template[]; onPick(t: Template): void; onClose(): void }) {
  const [find, setFind] = useState("");
  const shown = templates.filter((t) => `${t.name} ${t.shortcut}`.toLowerCase().includes(find.toLowerCase()));
  return (
    <div className={s.pop} role="dialog" aria-label="Templates" onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onClose(); } }}>
      <input type="search" aria-label="Find a template" placeholder="Find a template" value={find} onChange={(e) => setFind(e.target.value)} autoFocus />
      <ul className={s.plain_list}>
        {shown.map((t) => (
          <li key={t.id}><button type="button" className={s.templateRow} onClick={() => onPick(t)}><span>{t.name}</span><span className={s.dim}>{t.shortcut}</span></button></li>
        ))}
        {shown.length === 0 && <li className={s.dim}>{templates.length === 0 ? "No templates yet. Add one in Email settings." : "No template matches."}</li>}
      </ul>
      <p className={s.dim}>One click inserts the text at the cursor. Edit templates in Email settings.</p>
    </div>
  );
}
