"""Security's own chain: every secops_* table, in Security's own database."""

# Imported to register its tables on Base.metadata.
from omnikrux.db import run_chain
from omnikrux.secops import models as secops_models  # noqa: F401

run_chain()
