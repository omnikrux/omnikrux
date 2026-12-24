import { failure } from "../../../api/http";
import h from "../HubSettings.module.css";

/** Above content kept from an earlier read, when reading it again failed. */
export function Stale({ q }: { q: { isRefetchError: boolean; error: unknown } }) {
  return q.isRefetchError ? <p role="alert" className={h.err}>This could not be refreshed. {failure(q.error)}</p> : null;
}
