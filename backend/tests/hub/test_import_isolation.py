"""Each process loads only its own code: the hub no app, and no app another app."""

import os
import subprocess
import sys

import pytest

KUBERNETES = (
    "omnikrux.kubernetes",
    "omnikrux.watch",
    "omnikrux.logs",
    "omnikrux.exec",
    "omnikrux.metrics",
    "omnikrux.portforward",
    "omnikrux.stream_sessions",
    "omnikrux.resources",
    "omnikrux.actions",
)
MONITORING = ("omnikrux.monitoring",)
EMAIL = ("omnikrux.email",)
CALENDAR = ("omnikrux.calendar",)
INFRA = ("omnikrux.infra",)
# What Monitoring still uses from the Kubernetes app as a library (said in the hand-over).
MONITORING_LIBRARY = ("omnikrux.resources", "omnikrux.actions")


def loaded(module: str) -> set[str]:
    code = (
        f"import sys, {module}\n"
        "print(' '.join(n for n in sys.modules if n.startswith('omnikrux.')))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
        env={**os.environ, "OMNIKRUX_JOIN_KEY": "k" * 40},
    )
    assert out.returncode == 0, out.stderr[-2000:]
    return set(out.stdout.split())


def inside(names: set[str], packages: tuple[str, ...]) -> set[str]:
    return {n for n in names if any(n == p or n.startswith(p + ".") for p in packages)}


@pytest.mark.parametrize(
    ("entry", "forbidden"),
    [
        ("omnikrux.hub.main", KUBERNETES + MONITORING + EMAIL + CALENDAR + INFRA),
        ("omnikrux.kubernetes.main", MONITORING + EMAIL + CALENDAR + INFRA),
        (
            "omnikrux.monitoring.app",
            tuple(p for p in KUBERNETES if p not in MONITORING_LIBRARY) + EMAIL + CALENDAR + INFRA,
        ),
        ("omnikrux.email.app", KUBERNETES + MONITORING + CALENDAR + INFRA),
        ("omnikrux.calendar.app", KUBERNETES + MONITORING + EMAIL + INFRA),
        ("omnikrux.infra.app", KUBERNETES + MONITORING + EMAIL + CALENDAR),
    ],
)
def test_entrypoint_loads_no_other_app(entry, forbidden):
    assert inside(loaded(entry), forbidden) == set()
