"""Every route under /api/monitoring. The feature routers' routes are added here."""

from fastapi import APIRouter, Depends

from omnikrux.actions.pipeline import cancel_job, get_job
from omnikrux.monitoring.alerts.router import router as alerts_router
from omnikrux.monitoring.assistant_pack import router as assistant_pack_router
from omnikrux.monitoring.assistant_plan import router as assistant_plan_router
from omnikrux.monitoring.assistant_plan_manage import router as assistant_manage_router
from omnikrux.monitoring.assistant_plan_setup import router as assistant_setup_router
from omnikrux.monitoring.assistant_reads import router as assistant_reads_router
from omnikrux.monitoring.checks.api import router as checks_router
from omnikrux.monitoring.dashboards.api import router as dashboards_router
from omnikrux.monitoring.explore.api import router as explore_router
from omnikrux.monitoring.incidents.api import router as incidents_router
from omnikrux.monitoring.install.api import router as install_router
from omnikrux.monitoring.made import router as made_router
from omnikrux.monitoring.projects.api import router as projects_router
from omnikrux.monitoring.projects.cluster_uses import router as cluster_uses_router
from omnikrux.monitoring.query.api import router as query_router
from omnikrux.monitoring.roles import check_role
from omnikrux.monitoring.servers.api import router as servers_router
from omnikrux.monitoring.sources.api import finding_router
from omnikrux.monitoring.sources.api import router as sources_router
from omnikrux.monitoring.status_page import router as status_page_router
from omnikrux.monitoring.transfer.api import router as transfer_router
from omnikrux.monitoring.transfer.importing import router as import_router
from omnikrux.monitoring.transfer.update import router as update_router
from omnikrux.monitoring.web import adopt as adopt_routes
from omnikrux.monitoring.web import refuse_cross_origin

router = APIRouter(
    prefix="/api/monitoring",
    dependencies=[Depends(refuse_cross_origin), Depends(check_role)],
)


def adopt(feature: APIRouter, into: APIRouter = router) -> None:
    """Add a feature router's routes to `into` (the Monitoring router by default); see
    `web.adopt`."""
    adopt_routes(feature, into)


adopt(assistant_pack_router)
adopt(assistant_plan_router)
adopt(assistant_manage_router)
adopt(assistant_setup_router)
adopt(assistant_reads_router)
adopt(made_router)
adopt(sources_router)
adopt(finding_router)
adopt(projects_router)
adopt(cluster_uses_router)
adopt(query_router)
adopt(dashboards_router)
adopt(explore_router)
adopt(alerts_router)
adopt(incidents_router)
adopt(status_page_router)
adopt(checks_router)
adopt(servers_router)
adopt(install_router)
adopt(transfer_router)
adopt(import_router)
adopt(update_router)

# The install job's progress, under Monitoring's own paths (the hub forwards /api/monitoring).
router.add_api_route("/actions/jobs/{job_id}", get_job, methods=["GET"])
router.add_api_route("/actions/jobs/{job_id}/cancel", cancel_job, methods=["POST"])
