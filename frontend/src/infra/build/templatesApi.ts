import { useQuery } from "@tanstack/react-query";
import { deleteEmpty, getJson, postJson } from "../../api/http";
import type { Provider } from "../api";
import type { Cost, ReplicaPreview } from "./api";

const BASE = "/api/infra";
export interface TemplateParam { key: string; path: string; label: string }
export interface Template {
  id: string; name: string; description: string; cloud: Provider; params: TemplateParam[]; prefix: boolean;
  /** Saved ones know the environment they came from; starters do not. */
  source?: string; created_at?: string; starter?: string;
}
export interface TemplateRow { key: string; path: string; label: string; value: string | number | boolean | null; options: string[] | null; missing: boolean }
export interface UsePreview { rows: TemplateRow[]; not_carried: ReplicaPreview["not_carried"]; problems: { message: string }[] }
export interface UseBody { template_id: string; service: string; name: string; account_id: string; region: string; prefix?: string; values: Record<string, string | number | boolean> }
export interface SaveField { key: string; path: string; label: string; type: string; value: string | number | boolean | null }

export const useTemplates = () => useQuery({ queryKey: ["infra", "templates"], queryFn: () => getJson<{ templates: Template[]; starters: Template[] }>(`${BASE}/templates`), retry: false });
export const previewUse = (body: UseBody) => postJson<UsePreview>(`${BASE}/templates/use/preview`, body);
export const costOfUse = (body: UseBody) => postJson<{ cost: Cost | null }>(`${BASE}/templates/use/cost`, body);
export const useTemplate = (body: UseBody) => postJson<{ environment: { id: string }; plan: { id: string } | null }>(`${BASE}/templates/use`, body);
export const removeTemplate = (id: string) => deleteEmpty(`${BASE}/templates/${encodeURIComponent(id)}`);
export const getSaveForm = (environmentId: string) => getJson<{ fields: SaveField[]; not_carried: ReplicaPreview["not_carried"] }>(`${BASE}/environments/${encodeURIComponent(environmentId)}/template`);
export const saveAsTemplate = (environmentId: string, body: { name: string; description: string; params: { key: string; path: string }[]; prefix: boolean }) =>
  postJson<{ template: Template; not_carried: ReplicaPreview["not_carried"] }>(`${BASE}/environments/${encodeURIComponent(environmentId)}/template`, body);
