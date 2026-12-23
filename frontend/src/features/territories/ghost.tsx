import { useProposals, type AssistantRef, type Proposal } from "../shell/assistant";
import s from "./ghost.module.css";

/** The assistant's prepared changes for one object, matched on its cluster, namespace, name and kind. */
export function ghostFor(proposals: readonly Proposal[], at: AssistantRef): Proposal[] {
  return proposals.filter(p => p.ref?.cluster === at.cluster && p.ref?.name === at.name
    && (p.ref?.namespace ?? "") === (at.namespace ?? "") && p.ref?.kind === at.kind);
}

export function GhostTag({ proposals }: { proposals: readonly Proposal[] }) {
  if (proposals.length === 0) return null;
  return (
    <span className={s.tag} role="note" title={`Proposed by the OmniKrux assistant: ${proposals.map(p => p.title).join(", ")}`}>
      <b>Proposed by the OmniKrux assistant</b>
      <span>{proposals.map(p => p.title).join(", ")}</span>
    </span>
  );
}

/** The note at the top of an object's details. */
export function GhostNote({ at }: { at: AssistantRef }) {
  const found = ghostFor(useProposals("kubernetes"), at);
  return found.length === 0 ? null : <div className={s.note}><GhostTag proposals={found} /></div>;
}
