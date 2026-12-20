import { afterEach, expect, it, vi } from "vitest";
import { streamTurn, type TurnEvent } from "./api";

const enc = new TextEncoder();
function serve(chunks: Uint8Array[], init: ResponseInit = {}) {
  const body = new ReadableStream<Uint8Array>({ start(c) { chunks.forEach(x => c.enqueue(x)); c.close(); } });
  vi.stubGlobal("fetch", vi.fn(async () => new Response(body, { status: 200, ...init })));
}
async function all(signal = new AbortController().signal) {
  const out: unknown[] = [];
  for await (const ev of streamTurn({}, signal)) out.push(ev);
  return out as (TurnEvent | { event: "id"; data: string })[];
}
afterEach(() => vi.unstubAllGlobals());

it("reads events split across reads and keeps U+2028 inside the text", async () => {
  const raw = enc.encode(`: keep\n\nevent: text\ndata: ${JSON.stringify({ text: "a\u2028b" })}\n\nevent: done\ndata: {"conversation_id":null,"tools":0}\n\n`);
  serve([raw.slice(0, 20), raw.slice(20, 41), raw.slice(41)]);
  const got = await all();
  expect(got.map(e => e.event)).toEqual(["text", "done"]);
  expect((got[0] as { data: { text: string } }).data.text).toBe("a\u2028b");
});

it("does not break a multi-byte character cut between two reads", async () => {
  const raw = enc.encode(`event: text\ndata: ${JSON.stringify({ text: "é€" })}\n\n`);
  const cut = raw.indexOf(0xc3) + 1;
  serve([raw.slice(0, cut), raw.slice(cut)]);
  expect(((await all())[0] as { data: { text: string } }).data.text).toBe("é€");
});

it("reports a block that does not parse instead of dropping it", async () => {
  serve([enc.encode("event: text\ndata: {oops\n\n")]);
  expect((await all())[0].event).toBe("error");
});

it("throws the server's message for an HTTP error", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: { message: "No model" } }), { status: 409 })));
  await expect(all()).rejects.toThrow("No model");
});

it("stops when aborted", async () => {
  const ctl = new AbortController();
  vi.stubGlobal("fetch", vi.fn(async () => { ctl.abort(); throw new DOMException("aborted", "AbortError"); }));
  await expect(all(ctl.signal)).rejects.toThrow();
});
