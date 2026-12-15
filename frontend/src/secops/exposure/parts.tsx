import e from "./Exposure.module.css";

export type ChipKind = "inet" | "may" | "kev" | "epss" | "adm" | "idb" | "pop" | "live" | "repo" | "cloud";
export const Chip = ({ k, children }: { k: ChipKind; children: string }) => <span className={e.bd} data-k={k}>{children}</span>;
export const pct = (x: number) => `EPSS ${Math.round(x * 100)}%`;
