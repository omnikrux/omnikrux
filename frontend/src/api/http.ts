/**
 * Plain words for a failed request: the server's own `detail` verbatim, or, when nothing answered
 * (fetch rejects with a TypeError), what to check. `tryAgain` names the way to try again.
 */
export function failure(err: unknown, tryAgain = "try again"): string {
  if (err instanceof TypeError) return `Can't reach the console's server. Check that it's running, then ${tryAgain}.`;
  return err instanceof Error ? err.message : String(err);
}

/** A request the server answered with an error: `status` tells a conflict (409) from an expired plan (404). */
export class HttpError extends Error {
  readonly status: number;

  /** The server's `detail.code`, when it sends one. */
  readonly code?: string;

  constructor(status: number, message: string, code?: string) {
    super(message);
    this.name = "HttpError";
    this.status = status;
    this.code = code;
  }
}

/** Compliance mode refused a privileged call for having no reason: ask for one and try again. */
export const needsReason = (err: unknown) => err instanceof HttpError && err.code === "reason_required";

/**
 * FastAPI's request-validation answer (a 422 whose `detail` is a list of `{loc, msg}`) in words:
 * "key: Field required; extra: Extra inputs are not permitted". Undefined when nothing is usable.
 */
export function validationWords(detail: unknown): string | undefined {
  if (!Array.isArray(detail)) return undefined;
  const parts = detail.flatMap((d: unknown) => {
    if (typeof d !== "object" || d === null || typeof (d as { msg?: unknown }).msg !== "string") return [];
    const { loc, msg } = d as { loc?: unknown; msg: string };
    // "body" and "query" say where the field was, which isn't the reader's concern.
    const field = Array.isArray(loc) ? loc.filter((p, i) => !(i === 0 && (p === "body" || p === "query" || p === "path"))).join(".") : "";
    return [field ? `${field}: ${msg}` : msg];
  });
  if (parts.length === 0) return undefined;
  // The console's own messages are sentences; pydantic's raw ones aren't.
  const sentence = (part: string) => /[.!?]$/.test(part);
  const text = parts.reduce((all, part, i) => (i === 0 ? part : `${all}${sentence(parts[i - 1]) ? " " : "; "}${part}`), "");
  return `The console's server refused the request: ${text}${sentence(text) ? "" : "."}`;
}

/** Fired when the hub says the app behind a call is not responding; the shell then shows that app's page. */
export const APP_UNRESPONSIVE = "omnikrux:app-unresponsive";

export async function fail(res: Response): Promise<never> {
  let detail: string | undefined;
  let code: string | undefined;
  try {
    const body = await res.json();
    if (typeof body?.detail?.code === "string") code = body.detail.code;
    if (res.status === 503 && body?.detail?.code === "app_not_responding" && typeof body.detail.message === "string") {
      detail = body.detail.message;
      // "Monitoring is not responding." names the app by its title.
      window.dispatchEvent(new CustomEvent(APP_UNRESPONSIVE, { detail: detail!.replace(/ is not responding\.?$/, "") }));
    } else if (body && typeof body.detail === "string") detail = body.detail;
    else if (body && typeof body.detail?.message === "string") detail = body.detail.message;
    else if (body) detail = validationWords(body.detail);
  } catch {
    // body was not JSON
  }
  throw new HttpError(res.status, detail ?? `${res.status} ${res.statusText}`.trim(), code);
}

export async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await (signal ? fetch(path, { signal }) : fetch(path));
  if (!res.ok) return fail(res);
  return (await res.json()) as T;
}

export async function postEmpty(path: string, body?: unknown): Promise<void> {
  const res = await fetch(path, jsonPost(body));
  if (!res.ok) return fail(res);
}

function jsonPost(body?: unknown, opts: Pick<RequestInit, "signal" | "cache"> = {}): RequestInit {
  const init: RequestInit = { method: "POST", ...opts };
  if (body !== undefined) {
    init.headers = { "content-type": "application/json" };
    init.body = JSON.stringify(body);
  }
  return init;
}

/** POSTs JSON (or nothing) and reads JSON back; the server's `detail` becomes the error's words. */
export async function postJson<T>(path: string, body?: unknown, opts: Pick<RequestInit, "signal" | "cache"> = {}): Promise<T> {
  const res = await fetch(path, jsonPost(body, opts));
  if (!res.ok) return fail(res);
  return (await res.json()) as T;
}

/** DELETEs and expects an empty answer (204). */
export async function deleteEmpty(path: string): Promise<void> {
  const res = await fetch(path, { method: "DELETE" });
  if (!res.ok) return fail(res);
}

/** PUTs JSON to a route that answers 204, so there is no body to parse. */
export async function putEmpty(path: string, body: unknown): Promise<void> {
  const res = await fetch(path, { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  if (!res.ok) return fail(res);
}

async function sendJson<T>(method: "PATCH" | "PUT", path: string, body: unknown): Promise<T> {
  const res = await fetch(path, { method, headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  if (!res.ok) return fail(res);
  return (await res.json()) as T;
}

/** A write with any method; reads JSON back when there is some, so a 204 or an empty answer gives null, never an error after the write is done. */
export async function writeJson<T>(method: "POST" | "PUT" | "PATCH" | "DELETE", path: string, body?: unknown): Promise<T | null> {
  const res = await fetch(path, method === "DELETE" ? { method } : { method, headers: { "content-type": "application/json" }, body: JSON.stringify(body ?? {}) });
  if (!res.ok) return fail(res);
  const text = await res.text();
  try { return text ? (JSON.parse(text) as T) : null; } catch { return null; }
}

/** PATCHes JSON and reads JSON back; the server's `detail` becomes the error's words. */
export function patchJson<T>(path: string, body: unknown): Promise<T> {
  return sendJson("PATCH", path, body);
}

/** PUTs JSON and reads JSON back; the server's `detail` becomes the error's words. */
export function putJson<T>(path: string, body: unknown): Promise<T> {
  return sendJson("PUT", path, body);
}
