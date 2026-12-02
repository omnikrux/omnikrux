"""Monitoring's own chain: every monitoring_* table, in Monitoring's own database."""

from omnikrux.db import run_chain

# Imported to register its tables on Base.metadata.
from omnikrux.monitoring import models as monitoring_models  # noqa: F401

run_chain()
