import type { FreezeOut, WindowKind, WindowOut } from "./types";

export const KIND_NAMES: Record<WindowKind, string> = { maintenance: "Maintenance window", code_freeze: "Code freeze", maintenance_freeze: "Maintenance freeze" };
export const KIND_HINTS: Record<Exclude<WindowKind, "maintenance">, string> = {
  code_freeze: "No deploys while this is on.",
  maintenance_freeze: "No planned maintenance while this is on.",
};
/** Both freezes are whole days; a maintenance window has a start and an end time. */
export const isFreeze = (k: WindowKind): k is Exclude<WindowKind, "maintenance"> => k !== "maintenance";
export const isFreezeWin = (w: WindowOut): w is FreezeOut => w.kind !== "maintenance";
