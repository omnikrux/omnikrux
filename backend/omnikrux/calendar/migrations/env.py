"""Calendar's own chain: every calendar_* table, in Calendar's own database."""

from omnikrux.db import run_chain

# Imported to register its tables on Base.metadata.
from omnikrux.calendar import models as calendar_models  # noqa: F401

run_chain()
