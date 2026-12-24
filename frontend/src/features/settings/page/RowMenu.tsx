import { useState } from "react";
import { ContextMenu, menuAnchor, type MenuAnchor, type MenuItem } from "../../chrome/ContextMenu";
import s from "./page.module.css";

/** The "⋯" at the end of a list row: the less common actions, Remove last and always asking first. */
export function RowMenu({ name, items }: { name: string; items: MenuItem[] }) {
  const [anchor, setAnchor] = useState<MenuAnchor | null>(null);
  if (items.length === 0) return null;
  return <>
    <button type="button" className={s.more} aria-label={`More for ${name}`} aria-haspopup="menu" aria-expanded={anchor !== null}
      onClick={e => setAnchor(anchor ? null : menuAnchor(e.currentTarget))}>
      <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" fill="currentColor"><circle cx="3" cy="8" r="1.4" /><circle cx="8" cy="8" r="1.4" /><circle cx="13" cy="8" r="1.4" /></svg>
    </button>
    {anchor && <ContextMenu anchor={anchor} label={`Actions for ${name}`} items={items} onClose={() => setAnchor(null)} />}
  </>;
}
