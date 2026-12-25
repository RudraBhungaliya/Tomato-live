from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.config import get_settings
from app.errors import forbidden
from app.routes.orders import SSE_HEADERS
from app.schemas import Overview
from app.security import Principal, require_role, stream_principal
from app.services.overview import overview
from app.sse import ops_stream
from app.state_machine import Role

router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.get("/overview", dependencies=[Depends(require_role(Role.ADMIN))])
async def get_overview() -> Overview:
    """Everything the live map needs. Computed at most once a second per process."""
    return Overview.model_validate(await overview(), from_attributes=True)


@router.get("/stream", response_class=StreamingResponse)
async def stream_overview(principal: Principal = Depends(stream_principal)):
    """Server-sent events: the same overview, pushed every second."""
    if principal.role != Role.ADMIN:
        raise forbidden("Requires role: ADMIN")
    return StreamingResponse(
        ops_stream(principal), media_type="text/event-stream", headers=SSE_HEADERS
    )


@router.get("/config")
async def ui_config() -> dict[str, bool]:
    """Public: lets the dashboard decide whether to offer the demo controls."""
    return {"eval_enabled": get_settings().eval_enabled}
