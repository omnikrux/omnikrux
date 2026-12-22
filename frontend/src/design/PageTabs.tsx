import { useEffect, useRef, type MouseEvent, type ReactNode } from "react";

export type TabPage = { id: string; label: string; href: string; count?: ReactNode };
export type TabGroup = { name: string; pages: TabPage[] };

/**
 * Settings, Compliance and Security: row 1 the groups (each opens its first page), row 2 the pages of the current group.
 * Plain links in one nav, so every page keeps its address and Back works. A group with one page has no second row.
 */
export function PageTabs({ label, groups, current, tools, onGo }: {
  label: string; groups: TabGroup[]; current?: string; tools?: ReactNode;
  /** Called on a plain click; call preventDefault to take over the navigation. */
  onGo?(id: string, e: MouseEvent): void;
}) {
  const root = useRef<HTMLElement>(null);
  const open = groups.find(g => g.pages.some(p => p.id === current));
  // Too narrow: each row scrolls on its own, and the current link is brought into view inside its row only.
  useEffect(() => {
    root.current?.querySelectorAll<HTMLElement>('[aria-current="page"], [aria-current="true"]').forEach(item => {
      const row = item.parentElement;
      if (!row) return;
      const t = item.getBoundingClientRect(), r = row.getBoundingClientRect();
      row.scrollLeft += t.left - r.left - (r.width - t.width) / 2;
    });
  }, [current]);
  const click = (id: string) => (e: MouseEvent) => { if (!(e.ctrlKey || e.metaKey || e.shiftKey || e.button)) onGo?.(id, e); };
  return <nav className="okx-pages" aria-label={label} ref={root}>
    <div className="okx-pages__groups">
      <div className="okx-pages__row">
        {groups.map(g => <a key={g.name} className="okx-pages__group" href={g.pages[0].href} aria-current={g === open ? (g.pages.length === 1 ? "page" : "true") : undefined} onClick={click(g.pages[0].id)}>{g.name}</a>)}
      </div>
      {tools && <div className="okx-pages__tools">{tools}</div>}
    </div>
    {open && open.pages.length > 1 && <div className="okx-pages__pills">
      {open.pages.map(p => <a key={p.id} className="okx-pages__pill" href={p.href} aria-current={p.id === current ? "page" : undefined} onClick={click(p.id)}>{p.label}{p.count !== undefined && <b className="okx-pages__count">{p.count}</b>}</a>)}
    </div>}
  </nav>;
}
