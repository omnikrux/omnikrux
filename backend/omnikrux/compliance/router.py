"""Every route under /api/compliance."""

from fastapi import APIRouter, Depends, HTTPException, Request

from omnikrux.compliance import library
from omnikrux.security.identity import role_check
from omnikrux.web_security import is_cross_origin


async def refuse_cross_origin(request: Request) -> None:
    """Reads too: another site's page must not read the company's compliance state."""
    if is_cross_origin(request):
        raise HTTPException(
            403, {"code": "cross_origin", "message": "Cross-origin request refused"}
        )


# Viewer and Auditor read, Operator applies fixes, Admin runs the process and turns it on.
ROLES = role_check("compliance")
router = APIRouter(
    prefix="/api/compliance", dependencies=[Depends(refuse_cross_origin), Depends(ROLES)]
)


@router.get("/controls")
async def controls() -> dict:
    return library.as_json()
