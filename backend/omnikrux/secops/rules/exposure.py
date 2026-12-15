"""Exposure checks (S5c): a vulnerability attackers use, behind something the internet reaches.
The hits are made by `exposure.py`, which knows the entry points; this only names the checks."""

from __future__ import annotations

from .base import register

register(
    "any",
    [
        (
            "exposure.known-exploited",
            "critical",
            "Known exploited vulnerability reachable from the internet",
        ),
        (
            "exposure.likely-exploited",
            "high",
            "Likely exploited vulnerability reachable from the internet",
        ),
    ],
    area="exposure",
)
