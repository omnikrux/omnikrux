import { shortDay } from "../api";
import type { Cost, CostLine } from "./api";
import shared from "../Infra.module.css";

const money = (n: number) => `$${Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
/** "+$41.61", "-$12.00", "$0": a change needs its sign. */
export const signed = (n: number) => (Math.abs(n) < 0.005 ? "$0" : `${n > 0 ? "+" : "-"}${money(n)}`);
/** Nothing priced and something left out: a total of zero would be made up. */
const unknown = (c: Cost) => !!c.of && c.unpriced > 0 && c.monthly_usd !== null && Math.abs(c.monthly_usd) < 0.005;
const noted = (c: Cost, text: string) => (c.note ? `${text}, ${c.note}` : text);
/** One environment's month, short enough for a card. Nothing to say gives null. */
export const about = (c: Cost) => unknown(c) ? `Price not known for ${c.unpriced} of ${c.of} resources`
  : c.monthly_usd !== null ? noted(c, `About ${money(c.monthly_usd)}/mo${c.usage_based ? " plus usage" : ""}`)
  : c.reason ? `No price: ${c.reason}` : c.usage_based ? "Billed by use" : null;

const Enable = ({ link }: { link: string | null }) => link ? <> <a href={link} target="_blank" rel="noreferrer">Turn the API on</a></> : null;

/** The short line that goes next to every total: which prices, and what they leave out. */
export function CostNote({ listedAt, unpriced = 0 }: { listedAt: string | null; unpriced?: number }) {
  return <>{unpriced > 0 && `Leaves out ${unpriced} ${unpriced === 1 ? "resource" : "resources"} with no price. `}On demand list prices in USD{listedAt && ` from ${shortDay(listedAt)}`}, before discounts.</>;
}

export function CostHead({ cost, change }: { cost: Cost; change?: boolean }) {
  const priced = cost.monthly_usd !== null && !unknown(cost);
  const text = change && priced ? noted(cost, `Monthly change: ${signed(cost.monthly_usd!)}${cost.usage_based ? " plus usage" : ""} (estimate)`) : about(cost);
  if (!text) return null;
  const left = priced && cost.unpriced > 0 ? `, ${cost.unpriced} ${cost.unpriced === 1 ? "resource" : "resources"} not priced` : "";
  return <><b>{text}{left}</b><Enable link={cost.link} />{priced && <small className={shared.hint}><CostNote listedAt={cost.listed_at} /></small>}</>;
}

export function lineText(l: CostLine) {
  if (l.reason) return `No price: ${l.reason}`;
  const usage = `plus usage${l.unit ? ` at ${l.unit}` : ""}`;
  const text = l.monthly_usd === null ? (l.usage_based ? usage : "") : `${signed(l.monthly_usd)}/mo${l.usage_based ? ` ${usage}` : ""}`;
  return text && `${text}${l.note ? `, ${l.note}` : ""}`;
}

export const LineCost = ({ line }: { line: CostLine }) => <small>{lineText(line)}<Enable link={line.link} /></small>;
