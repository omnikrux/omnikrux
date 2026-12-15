// What the Security screens take as props. The API layer maps its answers into these; screens never fetch.
export const SEVERITIES = ["critical", "high", "medium", "low"] as const;
export type Severity = (typeof SEVERITIES)[number];
export type Counts = Record<Severity, number>;

export type Finding = {
  id: string; severity: Severity; title: string; repo: string; path: string; line: number | null;
  status: string; openFor: string;
};

export type RepoScore = {
  id: string; name: string; platform: string; systems: string;
  score: number | null; // null: never fully read, so no score is shown
  partly: boolean; counts: Counts;
};

/** One text replacement of a fix: old is empty when the file is created. */
export type FixEdit = { path: string; old: string; new: string };

export type FindingDetail = Finding & {
  platform: string; why: string; evidence: string; edits: FixEdit[]; steps: string;
  repoScore: number | null; fixPr: { number: string; url: string } | null;
};

export type ScanView =
  | { state: "idle"; last: string | null; next: string | null; repos: number }
  | { state: "running"; done: number; total: number };

export type ConnectionView = {
  id: string; platform: string; label: string; mode: "all" | "chosen";
  excludes: string[]; repos: { name: string; chosen: boolean }[];
  reads: string; error: string | null; // error: the platform's reason in plain words
};

export const AREAS = {
  images: ["Images", "Connect a container registry and OmniKrux reads the images your pipelines build."],
  clusters: ["Clusters", "Read the security state of the clusters already in the Kubernetes app."],
  exposure: ["Exposure", "See which services and ingresses can be reached from outside."],
  identity: ["Identity", "Review who and what holds access to your repos and clouds."],
  siem: ["SIEM (Wazuh)", "Connect a Wazuh manager to bring host alerts into one place."],
} as const;
export type AreaId = keyof typeof AREAS;
