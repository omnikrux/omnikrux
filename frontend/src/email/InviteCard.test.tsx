import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { InviteCard } from "./InviteCard";
import type { Invite } from "./api";

afterEach(cleanup);
const invite = (over: Partial<Invite>): Invite => ({
  uid: "u", title: "Sync", start: "2026-12-10T09:00:00+00:00", end: "2026-12-10T10:00:00+00:00", tz: "", location: "", organizer_name: "O", organizer_addr: "o@x.test",
  guests: 0, answer: null, cancelled: false, ...over,
});
const when = (i: Invite) => { render(<InviteCard invite={i} onAnswer={async () => {}} onRemove={async () => {}} />); return screen.getByText("When").nextElementSibling!.textContent; };

describe("InviteCard time", () => {
  it("a time with an offset is shown in this browser's zone", () => {
    expect(when(invite({}))).toMatch(/Thu 10 Dec.*\(.+\)$/);
  });
  it("a time with no offset is shown as written, in the invite's zone", () => {
    expect(when(invite({ start: "2026-12-10T09:00:00", end: "2026-12-10T10:00:00", tz: "Europe/Berlin" }))).toBe("Thu 10 Dec, 09:00 to 10:00 (Europe/Berlin)");
  });
  it("a bare date is all day, and a long one names its last day", () => {
    expect(when(invite({ start: "2026-12-10", end: "2026-12-11" }))).toBe("Thu 10 Dec, all day");
    cleanup();
    expect(when(invite({ start: "2026-12-10", end: "2026-12-13" }))).toBe("Thu 10 Dec to Sat 12 Dec, all day");
  });
});
