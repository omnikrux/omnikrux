import { useMe, type Grant, type Role, type Scope } from "./session";

/** Does a grant role cover the asked one? Admin all; operator and auditor also viewer; every role also member (it covers only itself). */
const covers = (have: Role, asked: Role) => have === asked || have === "admin" || asked === "member" || (asked === "viewer" && have !== "member");

/** Mirrors the backend: a grant covers a question when each scope field it sets equals the asked one. */
export function canDo(grants: Grant[], app: string, role: Role, scope: Scope = {}): boolean {
  return grants.some((g) => g.app === app && covers(g.role, role) &&
    (["cluster", "namespace", "environment"] as const).every((k) => g.scope?.[k] == null || g.scope[k] === scope[k]));
}

/**
 * Does any grant give the role in some namespace of this cluster (and environment)? A grant that names another
 * cluster or environment does not reach it; one limited to a namespace still counts. No cluster asked: any grant.
 */
export function canDoSomewhere(grants: Grant[], app: string, role: Role, cluster?: string, environment?: string): boolean {
  return grants.some((g) => g.app === app && covers(g.role, role) &&
    (cluster === undefined || g.scope?.cluster == null || g.scope.cluster === cluster) &&
    (environment === undefined || g.scope?.environment == null || g.scope.environment === environment));
}

/** Any grant on the app, whatever its scope: what the hub asks before serving the app's files. */
export function anyGrant(grants: Grant[], app: string): boolean {
  // The agent terminal has no grants of its own: the hub lets in the administrators of OmniKrux itself.
  if (app === "agents") return grants.some((g) => g.app === "omnikrux" && g.role === "admin");
  return grants.some((g) => g.app === app);
}

export function useAnyGrant(app: string): boolean {
  const me = useMe().data;
  // Without an answer about the person, do not claim "no access": the app's own load speaks.
  return !me || anyGrant(me.grants, app);
}

export function useCan(app: string, role: Role, scope?: Scope): boolean {
  return canDo(useMe().data?.grants ?? [], app, role, scope);
}
