"""Compliance's own chain: every compliance_* table, in Compliance's own database."""

# Imported to register its tables on Base.metadata.
from omnikrux.compliance import models as compliance_models  # noqa: F401
from omnikrux.db import run_chain

run_chain()
