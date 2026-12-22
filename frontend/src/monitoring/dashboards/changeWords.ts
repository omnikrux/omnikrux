// Two dashboards compared in sentences ("Panel Nodes: alert added"), for the conflict dialog, Compare and
// the draft bar. Pure; the JSON diff stays behind "Show as JSON" for what the sentences don't name.
import { sameJson } from "./sameJson";
import type { DashboardSpec, PanelSpec, VariableSpec } from "./schema";

export const OTHER_CHANGED = "Other settings changed";

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

function panelChanges(a: PanelSpec, b: PanelSpec): { said: string[]; moved: boolean } {
  const said: string[] = [];
  if (a.title !== b.title) said.push(`renamed to ${b.title}`);
  if (a.type !== b.type) said.push(`now a ${b.type}`);
  if (a.description !== b.description) said.push("description changed");
  if (!sameJson(a.queries, b.queries)) said.push("queries changed");
  if (!sameJson(a.options, b.options) && a.type === b.type) said.push("options changed");
  if (a.alert === null && b.alert !== null) said.push("alert added");
  else if (a.alert !== null && b.alert === null) said.push("alert removed");
  else if (!sameJson(a.alert, b.alert)) said.push("alert changed");
  return { said, moved: !sameJson(a.layout, b.layout) };
}

function variableChange(a: VariableSpec, b: VariableSpec): string | null {
  if (sameJson(a, b)) return null;
  const rest = (v: VariableSpec) => ({ ...v, default: null });
  return sameJson(rest(a), rest(b)) ? `Variable ${b.name}: default changed` : `Variable ${b.name} changed`;
}

/** What `after` changes in `before`, one sentence each; empty when the two are the same. */
export function changeWords(before: DashboardSpec, after: DashboardSpec): string[] {
  const out: string[] = [];
  if (before.title !== after.title) out.push("Title changed");
  if (before.description !== after.description) out.push("Description changed");
  if (!sameJson(before.time, after.time)) out.push("Time range changed");
  if (before.refresh !== after.refresh) out.push("Refresh changed");

  const oldVars = new Map(before.variables.map((v) => [v.name, v]));
  const newNames = new Set(after.variables.map((v) => v.name));
  for (const v of after.variables) {
    const old = oldVars.get(v.name);
    const said = old ? variableChange(old, v) : `Variable ${v.name} added`;
    if (said) out.push(said);
  }
  for (const v of before.variables) if (!newNames.has(v.name)) out.push(`Variable ${v.name} removed`);

  const oldPanels = new Map(before.panels.map((p) => [p.id, p]));
  const newIds = new Set(after.panels.map((p) => p.id));
  let moved = 0;
  for (const p of after.panels) {
    const old = oldPanels.get(p.id);
    if (!old) { out.push(`Panel ${p.title} added`); continue; }
    const c = panelChanges(old, p);
    if (c.said.length) out.push(`Panel ${old.title}: ${c.said.join(", ")}`);
    if (c.moved) moved += 1;
  }
  for (const p of before.panels) if (!newIds.has(p.id)) out.push(`Panel ${p.title} removed`);
  if (moved) out.push(`${plural(moved, "panel", "panels")} moved`);

  if (out.length === 0 && !sameJson(before, after)) out.push(OTHER_CHANGED);
  return out;
}
