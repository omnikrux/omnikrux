/** A bare letter key is the Email app's only while the person is not typing, no dialog is open and no modifier is held. */
export function plainKey(e: KeyboardEvent): boolean {
  const t = e.target as HTMLElement | null;
  if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return false;
  if (/^(INPUT|TEXTAREA|SELECT)$/.test(t?.tagName ?? "") || t?.isContentEditable) return false;
  return !document.querySelector('[aria-modal="true"]');
}
