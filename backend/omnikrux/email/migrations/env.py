"""Email's own chain: every email_* table, in Email's own database."""

from omnikrux.db import run_chain

# Imported to register its tables on Base.metadata.
from omnikrux.email import models as email_models  # noqa: F401

run_chain()
