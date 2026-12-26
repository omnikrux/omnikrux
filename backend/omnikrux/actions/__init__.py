"""Actions: every change OmniKrux makes to a cluster, each a handler registered with the
pipeline (`omnikrux.actions.pipeline`) under its action name."""

from omnikrux.actions import create as _create  # noqa: F401  its route joins the pipeline's
from omnikrux.actions.cronjobs import ResumeAction, RunNowAction, SuspendAction
from omnikrux.actions.delete import DeleteAction
from omnikrux.actions.edit import EditAction
from omnikrux.actions.evict import EvictAction
from omnikrux.actions.gitops import ArgoRefreshAction, ArgoSyncAction, FluxReconcileAction
from omnikrux.actions.nodes import CordonAction, DrainAction, UncordonAction
from omnikrux.actions.pipeline import register
from omnikrux.actions.workloads import RestartAction, RollbackAction, ScaleAction

register("edit", EditAction())
register("scale", ScaleAction())
register("restart", RestartAction())
register("rollback", RollbackAction())
register("delete", DeleteAction())
register("evict", EvictAction())
register("cordon", CordonAction())
register("uncordon", UncordonAction())
register("drain", DrainAction())
register("suspend", SuspendAction())
register("resume", ResumeAction())
register("run_now", RunNowAction())
register("argo_refresh", ArgoRefreshAction())
register("argo_sync", ArgoSyncAction())
register("flux_reconcile", FluxReconcileAction())
