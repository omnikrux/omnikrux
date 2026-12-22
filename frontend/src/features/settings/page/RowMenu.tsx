import { useState } from "react";
import { ContextMenu, menuAnchor, type MenuAnchor, type MenuItem } from "../../chrome/ContextMenu";
import s from "./page.module.css";

/** The "⋯" at the end of a list row: the less common actions, Remove last and always asking first. */
export function RowMenu({ name, items }: { name: string; items: MenuItem[] }) {
  const [anchor, setAnchor] = useState<MenuAnchor | null>(null);
  if (items.length === 0) return null;
  return <>
    <button type="button" className={s.more} aria-label={`More for ${name}`} aria-haspopup="menu" aria-expanded={anchor !== null}
      onClick={e => setAnchor(menuAnchor(e.currentTarget))}>…</button>
    {anchor && <ContextMenu anchor={anchor} label={`Actions for ${name}`} items={items} onClose={() => setAnchor(null)} />}
  </>;
}
