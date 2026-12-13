import { useQuery } from "@tanstack/react-query";
import { getJson } from "../api/http";

export interface Control { id: string; area: string; title: string; guidance: string; iso: string[]; soc2: string[] }
export interface Library {
  frameworks: {
    iso27001: { title: string; items: Record<string, string> };
    soc2: { title: string; categories: Record<string, string>; items: Record<string, { category: string; title: string }> };
  };
  areas: Record<string, string>;
  controls: Control[];
}

// The library ships with the app: it changes only with a new version.
export const useLibrary = () => useQuery({ queryKey: ["compliance", "controls"], queryFn: () => getJson<Library>("/api/compliance/controls"), staleTime: Infinity });
