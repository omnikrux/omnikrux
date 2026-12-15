"""Run history: statistics per pipeline and the findings they give. Pure functions."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from ..facts import Job, Run
from .base import Hit, hit, register

FLAKY_LIMIT = 0.05  # share of commits that flaked
LONG_JOB = 30 * 60  # seconds
MIN_RUNS = 10  # fewer runs than this say too little to judge
_INSTALL = re.compile(
    r"(?i)install|restore|dependenc|\b(?:npm|yarn|pnpm|pip|bundle|gradle|maven|mvn|cargo)\b"
)
_CACHE = re.compile(r"(?i)\bcache\b|Cache@\d")
_TIMEOUT = re.compile(r"(?i)timeout-minutes|timeoutInMinutes|\btimeout\s*:")

register(
    "any",
    [
        ("runs.flaky", "medium", "Flaky jobs"),
        ("runs.no-cache", "low", "Dependencies are fetched on every run"),
        ("runs.no-timeout", "medium", "Long jobs without a timeout"),
    ],
    area="runs",
)


@dataclass(frozen=True)
class PipelineStats:
    pipeline: str
    runs: int
    success_rate: float | None  # success / (success + failure); None with no finished runs
    flaky_rate: float  # share of commits whose runs had a job fail then pass
    flaky_jobs: tuple[tuple[str, int], ...]  # job name, times flaky
    p50_seconds: float | None
    p95_seconds: float | None
    queue_p50_seconds: float | None
    minutes: float
    slowest_steps: tuple[tuple[str, str, float], ...]  # job, step, p50 seconds; top 5


def _pct(xs: Sequence[float], q: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return s[max(0, math.ceil(q * len(s)) - 1)]  # nearest rank


def _secs(a: datetime | None, b: datetime | None) -> float | None:
    return max(0.0, (b - a).total_seconds()) if a and b else None


def _job_seconds(j: Job) -> float | None:
    return _secs(j.started, j.finished)


def _flaky(group: Sequence[Run]) -> list[str]:
    """Jobs of one commit that failed and later passed (reruns are separate runs or repeated jobs)."""
    seen: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
    for r in group:
        for j in r.jobs:
            seen[j.name].append((j.started or r.created, j.status))
    out = []
    for name, tries in seen.items():
        order = [s for _, s in sorted(tries, key=lambda t: t[0])]
        if "failure" in order and "success" in order[order.index("failure") :]:
            out.append(name)
    return out


def stats(runs: Sequence[Run]) -> list[PipelineStats]:
    by: dict[str, list[Run]] = defaultdict(list)
    for r in runs:
        by[r.pipeline].append(r)
    out = []
    for pipe, rs in sorted(by.items()):
        ok = sum(r.status == "success" for r in rs)
        bad = sum(r.status == "failure" for r in rs)
        commits: dict[str, list[Run]] = defaultdict(list)
        for r in rs:
            commits[r.commit].append(r)
        flaky_jobs: dict[str, int] = defaultdict(int)
        flaky_commits = 0
        for g in commits.values():
            names = _flaky(g)
            flaky_commits += bool(names)
            for n in names:
                flaky_jobs[n] += 1
        durations = [d for r in rs if (d := _secs(r.created, r.finished)) is not None]
        queues = [q for r in rs for j in r.jobs if (q := _secs(j.queued, j.started)) is not None]
        total = 0.0
        for r in rs:
            job_secs = [d for j in r.jobs if (d := _job_seconds(j)) is not None]
            total += sum(job_secs) if job_secs else (_secs(r.created, r.finished) or 0.0)
        steps: dict[tuple[str, str], list[float]] = defaultdict(list)
        for r in rs:
            for j in r.jobs:
                for st in j.steps:
                    steps[(j.name, st.name)].append(st.seconds)
        slow = sorted(
            ((j, s, _pct(v, 0.5) or 0.0) for (j, s), v in steps.items()),
            key=lambda t: (-t[2], t[0], t[1]),
        )[:5]
        out.append(
            PipelineStats(
                pipe,
                len(rs),
                ok / (ok + bad) if ok + bad else None,
                flaky_commits / len(commits),
                tuple(sorted(flaky_jobs.items(), key=lambda t: (-t[1], t[0]))),
                _pct(durations, 0.5),
                _pct(durations, 0.95),
                _pct(queues, 0.5),
                total / 60,
                tuple(slow),
            )
        )
    return out


def check_history(
    stats: Sequence[PipelineStats], runs: Sequence[Run], files: Mapping[str, str]
) -> list[Hit]:
    out: list[Hit] = []
    for s in stats:
        if s.runs < MIN_RUNS:
            continue
        place = f"Pipeline {s.pipeline}"
        if s.flaky_rate > FLAKY_LIMIT:
            names = ", ".join(f"{n} ({c}x)" for n, c in s.flaky_jobs[:5])
            out.append(
                hit(
                    "runs.flaky",
                    s.pipeline,
                    None,
                    "A job that fails and then passes on the same commit teaches people to "
                    "rerun and ignore red builds, and every rerun costs minutes.",
                    f"{s.flaky_rate:.0%} of commits flaked: {names}",
                    steps="Look at the failed attempts of these jobs, find what differs (a "
                    "timing, a shared resource, a network call) and fix or isolate it. Do not "
                    "add an automatic retry before you know the cause.",
                    place=place,
                )
            )
        text = files.get(s.pipeline)
        if text is None:  # pipeline file not read: nothing to say about its content
            continue
        mine = [r for r in runs if r.pipeline == s.pipeline]
        if not _CACHE.search(text):
            secs = sum(
                st.seconds
                for r in mine
                for j in r.jobs
                for st in j.steps
                if _INSTALL.search(st.name)
            )
            if secs:
                saved = secs / 60 / 2  # a cache hit roughly halves a dependency step
                out.append(
                    hit(
                        "runs.no-cache",
                        s.pipeline,
                        None,
                        "Every run downloads the same dependencies again.",
                        f"{secs / 60:.0f} minutes in install steps over {len(mine)} runs; "
                        f"a cache could save about {saved:.0f} of them",
                        steps="Cache the package manager's download folder, keyed on the lock "
                        "file.",
                        place=place,
                    )
                )
        long_ = sum(any((_job_seconds(j) or 0) > LONG_JOB for j in r.jobs) for r in mine)
        if long_ >= 3 and long_ / len(mine) >= 0.1 and not _TIMEOUT.search(text):
            out.append(
                hit(
                    "runs.no-timeout",
                    s.pipeline,
                    None,
                    "A stuck job keeps running, and keeps a runner busy, until the platform's "
                    "own limit stops it.",
                    f"{long_} of {len(mine)} runs had a job over 30 minutes; no timeout is set",
                    steps="Set a timeout on each job, a little above its normal longest run.",
                    place=place,
                )
            )
    return out
