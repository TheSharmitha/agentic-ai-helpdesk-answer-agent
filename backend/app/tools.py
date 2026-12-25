from __future__ import annotations

from typing import Optional

from .models import ArticleMatch, CustomerInfo, TicketInfo
from .repository import HelpDeskRepository


class HelpDeskTools:
    """
    The 4 deterministic tools exposed to the single Help-Desk orchestrator:
    1. search_docs(query)
    2. get_customer(email)
    3. create_ticket(session_id, summary, priority)
    4. handover(session_id, summary)
    """

    def __init__(self, repo: HelpDeskRepository, top_k_docs: int = 3) -> None:
        self._repo = repo
        self._top_k_docs = max(1, min(top_k_docs, 3))

    def search_docs(self, query: str) -> list[ArticleMatch]:
        """Search ONLY the 10 curated help articles, returning at most top 3."""
        return self._repo.search_articles(query=query, top_k=self._top_k_docs)

    def get_customer(self, email: str) -> Optional[CustomerInfo]:
        """Retrieve customer record strictly for the provided session-bound email."""
        return self._repo.get_customer_by_email(email=email)

    def create_ticket(
        self,
        session_id: str,
        summary: str,
        priority: str = "medium",
        *,
        email: str,
        problem: str = "",
        attempted_solutions: str = "",
        escalation_type: str = "unsupported",
    ) -> TicketInfo:
        """
        Create or update the single open ticket for this session.
        Guarantees at most one open ticket per session and records problem + attempted solutions.
        """
        normalized_priority = priority if priority in ("low", "medium", "high", "urgent") else "medium"
        return self._repo.upsert_open_ticket(
            session_id=session_id,
            email=email,
            summary=summary,
            problem=problem,
            attempted_solutions=attempted_solutions,
            priority=normalized_priority,
            escalation_type=escalation_type,
        )

    def handover(
        self,
        session_id: str,
        summary: str,
        *,
        email: str,
        problem: str = "",
        attempted_solutions: str = "",
        escalation_type: str = "human_request",
        priority: str = "high",
    ) -> TicketInfo:
        """
        Immediately escalate the session to a human support specialist.
        Reuses the session's single open ticket if one already exists.
        """
        return self._repo.upsert_open_ticket(
            session_id=session_id,
            email=email,
            summary=summary,
            problem=problem,
            attempted_solutions=attempted_solutions,
            priority=priority,
            escalation_type=escalation_type,
        )
