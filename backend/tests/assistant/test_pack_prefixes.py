"""Every path an app's assistant pack names is one the app declares to the hub, so the hub's
relay (`directory.owner`) never answers 403 "not one of its paths" for a tool or a change."""

import importlib
import re

import pytest

from omnikrux.hub import prefix_matches

# The module that holds each app's PREFIXES (Kubernetes keeps them in main.py).
HOME = {
    "calendar": "app",
    "compliance": "app",
    "email": "app",
    "infra": "app",
    "kubernetes": "main",
    "monitoring": "app",
    "secops": "app",
}


def _paths(app: str) -> list[str]:
    pack = importlib.import_module(f"omnikrux.{app}.assistant_pack").PACK
    found = [t["path"] for t in pack["tools"]]
    found += [c["plan"]["path"] for c in pack.get("changes", [])]
    return [re.sub(r"\{[^}]+\}", "sample", p) for p in found]


@pytest.mark.parametrize("app", sorted(HOME))
def test_pack_paths_are_declared_prefixes(app):
    prefixes = importlib.import_module(f"omnikrux.{app}.{HOME[app]}").PREFIXES
    lost = [p for p in _paths(app) if not any(prefix_matches(x, p) for x in prefixes)]
    assert not lost, f"{app} declares no prefix for {lost}"
