"""Cloud's own chain: every infra_* table, in Cloud's own database."""

# Imported to register its tables on Base.metadata.
from omnikrux.db import run_chain
from omnikrux.infra import models as infra_models  # noqa: F401

run_chain()
