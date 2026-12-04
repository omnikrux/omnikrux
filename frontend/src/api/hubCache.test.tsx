import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { useClusters } from "./useClusters";
import { useKinds } from "./useKinds";

afterEach(() => vi.unstubAllGlobals());

function Page({ n }: { n: number }) {
  const clusters = useClusters();
  const kinds = useKinds();
  return <p>page {n}: {clusters.data?.length ?? "…"} {kinds.data ? "kinds" : "…"}</p>;
}

it("switching pages does not fetch the hub calls again, a real change still does", async () => {
  const fetchMock = vi.fn(async (url: string) => new Response(JSON.stringify(String(url).includes("kinds") ? { kinds: [] } : []), { headers: { "content-type": "application/json" } }));
  vi.stubGlobal("fetch", fetchMock);
  const client = new QueryClient();
  let go = (_n: number) => {};
  function Host() {
    const [n, setN] = useState(1);
    go = setN;
    return <Page key={n} n={n} />; // a page switch: the readers mount again
  }
  render(<QueryClientProvider client={client}><Host /></QueryClientProvider>);
  await waitFor(() => expect(screen.getByText(/page 1: 0 kinds/)).toBeTruthy());
  expect(fetchMock).toHaveBeenCalledTimes(2);
  for (let n = 2; n <= 21; n++) { go(n); await waitFor(() => expect(screen.getByText(new RegExp(`page ${n}:`))).toBeTruthy()); }
  expect(fetchMock).toHaveBeenCalledTimes(2);
  await client.invalidateQueries({ queryKey: ["clusters"] });
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
});
