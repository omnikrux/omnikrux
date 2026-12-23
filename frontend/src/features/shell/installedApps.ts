import { READERS, wantsPage } from "../settings/menu";
import { useHubApps } from "./hubApps";

export { READERS };

/** What is installed, from the hub's list. While it loads or fails nothing is claimed missing: `has` says yes. */
export function useInstalled() {
  const ids = useHubApps().data?.apps.map((a) => a.id);
  return {
    none: !!ids && ids.length === 0,
    has: (id: string) => !ids || ids.includes(id),
    anyOf: (list: readonly string[]) => !ids || list.some((id) => ids.includes(id)),
    wants: (page: string) => wantsPage(page, ids),
  };
}
