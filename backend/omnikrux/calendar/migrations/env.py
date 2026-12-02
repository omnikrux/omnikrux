"""Calendar's own chain: every calendar_* table, in Calendar's own database."""

# Imported to register its tables on Base.metadata.
from omnikrux.calendar import models as calendar_models  # noqa: F401
from omnikrux.db import run_chain

run_chain()
