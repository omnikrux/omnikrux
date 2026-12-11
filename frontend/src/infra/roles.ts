import { useCan } from "../api/useCan";

/** The environment that holds the state bucket: only an admin may change it. */
export const STATE_SERVICE = "omnikrux-state";

/** May this person change this environment? Without one, may they change things in Cloud at all? */
export const useCanChange = (env?: { id: string; service: string }) =>
  useCan("infra", env?.service === STATE_SERVICE ? "admin" : "operator", env && { environment: env.id });
