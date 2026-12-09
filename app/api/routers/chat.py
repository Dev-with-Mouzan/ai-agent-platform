from fastapi import APIRouter
from fastapi import HTTPException
from fastapi import Request
from fastapi import Depends
from fastapi import status

from app.api.dependencies.services import get_agent_service
from app.api.schemas.chat import ChatRequest
from app.api.schemas.chat import ChatResponse
from app.core.rate_limit import check_rate_limit
from app.core.rate_limit import retry_after_seconds
from app.services.agent_service import AgentService

router = APIRouter(
    prefix="/chat",
    tags=["Chat"],
)


@router.post(
    "",
    response_model=ChatResponse,
    status_code=status.HTTP_200_OK,
    summary="Send a chat message to the AI agent",
    description=(
        "Temporary endpoint used to verify the complete "
        "AI request pipeline before communication "
        "channel integrations."
    ),
)
async def chat(
    request: ChatRequest,
    http_request: Request,
    service: AgentService = Depends(get_agent_service),
) -> ChatResponse:
    """
    Delegate the request to the application service.

    The API layer intentionally contains no business logic.
    """

    client_ip = http_request.client.host if http_request.client else "unknown"
    key = f"chat:{client_ip}:{request.platform}:{request.platform_user_id}"
    if not check_rate_limit(key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded",
            headers={"Retry-After": str(retry_after_seconds(key))},
        )

    return await service.chat(request)