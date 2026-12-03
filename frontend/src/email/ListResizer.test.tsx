import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { ListResizer, useListWidth } from "./ListResizer";

afterEach(() => { cleanup(); localStorage.clear(); });
const box = (left: number, right: number) => () => ({ left, right, top: 0, bottom: 0, width: right - left, height: 0, x: left, y: 0, toJSON: () => ({}) }) as DOMRect;

function Host() {
  const list = useRef<HTMLElement>(null);
  const [width, setWidth] = useListWidth();
  return <div ref={(el) => { if (el) el.getBoundingClientRect = box(0, 1200); }}>
    <section ref={(el) => { list.current = el; if (el) el.getBoundingClientRect = box(232, 232 + width); }} />
    <ListResizer list={list} width={width} onWidth={setWidth} />
  </div>;
}

it("the list width follows the arrow keys and a drag, stays between its limits, and is remembered", () => {
  const { unmount } = render(<Host />);
  const line = screen.getByRole("separator", { name: "Mail list width" });
  expect(line.getAttribute("aria-valuenow")).toBe("404");
  fireEvent.keyDown(line, { key: "ArrowRight" });
  expect(line.getAttribute("aria-valuenow")).toBe("420");
  fireEvent.keyDown(line, { key: "Home" });
  expect(line.getAttribute("aria-valuenow")).toBe("260");
  fireEvent.keyDown(line, { key: "ArrowLeft" });
  expect(line.getAttribute("aria-valuenow")).toBe("260");
  fireEvent.keyDown(line, { key: "End" });
  expect(line.getAttribute("aria-valuenow")).toBe(String(1200 - 232 - 320));
  fireEvent.pointerDown(line, { button: 0, pointerId: 1 });
  fireEvent.pointerMove(line, { clientX: 232 + 500, pointerId: 1 });
  fireEvent.pointerUp(line, { pointerId: 1 });
  expect(line.getAttribute("aria-valuenow")).toBe("500");
  fireEvent.pointerMove(line, { clientX: 232 + 300, pointerId: 1 }); // released: no change
  expect(line.getAttribute("aria-valuenow")).toBe("500");
  unmount();
  render(<Host />);
  expect(screen.getByRole("separator").getAttribute("aria-valuenow")).toBe("500");
});
