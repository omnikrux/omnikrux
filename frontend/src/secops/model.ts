// What the Security screens take as props. The API layer maps its answers into these; screens never fetch.
export const SEVERITIES = ["critical", "high", "medium", "low"] as const;
export type Severity = (typeof SEVERITIES)[number];
export type Counts = Record<Severity, number>;

export type Finding = {
  id: string; severity: Severity; title: string; repo: string; path: string; line: number | null;
  status: string; openFor: string;
  area?: string; owner?: string | null; due?: string | null; namesHidden?: boolean;
  spot?: string; // the place inside the repo or cluster: the file and line, or the namespace and workload
  also?: { tool: string; rule: string; severity: Severity } | null; // the same problem, found by Trivy too
  ends?: string | null; // accepted until, or closed on
};

export type RepoScore = {
  id: string; name: string; platform: string;
  score: number | null; // null: never fully read, so no score is shown
  partly: boolean; counts: Counts;
  unread: "never" | "nothing" | "unreadable" | null; // why there is no score: nothing to check, or not read
};

/** One text replacement of a fix: old is empty when the file is created. */
export type FixEdit = { path: string; old: string; new: string };

/** What was found, always in words (X158): a detection's event as named fields, the check's own text, or why there is no more. */
export type Found = { kind: "event"; fields: { name: string; value: string | null; masked: boolean }[]; time?: string | null; rule?: string | null } | { kind: "text" | "none"; text: string };
export type FindingDetail = Finding & {
  ownerId?: string | null; ownerBy?: string | null; found?: Found | null;
  platform: string; why: string; evidence: string; edits: FixEdit[]; steps: string;
  accepted?: { reason: string; until: string; by: string } | null; prRepo?: string;
  repoScore: number | null; fixPr: { number: string; url: string } | null;
  due: string | null; sourceUrl: string | null; // the file and line on the platform, https only
};

export type ScanView =
  | { state: "idle"; last: string | null; repos: number; failed?: string | null }
  | { state: "running"; done: number; total: number };

export type ConnectionView = {
  id: string; platform: string; label: string; mode: "all" | "chosen";
  excludes: string[]; repos: { name: string; chosen: boolean }[]; reposUnread?: string; // why the list is not there yet
  reads: string; error: string | null; // error: the platform's reason in plain words
};

