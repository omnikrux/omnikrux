"""The hub's own chain: clusters, cloud accounts, discovery, the audit log and the app list."""

# Imported to register their tables on Base.metadata.
from omnikrux.audit import models as audit_models  # noqa: F401
from omnikrux.cloud import models as cloud_models  # noqa: F401
from omnikrux.clusters import models  # noqa: F401
from omnikrux.db import run_chain
from omnikrux.hub import models as hub_models  # noqa: F401

run_chain()
