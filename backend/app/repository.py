from __future__ import annotations

import math
import re
import uuid
from datetime import datetime, timezone
from typing import Optional

from .config import Settings
from .models import ArticleMatch, CustomerInfo, MessageRecord, TicketInfo
from .seed_data import SEED_ARTICLES, SEED_CUSTOMERS


STOP_WORDS = {
    "a", "an", "the", "and", "or", "for", "are", "but", "not", "you", "all",
    "can", "had", "her", "was", "one", "our", "out", "has", "how", "what",
    "when", "where", "who", "why", "with", "from", "this", "that", "does",
    "did", "into", "your", "about", "have", "will", "would", "could", "should",
    "please", "help", "need", "want", "know", "tell", "give", "show", "much",
    "many", "is", "it", "in", "on", "at", "to", "of", "by", "be", "my", "me",
    "i", "we", "they", "them", "there", "their", "been", "do", "up", "if",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    result: list[str] = []
    for tok in tokens:
        if len(tok) < 2 or tok in STOP_WORDS:
            continue
        # Light stemming so plural/gerund forms match like PostgreSQL english tsvector
        if len(tok) > 4 and tok.endswith("ing"):
            stem = tok[:-3]
        elif len(tok) > 3 and tok.endswith("ed"):
            stem = tok[:-2]
        elif len(tok) > 3 and tok.endswith("es") and tok[:-2].endswith(("s", "x", "z", "ch", "sh")):
            stem = tok[:-2]
        elif len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
            stem = tok[:-1]
        else:
            stem = tok
        result.append(stem)
    return result


class HelpDeskRepository:
    """Abstract repository interface implemented by Supabase and local fallback stores."""

    mode: str = "unknown"

    def search_articles(self, query: str, top_k: int = 3) -> list[ArticleMatch]:
        raise NotImplementedError

    def list_articles(self) -> list[ArticleMatch]:
        raise NotImplementedError

    def get_customer_by_email(self, email: str) -> Optional[CustomerInfo]:
        raise NotImplementedError

    def get_session_email(self, session_id: str) -> Optional[str]:
        raise NotImplementedError

    def get_recent_messages(self, session_id: str, limit: int = 10) -> list[MessageRecord]:
        raise NotImplementedError

    def append_message(
        self,
        *,
        session_id: str,
        email: str,
        role: str,
        content: str,
        route: Optional[str] = None,
        article_slugs: Optional[list[str]] = None,
        model: Optional[str] = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        latency_ms: int = 0,
    ) -> MessageRecord:
        raise NotImplementedError

    def upsert_open_ticket(
        self,
        *,
        session_id: str,
        email: str,
        summary: str,
        problem: str,
        attempted_solutions: str,
        priority: str,
        escalation_type: str,
    ) -> TicketInfo:
        raise NotImplementedError

    def get_open_ticket(self, session_id: str) -> Optional[TicketInfo]:
        raise NotImplementedError

    def list_tickets(self, session_id: Optional[str] = None) -> list[TicketInfo]:
        raise NotImplementedError

    def list_all_assistant_messages(self) -> list[MessageRecord]:
        raise NotImplementedError


class LocalMemoryRepository(HelpDeskRepository):
    """
    In-memory repository used when Supabase credentials are not configured.
    Mirrors the PostgreSQL schema constraints, weighted FTS scoring,
    session email binding, and single-open-ticket-per-session rule.
    """

    mode = "local_memory"

    def __init__(self) -> None:
        self._articles: list[dict] = [dict(a) for a in SEED_ARTICLES]
        self._customers: dict[str, dict] = {
            c["email"].lower(): dict(c) for c in SEED_CUSTOMERS
        }
        self._messages: list[MessageRecord] = []
        self._tickets: dict[str, TicketInfo] = {}  # keyed by ticket_number
        self._open_ticket_by_session: dict[str, str] = {}  # session_id -> ticket_number

    def list_articles(self) -> list[ArticleMatch]:
        return [
            ArticleMatch(
                slug=a["slug"],
                title=a["title"],
                url=a["url"],
                category=a["category"],
                body=a["body"],
                score=1.0,
            )
            for a in self._articles
        ]

    def search_articles(self, query: str, top_k: int = 3) -> list[ArticleMatch]:
        capped_k = max(1, min(top_k, 3))
        q_tokens = _tokenize(query)
        if not q_tokens:
            return []
        unique_q = list(dict.fromkeys(q_tokens))

        scored: list[ArticleMatch] = []
        for article in self._articles:
            title_tokens = set(_tokenize(article["title"]))
            keyword_tokens = set(_tokenize(" ".join(article["keywords"])))
            category_tokens = set(_tokenize(article["category"]))
            body_tokens = _tokenize(article["body"])
            body_set = set(body_tokens)

            weighted_hits = 0.0
            matched_terms = 0
            for qt in unique_q:
                term_score = 0.0
                if qt in title_tokens:
                    term_score = max(term_score, 3.0)
                if qt in keyword_tokens:
                    term_score = max(term_score, 2.2)
                if qt in category_tokens:
                    term_score = max(term_score, 1.4)
                if qt in body_set:
                    tf = body_tokens.count(qt)
                    term_score = max(term_score, min(1.3, 0.8 + 0.15 * math.log1p(tf)))
                if term_score > 0:
                    matched_terms += 1
                    weighted_hits += term_score

            if matched_terms == 0:
                continue

            coverage = matched_terms / len(unique_q)
            # Combine weighted relevance and query coverage, normalized to [0, 1]
            # Strongly rewards domain-matched articles while penalizing vague/off-topic hits.
            raw = (weighted_hits / max(len(unique_q), 1)) * 0.28 + coverage * 0.30
            if matched_terms >= 2:
                raw += 0.12
            if any(qt in title_tokens for qt in unique_q):
                raw += 0.10
            normalized = round(min(1.0, raw / (raw + 0.38) * 1.35), 4)
            # Clamp single weak body-only keyword coincidence so unsupported topics escalate
            if matched_terms == 1 and coverage < 0.35 and not any(
                qt in title_tokens or qt in keyword_tokens for qt in unique_q
            ):
                normalized = min(normalized, 0.20)
            # If the query has >=3 terms and only 1 unrelated keyword matches, cap below threshold
            if len(unique_q) >= 3 and coverage <= 0.25:
                normalized = min(normalized, 0.22)

            scored.append(
                ArticleMatch(
                    slug=article["slug"],
                    title=article["title"],
                    url=article["url"],
                    category=article["category"],
                    body=article["body"],
                    score=normalized,
                )
            )

        scored.sort(key=lambda item: item.score, reverse=True)
        return scored[:capped_k]

    def get_customer_by_email(self, email: str) -> Optional[CustomerInfo]:
        row = self._customers.get(email.strip().lower())
        if not row:
            return None
        return CustomerInfo(**row)

    def get_session_email(self, session_id: str) -> Optional[str]:
        for msg in self._messages:
            if msg.session_id == session_id:
                return msg.email.lower()
        return None

    def get_recent_messages(self, session_id: str, limit: int = 10) -> list[MessageRecord]:
        capped = max(1, min(limit, 10))
        session_msgs = [m for m in self._messages if m.session_id == session_id]
        return session_msgs[-capped:]

    def append_message(
        self,
        *,
        session_id: str,
        email: str,
        role: str,
        content: str,
        route: Optional[str] = None,
        article_slugs: Optional[list[str]] = None,
        model: Optional[str] = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        latency_ms: int = 0,
    ) -> MessageRecord:
        rec = MessageRecord(
            id=str(uuid.uuid4()),
            session_id=session_id,
            email=email.strip().lower(),
            role=role,  # type: ignore[arg-type]
            content=content,
            route=route,
            article_slugs=article_slugs or [],
            model=model,
            input_tokens=max(0, input_tokens),
            output_tokens=max(0, output_tokens),
            latency_ms=max(0, latency_ms),
            created_at=_utc_now_iso(),
        )
        self._messages.append(rec)
        return rec

    def upsert_open_ticket(
        self,
        *,
        session_id: str,
        email: str,
        summary: str,
        problem: str,
        attempted_solutions: str,
        priority: str,
        escalation_type: str,
    ) -> TicketInfo:
        priority_rank = {"low": 1, "medium": 2, "high": 3, "urgent": 4}
        now = _utc_now_iso()
        existing_num = self._open_ticket_by_session.get(session_id)
        if existing_num and existing_num in self._tickets:
            existing = self._tickets[existing_num]
            new_priority = (
                priority
                if priority_rank.get(priority, 0) >= priority_rank.get(existing.priority, 0)
                else existing.priority
            )
            updated = TicketInfo(
                ticket_number=existing.ticket_number,
                session_id=session_id,
                email=existing.email,
                summary=summary,
                problem=problem,
                attempted_solutions=attempted_solutions,
                priority=new_priority,  # type: ignore[arg-type]
                status="open",
                escalation_type=escalation_type,  # type: ignore[arg-type]
                updated_existing=True,
                created_at=existing.created_at,
                updated_at=now,
            )
            self._tickets[existing_num] = updated
            return updated

        ticket_number = f"HD-{uuid.uuid4().hex[:8].upper()}"
        ticket = TicketInfo(
            ticket_number=ticket_number,
            session_id=session_id,
            email=email.strip().lower(),
            summary=summary,
            problem=problem,
            attempted_solutions=attempted_solutions,
            priority=priority,  # type: ignore[arg-type]
            status="open",
            escalation_type=escalation_type,  # type: ignore[arg-type]
            updated_existing=False,
            created_at=now,
            updated_at=now,
        )
        self._tickets[ticket_number] = ticket
        self._open_ticket_by_session[session_id] = ticket_number
        return ticket

    def get_open_ticket(self, session_id: str) -> Optional[TicketInfo]:
        num = self._open_ticket_by_session.get(session_id)
        if not num:
            return None
        return self._tickets.get(num)

    def list_tickets(self, session_id: Optional[str] = None) -> list[TicketInfo]:
        items = list(self._tickets.values())
        if session_id:
            items = [t for t in items if t.session_id == session_id]
        items.sort(key=lambda t: t.updated_at, reverse=True)
        return items

    def list_all_assistant_messages(self) -> list[MessageRecord]:
        return [m for m in self._messages if m.role == "assistant"]


class SupabaseRepositoryError(RuntimeError):
    """Raised when live Supabase PostgREST operations fail (never leaks secrets)."""


class SupabaseRepository(HelpDeskRepository):
    """
    Production repository backed by Supabase PostgreSQL + Full-Text Search RPC.
    Uses PostgREST directly via httpx so it works cleanly with both legacy JWT
    service_role keys and new sb_secret_* keys without namespace shadowing from
    the local supabase/ SQL directory.
    """

    mode = "supabase"

    def __init__(self, url: str, service_role_key: str, timeout_seconds: float = 15.0) -> None:
        import httpx

        self._httpx = httpx
        self._base_url = url.strip().rstrip("/")
        self._key = service_role_key.strip()
        self._timeout = timeout_seconds
        self._headers = {
            "apikey": self._key,
            "Authorization": f"Bearer {self._key}",
            "Content-Type": "application/json",
        }

    def _sanitize(self, text: str) -> str:
        cleaned = text.strip().replace("\r", " ").replace("\n", " ")
        if self._key:
            cleaned = cleaned.replace(self._key, "[REDACTED]")
        return cleaned[:260]

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, str]] = None,
        json_body: Optional[dict] = None,
        extra_headers: Optional[dict[str, str]] = None,
    ):
        headers = {**self._headers, **(extra_headers or {})}
        url = f"{self._base_url}{path}"
        try:
            with self._httpx.Client(timeout=self._timeout) as client:
                resp = client.request(method, url, params=params, json=json_body, headers=headers)
        except self._httpx.RequestError as exc:
            raise SupabaseRepositoryError(
                f"Supabase network error on {method} {path}: {exc.__class__.__name__}"
            ) from exc

        if resp.status_code >= 400:
            detail = self._sanitize(resp.text)
            raise SupabaseRepositoryError(
                f"Supabase HTTP {resp.status_code} on {method} {path}: {detail}"
            )
        return resp

    def list_articles(self) -> list[ArticleMatch]:
        resp = self._request(
            "GET",
            "/rest/v1/articles",
            params={
                "select": "slug,title,url,category,body",
                "is_active": "eq.true",
                "order": "slug.asc",
                "limit": "10",
            },
        )
        rows = resp.json() or []
        return [
            ArticleMatch(
                slug=row["slug"],
                title=row["title"],
                url=row["url"],
                category=row.get("category", "general"),
                body=row.get("body", ""),
                score=1.0,
            )
            for row in rows
        ]

    def search_articles(self, query: str, top_k: int = 3) -> list[ArticleMatch]:
        capped_k = max(1, min(top_k, 3))
        resp = self._request(
            "POST",
            "/rest/v1/rpc/search_articles_fts",
            json_body={"query_text": query, "match_count": capped_k},
        )
        rows = resp.json() or []
        return [
            ArticleMatch(
                slug=row["slug"],
                title=row["title"],
                url=row["url"],
                category=row.get("category", "general"),
                body=row.get("body", ""),
                score=float(row.get("score", 0.0)),
            )
            for row in rows[:capped_k]
        ]

    def get_customer_by_email(self, email: str) -> Optional[CustomerInfo]:
        clean_email = email.strip().lower()
        resp = self._request(
            "GET",
            "/rest/v1/customers",
            params={
                "select": "email,full_name,plan,billing_status,seats_limit,renewal_date",
                "email": f"ilike.{clean_email}",
                "limit": "1",
            },
        )
        rows = resp.json() or []
        if not rows:
            return None
        row = rows[0]
        return CustomerInfo(
            email=row["email"],
            full_name=row["full_name"],
            plan=row["plan"],
            billing_status=row["billing_status"],
            seats_limit=int(row["seats_limit"]),
            renewal_date=str(row["renewal_date"]) if row.get("renewal_date") else None,
        )

    def get_session_email(self, session_id: str) -> Optional[str]:
        resp = self._request(
            "GET",
            "/rest/v1/messages",
            params={
                "select": "email",
                "session_id": f"eq.{session_id}",
                "order": "created_at.asc",
                "limit": "1",
            },
        )
        rows = resp.json() or []
        if not rows:
            return None
        return str(rows[0]["email"]).lower()

    def get_recent_messages(self, session_id: str, limit: int = 10) -> list[MessageRecord]:
        capped = max(1, min(limit, 10))
        resp = self._request(
            "GET",
            "/rest/v1/messages",
            params={
                "select": "*",
                "session_id": f"eq.{session_id}",
                "order": "created_at.desc",
                "limit": str(capped),
            },
        )
        rows = list(reversed(resp.json() or []))
        return [
            MessageRecord(
                id=str(row["id"]),
                session_id=row["session_id"],
                email=row["email"],
                role=row["role"],
                content=row["content"],
                route=row.get("route"),
                article_slugs=row.get("article_slugs") or [],
                model=row.get("model"),
                input_tokens=int(row.get("input_tokens") or 0),
                output_tokens=int(row.get("output_tokens") or 0),
                latency_ms=int(row.get("latency_ms") or 0),
                created_at=str(row["created_at"]),
            )
            for row in rows
        ]

    def append_message(
        self,
        *,
        session_id: str,
        email: str,
        role: str,
        content: str,
        route: Optional[str] = None,
        article_slugs: Optional[list[str]] = None,
        model: Optional[str] = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        latency_ms: int = 0,
    ) -> MessageRecord:
        payload = {
            "session_id": session_id,
            "email": email.strip().lower(),
            "role": role,
            "content": content,
            "route": route,
            "article_slugs": article_slugs or [],
            "model": model,
            "input_tokens": max(0, input_tokens),
            "output_tokens": max(0, output_tokens),
            "latency_ms": max(0, latency_ms),
        }
        resp = self._request(
            "POST",
            "/rest/v1/messages",
            json_body=payload,
            extra_headers={"Prefer": "return=representation"},
        )
        row = (resp.json() or [payload])[0]
        return MessageRecord(
            id=str(row.get("id", uuid.uuid4())),
            session_id=row["session_id"],
            email=row["email"],
            role=row["role"],
            content=row["content"],
            route=row.get("route"),
            article_slugs=row.get("article_slugs") or [],
            model=row.get("model"),
            input_tokens=int(row.get("input_tokens") or 0),
            output_tokens=int(row.get("output_tokens") or 0),
            latency_ms=int(row.get("latency_ms") or 0),
            created_at=str(row.get("created_at", _utc_now_iso())),
        )

    def _update_open_ticket(
        self,
        existing: TicketInfo,
        *,
        summary: str,
        problem: str,
        attempted_solutions: str,
        priority: str,
        escalation_type: str,
    ) -> TicketInfo:
        priority_rank = {"low": 1, "medium": 2, "high": 3, "urgent": 4}
        new_priority = (
            priority
            if priority_rank.get(priority, 0) >= priority_rank.get(existing.priority, 0)
            else existing.priority
        )
        resp = self._request(
            "PATCH",
            "/rest/v1/tickets",
            params={"ticket_number": f"eq.{existing.ticket_number}"},
            json_body={
                "summary": summary,
                "problem": problem,
                "attempted_solutions": attempted_solutions,
                "priority": new_priority,
                "escalation_type": escalation_type,
            },
            extra_headers={"Prefer": "return=representation"},
        )
        row = (resp.json() or [{}])[0]
        return TicketInfo(
            ticket_number=existing.ticket_number,
            session_id=existing.session_id,
            email=existing.email,
            summary=row.get("summary", summary),
            problem=row.get("problem", problem),
            attempted_solutions=row.get("attempted_solutions", attempted_solutions),
            priority=row.get("priority", new_priority),
            status="open",
            escalation_type=row.get("escalation_type", escalation_type),
            updated_existing=True,
            created_at=str(row.get("created_at", existing.created_at)),
            updated_at=str(row.get("updated_at", _utc_now_iso())),
        )

    def upsert_open_ticket(
        self,
        *,
        session_id: str,
        email: str,
        summary: str,
        problem: str,
        attempted_solutions: str,
        priority: str,
        escalation_type: str,
    ) -> TicketInfo:
        existing = self.get_open_ticket(session_id)
        if existing:
            return self._update_open_ticket(
                existing,
                summary=summary,
                problem=problem,
                attempted_solutions=attempted_solutions,
                priority=priority,
                escalation_type=escalation_type,
            )

        payload = {
            "session_id": session_id,
            "email": email.strip().lower(),
            "summary": summary,
            "problem": problem,
            "attempted_solutions": attempted_solutions,
            "priority": priority,
            "status": "open",
            "escalation_type": escalation_type,
        }
        try:
            resp = self._request(
                "POST",
                "/rest/v1/tickets",
                json_body=payload,
                extra_headers={"Prefer": "return=representation"},
            )
        except SupabaseRepositoryError as exc:
            # Handle race condition against idx_tickets_one_open_per_session (HTTP 409 / PG 23505)
            if "409" in str(exc) or "23505" in str(exc):
                raced = self.get_open_ticket(session_id)
                if raced:
                    return self._update_open_ticket(
                        raced,
                        summary=summary,
                        problem=problem,
                        attempted_solutions=attempted_solutions,
                        priority=priority,
                        escalation_type=escalation_type,
                    )
            raise

        row = (resp.json() or [payload])[0]
        return TicketInfo(
            ticket_number=str(row["ticket_number"]),
            session_id=row["session_id"],
            email=row["email"],
            summary=row["summary"],
            problem=row.get("problem", problem),
            attempted_solutions=row.get("attempted_solutions", attempted_solutions),
            priority=row["priority"],
            status=row["status"],
            escalation_type=row["escalation_type"],
            updated_existing=False,
            created_at=str(row.get("created_at", _utc_now_iso())),
            updated_at=str(row.get("updated_at", _utc_now_iso())),
        )

    def get_open_ticket(self, session_id: str) -> Optional[TicketInfo]:
        resp = self._request(
            "GET",
            "/rest/v1/tickets",
            params={
                "select": "*",
                "session_id": f"eq.{session_id}",
                "status": "eq.open",
                "limit": "1",
            },
        )
        rows = resp.json() or []
        if not rows:
            return None
        row = rows[0]
        return TicketInfo(
            ticket_number=row["ticket_number"],
            session_id=row["session_id"],
            email=row["email"],
            summary=row["summary"],
            problem=row.get("problem", ""),
            attempted_solutions=row.get("attempted_solutions", ""),
            priority=row["priority"],
            status=row["status"],
            escalation_type=row["escalation_type"],
            updated_existing=False,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def list_tickets(self, session_id: Optional[str] = None) -> list[TicketInfo]:
        params = {
            "select": "*",
            "order": "updated_at.desc",
            "limit": "50",
        }
        if session_id:
            params["session_id"] = f"eq.{session_id}"
        resp = self._request("GET", "/rest/v1/tickets", params=params)
        return [
            TicketInfo(
                ticket_number=row["ticket_number"],
                session_id=row["session_id"],
                email=row["email"],
                summary=row["summary"],
                problem=row.get("problem", ""),
                attempted_solutions=row.get("attempted_solutions", ""),
                priority=row["priority"],
                status=row["status"],
                escalation_type=row["escalation_type"],
                updated_existing=False,
                created_at=str(row["created_at"]),
                updated_at=str(row["updated_at"]),
            )
            for row in (resp.json() or [])
        ]

    def list_all_assistant_messages(self) -> list[MessageRecord]:
        resp = self._request(
            "GET",
            "/rest/v1/messages",
            params={
                "select": "*",
                "role": "eq.assistant",
                "order": "created_at.desc",
                "limit": "500",
            },
        )
        return [
            MessageRecord(
                id=str(row["id"]),
                session_id=row["session_id"],
                email=row["email"],
                role=row["role"],
                content=row["content"],
                route=row.get("route"),
                article_slugs=row.get("article_slugs") or [],
                model=row.get("model"),
                input_tokens=int(row.get("input_tokens") or 0),
                output_tokens=int(row.get("output_tokens") or 0),
                latency_ms=int(row.get("latency_ms") or 0),
                created_at=str(row["created_at"]),
            )
            for row in (resp.json() or [])
        ]


def build_repository(settings: Settings) -> HelpDeskRepository:
    if settings.has_supabase:
        return SupabaseRepository(
            url=settings.supabase_url,
            service_role_key=settings.supabase_service_role_key,
        )
    if settings.require_external_services or not settings.can_use_local_fallback:
        raise RuntimeError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required when "
            "REQUIRE_EXTERNAL_SERVICES=true or local fallback is disabled."
        )
    return LocalMemoryRepository()
