from fastapi import APIRouter, Depends

from app.ratelimit import limit
from app.schemas import SupportAnswer, SupportAsk
from app.security import Principal, current_principal
from app.services import support

router = APIRouter(prefix="/api/support", tags=["support"])


@router.post("/ask", dependencies=[Depends(limit("support", "rate_limit_support_per_minute"))])
async def ask(body: SupportAsk, principal: Principal = Depends(current_principal)) -> SupportAnswer:
    return await support.answer(body, principal)
