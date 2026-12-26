import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { OpenLinksCard } from "./OpenLinksCard";
import { fakeHub } from "../../test/fakeHub";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("off: says old links work again when it is turned on, and where to remove them", async () => {
  fakeHub({ "GET /open-links": () => ({ on: false }) });
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><OpenLinksCard /></QueryClientProvider>);
  expect(await screen.findByText(/work again when this is turned on.*remove.*in Calendar/)).toBeTruthy();
});
