/** After opening a page, scroll to the table row that names `name` and flash it, so the person you picked is easy to see.
 *  shortcut: matches the row by its bold name text, not an id, so it stays out of the People page; give rows a data-id when that page is next touched. */
export function markRow(name: string, tries = 30): void {
  const row = [...document.querySelectorAll("tbody tr")].find(r => r.querySelector("b")?.textContent === name);
  if (row) {
    row.scrollIntoView?.({ block: "center" });
    row.animate?.([{ background: "rgba(255, 200, 0, 0.35)" }, { background: "transparent" }], { duration: 1800 });
    return;
  }
  // Someone with no grant is not under "Everyone": ask for the People view once, then look again.
  if (tries === 25) [...document.querySelectorAll<HTMLButtonElement>('[aria-label="Show"] button')].find(b => b.textContent === "People")?.click();
  if (tries > 0) setTimeout(() => markRow(name, tries - 1), 100);
}
