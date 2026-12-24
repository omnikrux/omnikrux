import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { HttpError } from "../api/http";
import type { TurnEvent } from "./api";
import { attach, chat, KEY_CONV, newChat, openChat, queue, reset, send, set } from "./chat";

type Ev = TurnEvent | { event: "id"; data: string };
let bodies: Record<string, unknown>[] = [];
let signals: AbortSignal[] = [];
let play: (b: Record<string, unknown>, s: AbortSignal) => AsyncGenerator<Ev>;
let opened: (id: string) => Promise<unknown>;
vi.mock("../api/http", async (orig) => ({ ...(await orig<typeof import("../api/http")>()), getJson: vi.fn(async (url: string) => url.endsWith("/proposals") ? [] : opened(url)) }));
vi.mock("./api", async (orig) => ({ ...(await orig<typeof import("./api")>()), streamTurn: (b: Record<string, unknown>, s: AbortSignal) => { bodies.push(b); signals.push(s); return play(b, s); } }));

const ev = (event: string, data: unknown) => ({ event, data }) as unknown as Ev;
const done = (ids = { message_id: 2, user_message_id: 1 }) => ev("done", { conversation_id: null, tools: 0, ...ids });
const answer = async function* (): AsyncGenerator<Ev> { yield ev("text", { text: "ok" }); yield done(); };
/** Says one word, then waits until it is aborted. */
const hang = async function* (_b: unknown, s: AbortSignal): AsyncGenerator<Ev> { yield ev("text", { text: "partial" }); await new Promise<void>(r => s.addEventListener("abort", () => r())); throw new DOMException("aborted", "AbortError"); };
const file = { name: "a.txt", type: "text/plain", size: 3, data: "YWJj" };

beforeEach(() => { bodies = []; signals = []; play = answer; opened = async () => ({ messages: [], room: null, summary_upto: null }); localStorage.clear(); location.hash = "#/assistant"; });
afterEach(() => reset());

it("signing out empties the store, aborts the answer and lets nothing late land", async () => {
  newChat(true);
  set({ text: "typed", files: [file], queued: { text: "later", files: [], model: "m" } });
  let release!: () => void;
  const gate = new Promise<void>(r => { release = r; });
  play = async function* (_b, s) { yield ev("text", { text: "first" }); await gate; if (!s.aborted) yield ev("text", { text: "late" }); };
  const run = send("hello", { model: "m", files: [file] });
  await vi.waitFor(() => expect(chat().log.some(e => e.text === "first")).toBe(true));
  window.dispatchEvent(new Event("omnikrux:forget"));
  expect(signals[0].aborted).toBe(true);
  expect(chat()).toMatchObject({ log: [], priv: false, text: "", files: [], queued: null, busy: false, last: null, conv: null });
  release(); await run;
  expect(chat().log).toEqual([]);
});

it("a reset lets a chat that is still opening go", async () => {
  let land!: (v: unknown) => void;
  opened = () => new Promise(r => { land = r; });
  openChat("c1");
  expect(chat().loading).toBe(true);
  reset();
  land({ messages: [{ id: 1, role: "user", text: "old" }], room: null, summary_upto: null });
  await new Promise(r => setTimeout(r, 0));
  expect(chat()).toMatchObject({ log: [], conv: null, loading: false });
});

it("a refused edit keeps the log whole and the next send replaces the same message again", async () => {
  opened = async () => ({ messages: [{ id: 1, role: "user", text: "q1", files: [{ id: "f1", name: "a.txt", type: "text/plain", size: 3 }] }, { id: 2, role: "assistant", text: "a1" }, { id: 3, role: "user", text: "q2" }, { id: 4, role: "assistant", text: "a2" }], room: null, summary_upto: null });
  openChat("c1");
  await vi.waitFor(() => expect(chat().log.length).toBe(4));
  set({ text: "q1 changed" });
  play = async function* () { throw new HttpError(413, "too long", "too_large"); };
  const refused = await send("q1 changed", { model: "m", files: [], replaceFrom: 1, keepFiles: ["f1"] });
  expect(refused).toBe(true);
  expect(chat().log.map(e => e.text).slice(0, 4)).toEqual(["q1", "a1", "q2", "a2"]);
  expect(chat().log[4].k).toBe("error");
  expect(chat().text).toBe("q1 changed");
  play = answer;
  expect(await send("q1 changed", { model: "m", files: [], replaceFrom: 1, keepFiles: ["f1"] })).toBe(false);
  expect(bodies[1]).toMatchObject({ replace_from: 1, keep_files: ["f1"], conversation_id: "c1" });
  expect(chat().log.map(e => e.text)).toEqual(["q1 changed", "ok"]);
});

it("Try again refused shows only the error line", async () => {
  opened = async () => ({ messages: [{ id: 1, role: "user", text: "q1" }, { id: 2, role: "assistant", text: "a1" }], room: null, summary_upto: null });
  openChat("c1");
  await vi.waitFor(() => expect(chat().log.length).toBe(2));
  play = async function* () { throw new HttpError(409, "busy", "chat_busy"); };
  await send("q1", { model: "m", replaceFrom: 1, retry: true });
  expect(chat().log.map(e => e.k)).toEqual(["user", "assistant", "error"]);
  expect(chat().text).toBe("");
});

it("after Stop the chat is read again so the last question has its id", async () => {
  set({ conv: "c1" });
  play = hang;
  opened = async () => ({ messages: [{ id: 7, role: "user", text: "q" }, { id: 8, role: "assistant", text: "partial", meta: { stopped: true } }], room: null, summary_upto: null });
  const run = send("q", { model: "m" });
  await vi.waitFor(() => expect(chat().log.some(e => e.text === "partial")).toBe(true));
  expect(chat().log.find(e => e.k === "user")?.mid).toBeUndefined();
  signals[0] ? undefined : null;
  (await import("./chat")).stopAnswer();
  await run;
  await vi.waitFor(() => expect(chat().log.find(e => e.k === "user")?.mid).toBe(7));
});

it("sending clears the line that the chat no longer exists", async () => {
  set({ gone: true });
  await send("hi", { model: "m" });
  expect(chat().gone).toBe(false);
});

it("a queued message goes after a good answer, and back to the box after Stop or an error", async () => {
  const run1 = send("one", { model: "m" });
  queue({ text: "two", files: [], model: "m" });
  await run1;
  await vi.waitFor(() => expect(bodies.map(b => b.text)).toEqual(["one", "two"]));
  await vi.waitFor(() => expect(chat().busy).toBe(false));

  reset(); bodies = []; play = hang;
  const run2 = send("one", { model: "m" });
  await vi.waitFor(() => expect(chat().busy).toBe(true));
  queue({ text: "two", files: [file], model: "m" });
  (await import("./chat")).stopAnswer();
  await run2;
  expect(bodies.length).toBe(1);
  expect(chat()).toMatchObject({ text: "two", queued: null }); expect(chat().files).toEqual([file]);

  reset(); play = async function* () { throw new HttpError(502, "down"); };
  const run3 = send("one", { model: "m" });
  queue({ text: "three", files: [], model: "m" });
  await run3;
  expect(chat().text).toBe("one\n\nthree"); // the failed words and the waiting one both come back
});

it("a private chat sends private and earlier, no conversation id, and keeps nothing in storage or the address", async () => {
  newChat(true);
  await send("first", { model: "m", files: [file] });
  await send("second", { model: "m" });
  expect(bodies[0]).toMatchObject({ private: true, earlier: [] });
  expect(bodies[0].conversation_id).toBeUndefined();
  expect(bodies[1]).toMatchObject({ private: true });
  expect((bodies[1].earlier as { role: string; text: string }[]).map(e => `${e.role}:${e.text}`)).toEqual(["user:first", "assistant:ok"]);
  expect((bodies[1].earlier as { files: unknown[] }[])[0].files.length).toBe(1);
  expect(bodies[1].conversation_id).toBeUndefined();
  expect(localStorage.getItem(KEY_CONV)).toBeNull();
  expect(location.hash).toBe("#/assistant");
});

it("a file the browser cannot read is named and the others stay", async () => {
  const bad = new File(["x"], "folder", { type: "" });
  const good = new File(["abc"], "ok.txt", { type: "text/plain" });
  const real = FileReader.prototype.readAsDataURL;
  FileReader.prototype.readAsDataURL = function (this: FileReader, f: Blob) { if ((f as File).name === "folder") { queueMicrotask(() => this.onerror?.(new ProgressEvent("error") as never)); return; } real.call(this, f); };
  try {
    const r = await attach([bad, good], []);
    expect(r.files.map(f => f.name)).toEqual(["ok.txt"]);
    expect(r.problem).toBe("folder could not be read.");
  } finally { FileReader.prototype.readAsDataURL = real; }
});
