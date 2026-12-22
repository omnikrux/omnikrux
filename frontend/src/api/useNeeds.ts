import { useMe, type Role } from "./session";
import { useCan } from "./useCan";

const cap = (r: string) => r[0].toUpperCase() + r.slice(1);
const RANK: Role[] = ["admin", "operator", "auditor", "viewer", "member"];

/** Why the person cannot do what needs `role` on the app, or null when they can. The server still decides; this only explains. */
export function useNeeds(app: string, role: Role, label: string): string | null {
  const can = useCan(app, role);
  const grants = useMe().data?.grants;
  if (can || !grants) return null; // no session answer yet: say nothing rather than a wrong hint
  const have = RANK.find(r => (grants ?? []).some(g => g.app === app && g.role === r));
  return `${have ? `You have ${cap(have)} on ${label}. ` : ""}This needs ${cap(role)}.`;
}
