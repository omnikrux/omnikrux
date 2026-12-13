"""What the hub's compliance switch asks of privileged work. An app process sets
`app.state.compliance_on`; without a hub there is no switch and it is off."""

from fastapi import HTTPException
from pydantic import BaseModel, Field

REASON_MAX = 500
REASON_REQUIRED = {
    "code": "reason_required",
    "message": "Compliance mode is on: give a short reason for this.",
}


class ReasonIn(BaseModel):
    reason: str | None = Field(default=None, max_length=REASON_MAX)


async def is_on(state) -> bool:
    """Read now, never cached. Raises 503 when the hub can't be asked: unknown is not off."""
    check = getattr(state, "compliance_on", None)
    return False if check is None else await check()


def reason_details(on: bool, reason: str | None) -> dict:
    """What the audit record of a privileged call adds: nothing while off; 422 when blank."""
    if not on:
        return {}
    if not (text := (reason or "").strip()):
        raise HTTPException(status_code=422, detail=REASON_REQUIRED)
    return {"reason": text}
