import { vi } from "vitest";

type Reply = unknown | { status: number; body?: unknown };
export type Routes = Record<string, Reply | ((body: any, url: string) => Reply)>;

/** Answers `METHOD /api/hub/...` from a table; an unlisted route is a test bug and answers 500. Returns the fetch spy. */
export function fakeHub(routes: Routes) {
  const fetch = vi.fn(async (url: string, init: RequestInit = {}) => {
    const key = `${init.method ?? "GET"} ${url.replace(/^\/api\/hub/, "")}`;
    const hit = routes[key];
    if (hit === undefined) return new Response(JSON.stringify({ detail: `no route ${key}` }), { status: 500, headers: { "content-type": "application/json" } });
    const r = typeof hit === "function" ? hit(init.body ? JSON.parse(String(init.body)) : undefined, key) : hit;
    const status = (r as { status?: number } | null)?.status;
    if (typeof status === "number" && Object.keys(r as object).every(k => k === "status" || k === "body")) {
      const body = (r as { body?: unknown }).body;
      return new Response(status === 204 || body === undefined ? null : JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
    }
    return new Response(JSON.stringify(r), { status: 200, headers: { "content-type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}
export const refusal = (status: number, code: string, message: string) => ({ status, body: { detail: { code, message } } });
export const calls = (fetch: ReturnType<typeof fakeHub>, key: string) => fetch.mock.calls.filter(([u, i]) => `${(i as RequestInit | undefined)?.method ?? "GET"} ${String(u).replace(/^\/api\/hub/, "")}` === key);
