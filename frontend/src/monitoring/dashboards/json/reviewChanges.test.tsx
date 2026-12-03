import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { createRef } from "react";
import { spec } from "../../test/dashboardSeeds";
import { dashboardJson } from "../schema";
import { JSON_DIFF_FAILED } from "../JsonDiff";
import { ReviewChanges } from "./ReviewChanges";

const mergeView = vi.hoisted(() => vi.fn());
vi.mock("../../../features/actions/lazyCodeMirror", () => ({ loadCodeMirror: () => Promise.resolve({ mergeView }) }));
vi.mock("../schema", async (importOriginal) => {
  const real = await importOriginal<typeof import("../schema")>();
  return { ...real, dashboardJson: vi.fn(real.dashboardJson) };
});

afterEach(() => { cleanup(); mergeView.mockReset(); vi.mocked(dashboardJson).mockClear(); });

const props = { title: "T", version: 1, saving: false, restoreFocusTo: createRef<HTMLElement>(), onCancel: () => {}, onSave: () => {} };

describe("Review changes", () => {
  it("says the diff failed when building the view throws", async () => {
    mergeView.mockImplementation(() => { throw new Error("boom"); });
    render(<ReviewChanges {...props} saved={spec("T", [])} draft={spec("T", [])} />);
    expect(await screen.findByText(JSON_DIFF_FAILED)).toBeTruthy();
  });

  it("does not serialize the documents again when it re-renders with the same specs", async () => {
    mergeView.mockReturnValue({ destroy() {} });
    const saved = spec("T", []);
    const draft = spec("T", []);
    const view = render(<ReviewChanges {...props} saved={saved} draft={draft} />);
    await waitFor(() => expect(mergeView).toHaveBeenCalled());
    const calls = vi.mocked(dashboardJson).mock.calls.length;
    view.rerender(<ReviewChanges {...props} saving saved={saved} draft={draft} />);
    expect(vi.mocked(dashboardJson).mock.calls.length).toBe(calls);
  });
});
