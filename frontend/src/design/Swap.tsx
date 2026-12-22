import type { ReactNode } from "react";

/** Two or more faces on one spot (Copy and Copied, an eye and an eye off): they fade over each other and the width is the widest, so nothing jumps. Only the shown face is read out. */
export function Swap({ face, faces }: { face: string; faces: Record<string, ReactNode> }) {
  return <span className="okx-swap">{Object.entries(faces).map(([k, v]) => <span key={k} aria-hidden={k !== face}>{v}</span>)}</span>;
}
