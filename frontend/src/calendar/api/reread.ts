import { useQueryClient } from "@tanstack/react-query";

/** Read the Calendar lists again and say if that failed (for the "changed by someone else" notice). */
export function useReread() {
  const qc = useQueryClient();
  return () => qc.refetchQueries({ queryKey: ["calendar"], predicate: q => q.queryKey[1] !== "events", type: "active" }, { throwOnError: true });
}
