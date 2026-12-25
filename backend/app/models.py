from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


Priority = Literal["low", "medium", "high", "urgent"]
TicketStatus = Literal["open", "pending", "resolved", "closed"]
EscalationType = Literal[
    "unsupported",
    "human_request",
    "legal_threat",
    "safety_issue",
    "low_confidence",
]


class ChatRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=128)
    email: str = Field(..., min_length=3, max_length=254)
    message: str = Field(..., min_length=1, max_length=2000)


class ArticleMatch(BaseModel):
    slug: str
    title: str
    url: str
    category: str = "general"
    body: str = ""
    score: float = 0.0


class CustomerInfo(BaseModel):
    email: str
    full_name: str
    plan: str
    billing_status: str
    seats_limit: int
    renewal_date: Optional[str] = None


class TicketInfo(BaseModel):
    ticket_number: str
    session_id: str
    email: str
    summary: str
    problem: str
    attempted_solutions: str
    priority: Priority
    status: TicketStatus
    escalation_type: EscalationType
    updated_existing: bool = False
    created_at: str
    updated_at: str


class UsageMetrics(BaseModel):
    llm_called: bool = False
    llm_mode: Literal["none_deterministic", "cloudflare_workers_ai", "local_extractive_fallback"] = "none_deterministic"
    model: str = "none"
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    neurons: Optional[float] = None
    error: Optional[str] = None


class ChatResponse(BaseModel):
    session_id: str
    email: str
    answer: str
    route: str
    escalated: bool = False
    refused: bool = False
    top_score: Optional[float] = None
    threshold: float
    articles: list[ArticleMatch] = Field(default_factory=list)
    customer: Optional[CustomerInfo] = None
    ticket: Optional[TicketInfo] = None
    tools_called: list[str] = Field(default_factory=list)
    usage: UsageMetrics
    storage_mode: str


class MessageRecord(BaseModel):
    id: str
    session_id: str
    email: str
    role: Literal["user", "assistant", "system"]
    content: str
    route: Optional[str] = None
    article_slugs: list[str] = Field(default_factory=list)
    model: Optional[str] = None
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    created_at: str


class MetricsSummary(BaseModel):
    storage_mode: str
    total_assistant_turns: int
    llm_turns: int
    deterministic_turns: int
    llm_avoidance_rate: float
    total_input_tokens: int
    total_output_tokens: int
    avg_latency_ms: float
    open_tickets: int
    route_counts: dict[str, int]
    model_counts: dict[str, int]
    llm_errors: int = 0
    last_llm_error: Optional[str] = None
    total_neurons: float = 0.0
