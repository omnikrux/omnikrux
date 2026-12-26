import { describe, expect, it } from "vitest";
import { fieldsOf, levelOf, messageOf, mostlyJson, parseLine, timeOf } from "./jsonLog";

const line = (text: string) => ({ pod: "p", container: "c", ts: "2026-12-26T10:00:00.5Z", text });

describe("timeOf offsets", () => {
  it("moves another offset to UTC", () => {
    expect(timeOf({ time: "2026-12-26T11:00:00+01:00" }, null)).toBe(timeOf({ time: "2026-12-26T10:00:00Z" }, null));
  });
});

describe("json log lines", () => {
  it("reads only JSON objects", () => {
    expect(parseLine(line('{"a":1}'))).toEqual({ a: 1 });
    for (const text of ["plain", "[1]", "{broken", "12", '"x"', ""]) expect(parseLine(line(text))).toBeNull();
    expect(mostlyJson([line("{}"), line("{}"), line("plain")])).toBe(true);
    expect(mostlyJson([line("{}"), line("plain")])).toBe(false);
    expect(mostlyJson([])).toBe(false);
  });

  it("finds time, level and message under their usual names", () => {
    const o = { "@timestamp": "2026-12-26T11:22:33.100Z", severity: "warn", message: "slow" };
    expect([timeOf(o, null), levelOf(o), messageOf(o, "raw")]).toEqual(["11:22:33.100", "warn", "slow"]);
    expect(timeOf({ ts: 1798279200.25 }, null)).toBe("10:00:00.250");
    expect(timeOf({}, "2026-12-26T10:00:00.5Z")).toBe("10:00:00.500");
    expect(levelOf({ level: 50 })).toBe("error");
    expect(messageOf({ a: 1 }, '{"a":1}')).toBe('{"a":1}');
  });

  it("offers the other fields", () => {
    expect(fieldsOf([line('{"msg":"x","user":"a","level":"info"}'), line('{"code":2}'), line("plain")])).toEqual(["code", "user"]);
  });
});
