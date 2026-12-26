import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { Why } from "../../api/types";
import { FakeWebSocket } from "../logs/fakeWebSocket";
import { WhyBanner } from "./WhyBanner";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  FakeWebSocket.instances = [];
});

const crash: Why = { key: "crash", label: "keeps crashing", sentence: "Container api keeps crashing.", container: "api", log: "previous" };
const show = (why: Why, onLogs = vi.fn(), onEvents = vi.fn()) =>
  render(<WhyBanner why={why} clusterId="c1" namespace="shop" pod="api-1" onLogs={onLogs} onEvents={onEvents} />);

describe("why banner", () => {
  it("shows the last lines of the crashed run and opens that run's logs", () => {
    vi.stubGlobal("WebSocket", FakeWebSocket);
    const logs = vi.fn();
    const events = vi.fn();
    show(crash, logs, events);
    const ws = FakeWebSocket.last;
    expect([ws.params.get("previous"), ws.params.get("follow"), ws.params.get("tail_lines")]).toEqual(["true", "false", "5"]);
    act(() => ws.emit({ type: "lines", lines: ["1", "2", "3", "4", "5", "6"].map((n) => ({ pod: "api-1", container: "api", ts: null, text: `line ${n}` })) }));
    expect(screen.getByLabelText("Last lines of the crashed run").textContent).toBe("line 2\nline 3\nline 4\nline 5\nline 6");
    fireEvent.click(screen.getByRole("button", { name: "Logs of the last run" }));
    expect(logs).toHaveBeenCalledWith("api", true);
    fireEvent.click(screen.getByRole("button", { name: "Events" }));
    expect(events).toHaveBeenCalled();
  });

  it("says nothing about logs when they are refused", () => {
    vi.stubGlobal("WebSocket", FakeWebSocket);
    show(crash);
    act(() => FakeWebSocket.last.emit({ type: "status", state: "error", message: "not allowed" }));
    expect(screen.queryByLabelText("Last lines of the crashed run")).toBeNull();
    expect(screen.queryByText("not allowed")).toBeNull();
  });

  it("opens no socket and offers no logs for a pod that never ran", () => {
    vi.stubGlobal("WebSocket", FakeWebSocket);
    show({ ...crash, key: "image_not_found", log: null });
    expect(FakeWebSocket.instances).toHaveLength(0);
    expect(screen.queryByRole("button", { name: /Logs/ })).toBeNull();
  });
});
