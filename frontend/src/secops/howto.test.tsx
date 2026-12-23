import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ConnectForm } from "./ConnectForm";
import { DESTINATION, PLATFORM, REGISTRY } from "./howto";

afterEach(() => { cleanup(); localStorage.clear(); });

it("shows the steps for the chosen platform and changes them with it", () => {
  render(<ConnectForm busy={false} error={null} onSave={vi.fn()} onCancel={vi.fn()} />);
  expect(screen.getByLabelText("How to get this")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Platform"), { target: { value: "gitlab" } });
  expect(document.querySelectorAll("ol li").length).toBe(PLATFORM.gitlab.length);
});

it("keeps every step short, with no dashes used as punctuation", () => {
  for (const group of [PLATFORM, REGISTRY, DESTINATION]) {
    for (const steps of Object.values(group)) {
      for (const st of steps) {
        const text = typeof st.text === "string" ? st.text : "";
        expect(text.includes("\u2014")).toBe(false);
        expect(text.includes(" -- ")).toBe(false);
      }
    }
  }
});
