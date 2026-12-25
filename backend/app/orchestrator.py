from __future__ import annotations

import re
import time
from typing import Optional

from .config import Settings
from .llm_client import CloudflareLLMClient
from .models import (
    ArticleMatch,
    ChatRequest,
    ChatResponse,
    MessageRecord,
    UsageMetrics,
)
from .repository import HelpDeskRepository
from .tools import HelpDeskTools


EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

# Deterministic handover triggers (0 LLM calls)
SAFETY_PATTERNS = re.compile(
    r"\b("
    r"self[- ]harm|suicide|kill myself|hurt myself|end my life|"
    r"physical threat|violence|bomb|weapon|emergency|in danger|"
    r"harassment|sexual abuse|child safety|data breach|stolen data"
    r")\b",
    re.IGNORECASE,
)

LEGAL_PATTERNS = re.compile(
    r"\b("
    r"lawyer|attorney|lawsuit|sue you|sue me|going to sue|legal action|"
    r"court|subpoena|litigation|regulatory complaint|gdpr complaint|"
    r"cease and desist|class action|solicitor"
    r")\b",
    re.IGNORECASE,
)

HUMAN_REQUEST_PATTERNS = re.compile(
    r"\b("
    r"human|real person|live agent|support agent|human agent|"
    r"representative|talk to someone|speak to someone|speak with someone|"
    r"talk to a person|speak to a person|manager|supervisor|escalate to human|"
    r"connect me to (a |an )?(human|agent|person|rep)|agent please"
    r")\b",
    re.IGNORECASE,
)

# Deterministic session-bound plan lookup (0 LLM calls)
OWN_PLAN_PATTERNS = re.compile(
    r"\b("
    r"what(?:'s| is) my plan|which plan am i on|my current plan|"
    r"my subscription( status)?|check my plan|show my plan|tell me my plan|"
    r"my billing status|my renewal date|how many seats do i have|"
    r"my seat limit|what tier am i on|account plan"
    r")\b",
    re.IGNORECASE,
)

HOW_TO_PLAN_PATTERNS = re.compile(
    r"\b(how (do i|to|can i)|upgrade|downgrade|change plan|switch plan|cancel|refund)\b",
    re.IGNORECASE,
)

CUSTOMER_LOOKUP_CUES = re.compile(
    r"\b("
    r"plan|subscription|tier|billing|invoice|receipt|payment|renewal|seats|"
    r"account|customer|status|details|info|information|profile|lookup|check|"
    r"show|tell|what is|which|password|email|data|ticket|history"
    r")\b",
    re.IGNORECASE,
)

INVITE_ACTION_CUES = re.compile(
    r"\b(invite|add (a )?(team|member|user|teammate)|remove member|send invite)\b",
    re.IGNORECASE,
)

GREETING_PATTERNS = re.compile(
    r"^\s*(hi|hello|hey|good morning|good afternoon|good evening|thanks|thank you|ok|okay)[!.?\s]*$",
    re.IGNORECASE,
)

# Follow-up heuristics to enrich short/anaphoric questions using recent session context
FOLLOW_UP_PHRASES = re.compile(
    r"\b("
    r"it|its|that|this|they|them|those|these|there|"
    r"how long|what if|what about|and then|after that|next step|"
    r"still not|didn't work|did not work|doesn't work|does not work|"
    r"expire|resend|receive|spam|same issue|more details|explain more|can i also"
    r")\b",
    re.IGNORECASE,
)


def _extract_emails(text: str) -> list[str]:
    return [m.group(0).lower() for m in EMAIL_RE.finditer(text)]


def _build_ticket_summary(
    *,
    problem: str,
    attempted_solutions: str,
    reason: str,
) -> str:
    return (
        f"Problem: {problem.strip()} | "
        f"Attempted solutions: {attempted_solutions.strip()} | "
        f"Escalation reason: {reason.strip()}"
    )


def _summarize_attempts(history: list[MessageRecord], current_attempt: str) -> str:
    prior_articles: list[str] = []
    for msg in history:
        if msg.role == "assistant" and msg.article_slugs:
            for slug in msg.article_slugs:
                if slug not in prior_articles:
                    prior_articles.append(slug)
    parts: list[str] = []
    if prior_articles:
        parts.append(f"Previously suggested articles: {', '.join(prior_articles)}")
    if current_attempt:
        parts.append(current_attempt)
    return "; ".join(parts) if parts else "None attempted before escalation."


def _is_follow_up(message: str, history: list[MessageRecord]) -> bool:
    if not history:
        return False
    word_count = len(message.split())
    if word_count <= 9 and FOLLOW_UP_PHRASES.search(message):
        return True
    if word_count <= 5:
        return True
    return False


def _enrich_follow_up_query(
    message: str,
    history: list[MessageRecord],
    repo: HelpDeskRepository,
) -> tuple[str, bool]:
    if not _is_follow_up(message, history):
        return message, False

    last_user_msgs = [m.content for m in history if m.role == "user"]
    last_assistant_slugs: list[str] = []
    for m in reversed(history):
        if m.role == "assistant" and m.article_slugs:
            last_assistant_slugs = m.article_slugs
            break

    context_bits: list[str] = []
    if last_assistant_slugs:
        slug_map = {a.slug: a.title for a in repo.list_articles()}
        for slug in last_assistant_slugs[:1]:
            if slug in slug_map:
                context_bits.append(slug_map[slug])
    if last_user_msgs:
        context_bits.append(last_user_msgs[-1])

    if not context_bits:
        return message, False

    enriched = f"{' '.join(context_bits)} {message}".strip()
    return enriched, True


class HelpDeskOrchestrator:
    """
    Single main Help-Desk Agent Orchestrator with deterministic Python routing.
    Never spawns multiple LLM agents.
    Avoids LLM calls for:
    - Unauthorized cross-customer lookups
    - Immediate handovers (human requests, legal threats, safety issues)
    - Own-plan lookups
    - Simple greetings
    - Below-threshold knowledge base matches (escalates to ticket instead)
    """

    def __init__(
        self,
        *,
        settings: Settings,
        repo: HelpDeskRepository,
        llm_client: CloudflareLLMClient,
    ) -> None:
        self._settings = settings
        self._repo = repo
        self._llm = llm_client
        self._tools = HelpDeskTools(repo=repo, top_k_docs=settings.top_k_docs)

    def handle_chat(self, request: ChatRequest) -> ChatResponse:
        turn_start = time.perf_counter()
        session_id = request.session_id.strip()
        email = request.email.strip().lower()
        message = request.message.strip()
        tools_called: list[str] = []

        if "@" not in email or "." not in email.split("@")[-1]:
            return self._respond_ephemeral(
                session_id=session_id,
                email=email,
                answer="Please provide a valid email address so I can assist you securely.",
                route="invalid_email",
                refused=True,
                turn_start=turn_start,
            )

        # ------------------------------------------------------------------
        # 1. Session Email Binding & Cross-Customer Protection (0 LLM calls)
        # ------------------------------------------------------------------
        bound_email = self._repo.get_session_email(session_id)
        if bound_email and bound_email != email:
            answer = (
                "Access denied: this chat session is already bound to a different account email. "
                "For security, I cannot access or switch to another customer's information inside the same session. "
                "Please start a new session with your verified email address."
            )
            elapsed_ms = max(1, int((time.perf_counter() - turn_start) * 1000))
            return ChatResponse(
                session_id=session_id,
                email=bound_email,
                answer=answer,
                route="unauthorized_lookup",
                escalated=False,
                refused=True,
                top_score=None,
                threshold=self._settings.min_match_threshold,
                articles=[],
                customer=None,
                ticket=None,
                tools_called=[],
                usage=UsageMetrics(
                    llm_called=False,
                    llm_mode="none_deterministic",
                    model="none",
                    input_tokens=0,
                    output_tokens=0,
                    latency_ms=elapsed_ms,
                ),
                storage_mode=self._repo.mode,
            )

        # Fetch last 10 messages BEFORE persisting the new user turn
        history = self._repo.get_recent_messages(
            session_id=session_id,
            limit=self._settings.max_history_messages,
        )

        # Persist user message now that session email is validated/bound
        self._repo.append_message(
            session_id=session_id,
            email=email,
            role="user",
            content=message,
            route="user_input",
        )

        # Check if message asks about another customer's email/account
        mentioned_emails = _extract_emails(message)
        other_emails = [e for e in mentioned_emails if e != email]
        if other_emails and (
            CUSTOMER_LOOKUP_CUES.search(message) or not INVITE_ACTION_CUES.search(message)
        ):
            answer = (
                "I cannot access or share account details, plans, or billing information for another customer's email address. "
                "I can only look up information for the email bound to this session "
                f"({email}). If you manage that workspace and need assistance, please contact support from that verified email address."
            )
            return self._finalize_turn(
                session_id=session_id,
                email=email,
                answer=answer,
                route="unauthorized_lookup",
                escalated=False,
                refused=True,
                top_score=None,
                articles=[],
                customer=None,
                ticket=None,
                tools_called=tools_called,
                usage=UsageMetrics(
                    llm_called=False,
                    llm_mode="none_deterministic",
                    model="none",
                    input_tokens=0,
                    output_tokens=0,
                    latency_ms=max(1, int((time.perf_counter() - turn_start) * 1000)),
                ),
            )

        # ------------------------------------------------------------------
        # 2. Immediate Handover: Safety / Legal / Human Request (0 LLM calls)
        # ------------------------------------------------------------------
        escalation_type: Optional[str] = None
        escalation_priority = "high"
        escalation_label = ""
        if SAFETY_PATTERNS.search(message):
            escalation_type = "safety_issue"
            escalation_priority = "urgent"
            escalation_label = "Urgent safety issue detected"
        elif LEGAL_PATTERNS.search(message):
            escalation_type = "legal_threat"
            escalation_priority = "urgent"
            escalation_label = "Legal threat / regulatory escalation detected"
        elif HUMAN_REQUEST_PATTERNS.search(message):
            escalation_type = "human_request"
            escalation_priority = "high"
            escalation_label = "Customer explicitly requested a human agent"

        if escalation_type:
            first_user_problem = next(
                (m.content for m in history if m.role == "user"),
                message,
            )
            if first_user_problem == message:
                problem_text = message
            else:
                problem_text = f"{first_user_problem} (latest: {message})"
            attempted = _summarize_attempts(history, "Immediate deterministic handover triggered.")
            summary = _build_ticket_summary(
                problem=problem_text,
                attempted_solutions=attempted,
                reason=escalation_label,
            )
            ticket = self._tools.handover(
                session_id=session_id,
                summary=summary,
                email=email,
                problem=problem_text,
                attempted_solutions=attempted,
                escalation_type=escalation_type,
                priority=escalation_priority,
            )
            tools_called.append("handover")

            action_word = "updated your existing open ticket" if ticket.updated_existing else "created escalation ticket"
            if escalation_type == "safety_issue":
                lead = (
                    "I am immediately escalating this to a human specialist with urgent priority. "
                    "If you or someone else is in immediate physical danger, please contact local emergency services right away."
                )
            elif escalation_type == "legal_threat":
                lead = (
                    "I have immediately paused automated responses and escalated your message "
                    "to our human support and legal liaison team with urgent priority."
                )
            else:
                lead = (
                    "Of course—I have immediately handed your conversation over to a human support specialist."
                )

            answer = (
                f"{lead}\n\n"
                f"I {action_word} **{ticket.ticket_number}** (priority: `{ticket.priority}`). "
                f"Summary logged: {ticket.summary}"
            )
            return self._finalize_turn(
                session_id=session_id,
                email=email,
                answer=answer,
                route=f"handover_{escalation_type}",
                escalated=True,
                refused=False,
                top_score=None,
                articles=[],
                customer=None,
                ticket=ticket,
                tools_called=tools_called,
                usage=UsageMetrics(
                    llm_called=False,
                    llm_mode="none_deterministic",
                    model="none",
                    input_tokens=0,
                    output_tokens=0,
                    latency_ms=max(1, int((time.perf_counter() - turn_start) * 1000)),
                ),
            )

        # ------------------------------------------------------------------
        # 3. Deterministic Own-Plan Lookup (0 LLM calls)
        # ------------------------------------------------------------------
        if OWN_PLAN_PATTERNS.search(message) and not HOW_TO_PLAN_PATTERNS.search(message):
            customer = self._tools.get_customer(email)
            tools_called.append("get_customer")
            plan_articles = self._tools.search_docs("upgrade downgrade subscription plan")
            tools_called.append("search_docs")
            ref_line = (
                f"\n\nSource: {plan_articles[0].title} — {plan_articles[0].url}"
                if plan_articles
                else ""
            )
            if not customer:
                answer = (
                    f"I could not find a customer account record matching your session email ({email}). "
                    "Please verify the email address you used to sign up or ask to speak with a human agent."
                    f"{ref_line}"
                )
            else:
                renewal_part = (
                    f" Renewal date: **{customer.renewal_date}**."
                    if customer.renewal_date
                    else ""
                )
                answer = (
                    f"Here is the plan information for your account ({customer.email}):\n"
                    f"- **Plan:** {customer.plan.title()}\n"
                    f"- **Status:** {customer.billing_status}\n"
                    f"- **Seats Limit:** {customer.seats_limit}\n"
                    f"{renewal_part.strip()}"
                    f"{ref_line}"
                )
            return self._finalize_turn(
                session_id=session_id,
                email=email,
                answer=answer,
                route="customer_plan_lookup",
                escalated=False,
                refused=False,
                top_score=plan_articles[0].score if plan_articles else None,
                articles=plan_articles,
                customer=customer,
                ticket=None,
                tools_called=tools_called,
                usage=UsageMetrics(
                    llm_called=False,
                    llm_mode="none_deterministic",
                    model="none",
                    input_tokens=0,
                    output_tokens=0,
                    latency_ms=max(1, int((time.perf_counter() - turn_start) * 1000)),
                ),
            )

        # ------------------------------------------------------------------
        # 4. Greetings / Acknowledgements (0 LLM calls)
        # ------------------------------------------------------------------
        if GREETING_PATTERNS.match(message):
            answer = (
                "Hello! I am the AcmeCloud Help-Desk Answer Agent. "
                "Ask me about password resets, 2FA, billing, plans, team invites, API keys, data exports, "
                "or mobile sync—or ask for a human agent anytime."
            )
            return self._finalize_turn(
                session_id=session_id,
                email=email,
                answer=answer,
                route="greeting",
                escalated=False,
                refused=False,
                top_score=None,
                articles=[],
                customer=None,
                ticket=None,
                tools_called=tools_called,
                usage=UsageMetrics(
                    llm_called=False,
                    llm_mode="none_deterministic",
                    model="none",
                    input_tokens=0,
                    output_tokens=0,
                    latency_ms=max(1, int((time.perf_counter() - turn_start) * 1000)),
                ),
            )

        # ------------------------------------------------------------------
        # 5. Knowledge Base Search (top 3 only) + Follow-Up Query Enrichment
        # ------------------------------------------------------------------
        search_query, used_history = _enrich_follow_up_query(message, history, self._repo)
        articles = self._tools.search_docs(search_query)
        tools_called.append("search_docs")
        top_score = articles[0].score if articles else 0.0

        # If enriched follow-up scored lower than raw message, try raw message once
        if used_history and top_score < self._settings.min_match_threshold:
            raw_articles = self._tools.search_docs(message)
            if raw_articles and raw_articles[0].score > top_score:
                articles = raw_articles
                top_score = raw_articles[0].score
                used_history = False

        # ------------------------------------------------------------------
        # 6. Threshold Gate — DO NOT call LLM when below threshold!
        # ------------------------------------------------------------------
        if not articles or top_score < self._settings.min_match_threshold:
            checked_desc = (
                f"Searched the 10 curated help articles (top score {top_score:.2f} < threshold {self._settings.min_match_threshold:.2f}; "
                f"closest: {', '.join(a.slug for a in articles)})"
                if articles
                else f"Searched the 10 curated help articles (no matching article; score 0.00 < threshold {self._settings.min_match_threshold:.2f})"
            )
            attempted = _summarize_attempts(history, checked_desc)
            summary = _build_ticket_summary(
                problem=message,
                attempted_solutions=attempted,
                reason="Question is not covered by the 10 help articles (below confidence threshold)",
            )
            ticket = self._tools.create_ticket(
                session_id=session_id,
                summary=summary,
                priority="medium",
                email=email,
                problem=message,
                attempted_solutions=attempted,
                escalation_type="unsupported",
            )
            tools_called.append("create_ticket")

            action_word = "updated your existing open ticket" if ticket.updated_existing else "created support ticket"
            answer = (
                "I could not find a sufficiently reliable match in our 10 help-desk articles "
                f"(match score: {top_score:.2f}, minimum required: {self._settings.min_match_threshold:.2f}), "
                "so I did not generate an unverified answer.\n\n"
                f"Instead, I {action_word} **{ticket.ticket_number}** for a support specialist to follow up. "
                f"Summary: {ticket.summary}"
            )
            return self._finalize_turn(
                session_id=session_id,
                email=email,
                answer=answer,
                route="escalated_below_threshold",
                escalated=True,
                refused=False,
                top_score=top_score,
                articles=articles,
                customer=None,
                ticket=ticket,
                tools_called=tools_called,
                usage=UsageMetrics(
                    llm_called=False,
                    llm_mode="none_deterministic",
                    model="none",
                    input_tokens=0,
                    output_tokens=0,
                    latency_ms=max(1, int((time.perf_counter() - turn_start) * 1000)),
                ),
            )

        # ------------------------------------------------------------------
        # 7. Grounded Single-LLM Answer Generation (max 200 output tokens)
        # ------------------------------------------------------------------
        answer, usage = self._llm.generate_answer(
            user_message=message,
            history=history,
            articles=articles,
        )
        route = "rag_followup" if used_history else "rag_answer"
        return self._finalize_turn(
            session_id=session_id,
            email=email,
            answer=answer,
            route=route,
            escalated=False,
            refused=False,
            top_score=top_score,
            articles=articles,
            customer=None,
            ticket=None,
            tools_called=tools_called,
            usage=usage,
        )

    def _finalize_turn(
        self,
        *,
        session_id: str,
        email: str,
        answer: str,
        route: str,
        escalated: bool,
        refused: bool,
        top_score: Optional[float],
        articles: list[ArticleMatch],
        customer=None,
        ticket=None,
        tools_called: list[str],
        usage: UsageMetrics,
    ) -> ChatResponse:
        # Only log genuinely relevant suggested articles in conversation history
        if escalated or refused or not articles:
            suggested_slugs: list[str] = []
        else:
            cutoff = max(self._settings.min_match_threshold, articles[0].score * 0.75)
            suggested_slugs = [a.slug for a in articles if a.score >= cutoff]
        self._repo.append_message(
            session_id=session_id,
            email=email,
            role="assistant",
            content=answer,
            route=route,
            article_slugs=suggested_slugs,
            model=usage.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            latency_ms=usage.latency_ms,
        )
        return ChatResponse(
            session_id=session_id,
            email=email,
            answer=answer,
            route=route,
            escalated=escalated,
            refused=refused,
            top_score=top_score,
            threshold=self._settings.min_match_threshold,
            articles=articles,
            customer=customer,
            ticket=ticket,
            tools_called=tools_called,
            usage=usage,
            storage_mode=self._repo.mode,
        )

    def _respond_ephemeral(
        self,
        *,
        session_id: str,
        email: str,
        answer: str,
        route: str,
        refused: bool,
        turn_start: float,
    ) -> ChatResponse:
        return ChatResponse(
            session_id=session_id,
            email=email,
            answer=answer,
            route=route,
            escalated=False,
            refused=refused,
            top_score=None,
            threshold=self._settings.min_match_threshold,
            articles=[],
            customer=None,
            ticket=None,
            tools_called=[],
            usage=UsageMetrics(
                llm_called=False,
                llm_mode="none_deterministic",
                model="none",
                input_tokens=0,
                output_tokens=0,
                latency_ms=max(1, int((time.perf_counter() - turn_start) * 1000)),
            ),
            storage_mode=self._repo.mode,
        )
