import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import type { Notice } from "../settings/api/hubAccounts";

const api = vi.hoisted(() => ({ getNotices: vi.fn(), readNotice: vi.fn(), readAllNotices: vi.fn() }));
vi.mock("../settings/api/hubAccounts", () => api);
import { useNotices } from "./useNotices";

const notice = (id: number, read = false): Notice => ({ id, app: "Calendar", title: `Task ${id}`, when: null, link: "", level: "info", created_at: "2026-12-01T10:00:00Z", read });
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it("an older answer that lands after a mark as read does not undo it", async () => {
  let release!: (list: Notice[]) => void;
  api.getNotices.mockResolvedValueOnce([notice(1)]);
  api.readNotice.mockResolvedValue(undefined);
  const { result } = renderHook(() => useNotices());
  await act(async () => {});
  expect(result.current.unread).toBe(1);
  api.getNotices.mockReturnValueOnce(new Promise<Notice[]>(resolve => { release = resolve; }));
  act(() => { window.dispatchEvent(new Event("focus")); });
  await act(async () => { await result.current.markRead(1); });
  expect(result.current.unread).toBe(0);
  await act(async () => { release([notice(1)]); });
  expect(result.current.unread).toBe(0);
});

it("a hidden tab does not poll, and a tab that shows again reloads", async () => {
  vi.useFakeTimers();
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  try {
    api.getNotices.mockResolvedValue([notice(1)]);
    renderHook(() => useNotices());
    await act(async () => {});
    const first = api.getNotices.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(60000); });
    expect(api.getNotices.mock.calls.length).toBe(first);
    hidden.mockReturnValue(false);
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
    expect(api.getNotices.mock.calls.length).toBe(first + 1);
  } finally {
    hidden.mockRestore();
    vi.useRealTimers();
  }
});
