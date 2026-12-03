import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ColumnSpec } from "../../api/types";
import { ColumnHeader } from "./ColumnHeader";

afterEach(cleanup);

const col = (key: string, label: string): ColumnSpec => ({ key, label, type: "text", width: "m" });
const header = (c: ColumnSpec) => (
  <ColumnHeader col={c} sort={null} source={[]} onFilter={() => {}} onSort={() => {}} onPreviewWidth={() => {}} onCommitWidth={() => {}} />
);

it("keeps one filter menu open: a press elsewhere, even on another header, closes it", () => {
  render(<><div>{header(col("a", "Alpha"))}</div><div>{header(col("b", "Beta"))}</div><p>Outside</p></>);
  fireEvent.click(screen.getByRole("button", { name: "Filter by Alpha" }));
  expect(screen.getByRole("dialog", { name: "Filter by Alpha" })).toBeTruthy();
  fireEvent.mouseDown(screen.getByRole("button", { name: "Filter by Beta" }));
  fireEvent.click(screen.getByRole("button", { name: "Filter by Beta" }));
  expect(screen.queryByRole("dialog", { name: "Filter by Alpha" })).toBeNull();
  expect(screen.getByRole("dialog", { name: "Filter by Beta" })).toBeTruthy();
  fireEvent.mouseDown(screen.getByText("Outside"));
  expect(screen.queryByRole("dialog")).toBeNull();
});
