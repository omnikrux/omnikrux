"""The Assistant's own chain: every assistant_* table, in the Assistant's own database."""

# Imported to register its tables on Base.metadata.
from omnikrux.assistant import models as assistant_models  # noqa: F401
from omnikrux.db import run_chain

run_chain()
