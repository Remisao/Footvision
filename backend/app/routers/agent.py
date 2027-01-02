"""Endpoints REST/SSE de l'agent IA conversationnel Footvision."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.services.agent.guardrails import (
    RESPONSIBLE_DISCLAIMER_EN,
    RESPONSIBLE_DISCLAIMER_FR,
    SlidingWindowRateLimiter,
)
from app.services.agent.orchestrator import stream_agent_chat
from app.services.agent.schemas import (
    STEP3_TOOL_NAMES,
    AgentChatRequest,
    AgentStatusResponse,
)

router = APIRouter(prefix="/agent", tags=["Assistant IA"])

_rate_limiter = SlidingWindowRateLimiter(max_per_minute=get_settings().agent_rate_limit_per_min)


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.get("/status", response_model=AgentStatusResponse, summary="Statut public de l'Assistant IA")
def get_agent_status() -> AgentStatusResponse:
    settings = get_settings()
    has_claude = bool(settings.anthropic_api_key.strip())
    return AgentStatusResponse(
        enabled=True,
        mode="claude" if has_claude else "deterministic",
        light_model=settings.anthropic_agent_light_model if has_claude else "footvision-router-step3",
        strong_model=settings.anthropic_agent_strong_model if has_claude else "footvision-router-step3",
        tools=list(STEP3_TOOL_NAMES),
        max_tool_calls=settings.agent_max_tool_calls,
        rate_limit_per_min=settings.agent_rate_limit_per_min,
        odds_api_configured=bool(settings.odds_api_key.strip()),
        disclaimer_fr=RESPONSIBLE_DISCLAIMER_FR,
        disclaimer_en=RESPONSIBLE_DISCLAIMER_EN,
    )


@router.post("/chat", summary="Chat IA en streaming SSE (outils MVP : calendrier, forme, pronostic)")
def chat_with_agent(
    payload: AgentChatRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> StreamingResponse:
    settings = get_settings()
    allowed, retry_after = _rate_limiter.allow(_client_ip(request), limit_override=settings.agent_rate_limit_per_min)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Trop de requêtes envoyées à l'Assistant. Réessayez dans {retry_after} s.",
            headers={"Retry-After": str(retry_after)},
        )

    if len(payload.message.strip()) > settings.agent_max_message_chars:
        raise HTTPException(
            status_code=400,
            detail=f"Message trop long (max {settings.agent_max_message_chars} caractères).",
        )

    return StreamingResponse(
        stream_agent_chat(db, payload),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
