import { describe, expect, it } from "vitest";
import { MAX_BYTES, nearestMinutes, readKuma } from "./kuma";
import type { Check } from "./api";

const file = (list: object[]) => JSON.stringify({ version: "1.23", monitorList: Object.fromEntries(list.map((m, i) => [String(i + 1), m])) });
const web = (over: object = {}) => ({ name: "Site", type: "http", url: "https://a.example.com", method: "GET", interval: 60, active: true, ...over });

describe("kuma file", () => {
  it("turns 20 s, 300 s and 2 h into 1, 5 and 60 minutes and says so", () => {
    expect(nearestMinutes(20)).toBe(1);
    expect(nearestMinutes(300)).toBe(5);
    expect(nearestMinutes(7200)).toBe(60);
    const rows = readKuma(file([web({ interval: 20 }), web({ name: "B", interval: 300 }), web({ name: "C", interval: 7200 })]), []);
    expect(rows.map((r) => r.input?.every_minutes)).toEqual([1, 5, 60]);
    expect(rows[0]?.note).toBe("Every 20 s becomes every 1 min");
    expect(rows[1]?.note).toBeNull();
    expect(rows[2]?.note).toBe("Every 2 h becomes every 60 min");
  });

  it("takes http, keyword and push, and lists the rest with the reason", () => {
    const rows = readKuma(file([
      web({ type: "keyword", keyword: "ok", name: "K" }),
      { name: "Job", type: "push", push_token: "secret", interval: 3600 },
      { name: "P", type: "ping" },
      web({ name: "Up", upside_down: true }),
      web({ name: "Post", method: "POST" }),
      web({ name: "Auth", basic_auth_user: "me" }),
      web({ name: "Hdr", headers: '{"x":"1"}' }),
    ]), []);
    expect(rows.map((r) => r.kind)).toEqual(["web", "job", null, null, null, null, null]);
    expect(rows[0]?.input?.expect_text).toBe("ok");
    expect(rows.slice(2).every((r) => r.reason)).toBe(true);
  });

  it("refuses upside down, inverted keyword and ignore TLS in both versions", () => {
    const rows = readKuma(file([
      web({ name: "A", upsideDown: true }), web({ name: "B", type: "keyword", keyword: "x", invertKeyword: true }), web({ name: "C", ignoreTls: true }),
      web({ name: "D", invert_keyword: 1 }), web({ name: "E", ignore_tls: 1 }), web({ name: "F", auth_method: "basic" }),
    ]), []);
    expect(rows.every((r) => r.kind === null && r.reason)).toBe(true);
  });

  it("refuses an address that is not valid or too long", () => {
    const rows = readKuma(file([web({ url: "http://" }), web({ url: `https://a.example.com/${"x".repeat(2000)}` })]), []);
    expect(rows.every((r) => r.kind === null && r.reason)).toBe(true);
  });

  it("reads a plain v2 list and keeps paused paused", () => {
    const rows = readKuma(JSON.stringify([{ name: "S", type: "http", url: "https://a.example.com", interval: 60, active: 0, accepted_statuscodes_json: '["204"]', upside_down: 0 }]), []);
    expect(rows[0]?.input).toMatchObject({ paused: true, expect_status: 204 });
  });

  it("turns off a row that is already there", () => {
    const have = { kind: "web", name: "Site", url: "https://a.example.com" } as Check;
    const [row] = readKuma(file([web()]), [have]);
    expect(row?.already).toBe(true);
    expect(row?.reason).toMatch(/Already there/);
  });

  it("never puts a secret into the check it makes", () => {
    const [row] = readKuma(file([{ ...web(), push_token: "TOKEN1", notificationIDList: { 1: true }, telegramBotToken: "BOT2", basic_auth_pass: "PW3" }]), []);
    const text = JSON.stringify(row?.input);
    for (const s of ["TOKEN1", "BOT2", "PW3"]) expect(text).not.toContain(s);
  });

  it("refuses a file that is not a list or is too big", () => {
    expect(() => readKuma("nope", [])).toThrow(/not a JSON/);
    expect(() => readKuma("{}", [])).toThrow(/No list/);
    expect(() => readKuma("x".repeat(MAX_BYTES + 1), [])).toThrow(/5 MB/);
  });
});
