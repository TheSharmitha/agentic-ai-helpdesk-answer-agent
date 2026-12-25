from __future__ import annotations

from collections import Counter
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from .config import Settings, get_settings
from .llm_client import CloudflareAPIError, CloudflareLLMClient
from .models import (
    ArticleMatch,
    ChatRequest,
    ChatResponse,
    MessageRecord,
    MetricsSummary,
    TicketInfo,
)
from .orchestrator import HelpDeskOrchestrator
from .repository import HelpDeskRepository, build_repository


def create_app(
    *,
    settings: Optional[Settings] = None,
    repo: Optional[HelpDeskRepository] = None,
    llm_client: Optional[CloudflareLLMClient] = None,
) -> FastAPI:
    cfg = settings or get_settings()
    repository = repo or build_repository(cfg)
    llm = llm_client or CloudflareLLMClient(cfg)
    orchestrator = HelpDeskOrchestrator(
        settings=cfg,
        repo=repository,
        llm_client=llm,
    )

    app = FastAPI(
        title="Agentic AI Help-Desk Answer Agent",
        version="1.0.0",
        description=(
            "Single-orchestrator help-desk answer agent with deterministic Python routing, "
            "Supabase PostgreSQL Full-Text Search, and Cloudflare Workers AI (@cf/zai-org/glm-4.7-flash)."
        ),
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.settings = cfg
    app.state.repo = repository
    app.state.llm = llm
    app.state.orchestrator = orchestrator

    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "storage_mode": repository.mode,
            "llm_mode": (
                "cloudflare_workers_ai"
                if llm.configured
                else ("local_extractive_fallback" if cfg.can_use_local_fallback else "unconfigured")
            ),
            "model": cfg.cloudflare_ai_model,
            "min_match_threshold": cfg.min_match_threshold,
            "top_k_docs": cfg.top_k_docs,
            "max_history_messages": cfg.max_history_messages,
            "max_output_tokens": cfg.max_output_tokens,
            "article_count": len(repository.list_articles()),
            "llm_errors": llm.error_count,
        }

    @app.post("/chat", response_model=ChatResponse)
    def chat(payload: ChatRequest) -> ChatResponse:
        try:
            return orchestrator.handle_chat(payload)
        except CloudflareAPIError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Chat processing failed: {exc}") from exc

    @app.get("/articles", response_model=list[ArticleMatch])
    def list_articles() -> list[ArticleMatch]:
        return repository.list_articles()

    @app.get("/sessions/{session_id}", response_model=dict)
    def get_session(session_id: str) -> dict:
        messages: list[MessageRecord] = repository.get_recent_messages(
            session_id=session_id,
            limit=cfg.max_history_messages,
        )
        open_ticket: Optional[TicketInfo] = repository.get_open_ticket(session_id=session_id)
        return {
            "session_id": session_id,
            "bound_email": repository.get_session_email(session_id),
            "messages": [m.model_dump() for m in messages],
            "open_ticket": open_ticket.model_dump() if open_ticket else None,
        }

    @app.get("/tickets", response_model=list[TicketInfo])
    def list_tickets(session_id: Optional[str] = Query(default=None)) -> list[TicketInfo]:
        return repository.list_tickets(session_id=session_id)

    @app.get("/metrics", response_model=MetricsSummary)
    def metrics() -> MetricsSummary:
        assistant_msgs = repository.list_all_assistant_messages()
        total = len(assistant_msgs)
        llm_turns = sum(1 for m in assistant_msgs if (m.model or "none") != "none")
        deterministic_turns = total - llm_turns
        total_in = sum(m.input_tokens for m in assistant_msgs)
        total_out = sum(m.output_tokens for m in assistant_msgs)
        avg_lat = round(sum(m.latency_ms for m in assistant_msgs) / total, 2) if total else 0.0
        route_counts = dict(Counter(m.route or "unknown" for m in assistant_msgs))
        model_counts = dict(Counter(m.model or "none" for m in assistant_msgs))
        open_tickets = sum(1 for t in repository.list_tickets() if t.status == "open")
        return MetricsSummary(
            storage_mode=repository.mode,
            total_assistant_turns=total,
            llm_turns=llm_turns,
            deterministic_turns=deterministic_turns,
            llm_avoidance_rate=round(deterministic_turns / total, 4) if total else 0.0,
            total_input_tokens=total_in,
            total_output_tokens=total_out,
            avg_latency_ms=avg_lat,
            open_tickets=open_tickets,
            route_counts=route_counts,
            model_counts=model_counts,
            llm_errors=llm.error_count,
            last_llm_error=llm.last_error,
            total_neurons=llm.total_neurons,
        )

    return app


app = create_app()
