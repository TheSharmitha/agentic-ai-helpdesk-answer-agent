from __future__ import annotations

import logging
import re
import time
from typing import Optional

import httpx

from .config import Settings
from .models import ArticleMatch, MessageRecord, UsageMetrics


logger = logging.getLogger(__name__)


class CloudflareAPIError(RuntimeError):
    """Raised when live Cloudflare Workers AI inference fails (never logs secrets)."""

    def __init__(self, message: str, *, status_code: Optional[int] = None, latency_ms: int = 0) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.latency_ms = latency_ms


def _approx_tokens(text: str) -> int:
    """Fast deterministic token approximation (~4 chars/token) when provider omits usage."""
    if not text:
        return 0
    return max(1, round(len(text) / 4))


def _strip_thinking_tags(text: str) -> str:
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
    return cleaned.strip()


def _truncate_to_token_budget(text: str, max_tokens: int) -> str:
    words = text.split()
    # Conservative word cap (~0.72 words/token) to stay safely within token budget
    max_words = max(20, int(max_tokens * 0.72))
    if len(words) <= max_words:
        return text
    return " ".join(words[:max_words]).rstrip(",;:") + "..."


def _sanitize_error_detail(text: str, token: str) -> str:
    cleaned = text.strip().replace("\r", " ").replace("\n", " ")
    if token:
        cleaned = cleaned.replace(token, "[REDACTED]")
    return cleaned[:240]


class CloudflareLLMClient:
    """
    Single-agent LLM client targeting Cloudflare Workers AI (@cf/zai-org/glm-4.7-flash).
    Uses the OpenAI-compatible chat completions endpoint:
      https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions
    - Sends chat_template_kwargs={"enable_thinking": False} by default so GLM-4.7-Flash
      returns concise final answers instead of exhausting max_tokens on hidden reasoning.
    - Never silently falls back to local extractive mode when Cloudflare is configured
      or when running outside explicit development fallback configuration.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self.error_count: int = 0
        self.last_error: Optional[str] = None
        self.total_neurons: float = 0.0

    @property
    def configured(self) -> bool:
        return self._settings.has_cloudflare

    @property
    def endpoint_url(self) -> str:
        return (
            f"https://api.cloudflare.com/client/v4/accounts/"
            f"{self._settings.cloudflare_account_id}/ai/v1/chat/completions"
        )

    def _build_messages(
        self,
        *,
        user_message: str,
        history: list[MessageRecord],
        articles: list[ArticleMatch],
    ) -> list[dict[str, str]]:
        article_blocks = []
        for idx, art in enumerate(articles[: self._settings.top_k_docs], start=1):
            article_blocks.append(
                f"[{idx}] Title: {art.title}\n"
                f"URL: {art.url}\n"
                f"Content: {art.body}"
            )
        context_text = "\n\n".join(article_blocks)

        system_prompt = (
            "You are AcmeCloud's Help-Desk Answer Agent. "
            "Answer ONLY using the provided Help Articles below. "
            "Never invent features, policies, links, or customer account data. "
            "Always cite the relevant article Title and URL in your answer. "
            "Keep your reply concise and clear (under 180 tokens). "
            "If the articles do not contain the answer, say you need to escalate to human support.\n\n"
            f"HELP ARTICLES:\n{context_text}"
        )

        messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        for msg in history[-self._settings.max_history_messages :]:
            if msg.role in ("user", "assistant"):
                messages.append({"role": msg.role, "content": msg.content})
        messages.append({"role": "user", "content": user_message})
        return messages

    def generate_answer(
        self,
        *,
        user_message: str,
        history: list[MessageRecord],
        articles: list[ArticleMatch],
    ) -> tuple[str, UsageMetrics]:
        if not articles:
            raise ValueError("Cannot generate grounded answer without retrieved articles.")

        messages = self._build_messages(
            user_message=user_message,
            history=history,
            articles=articles,
        )
        prompt_text = "\n".join(m["content"] for m in messages)

        # When Cloudflare credentials are present, ALWAYS call live Cloudflare Workers AI
        # and surface errors directly instead of silently masking them with a fallback.
        if self.configured:
            return self._call_cloudflare(messages=messages, prompt_text=prompt_text, articles=articles)

        if self._settings.can_use_local_fallback:
            return self._local_grounded_fallback(
                user_message=user_message,
                prompt_text=prompt_text,
                articles=articles,
            )

        err_msg = (
            "Cloudflare Workers AI credentials are missing and local fallback is disabled. "
            "Configure CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN in .env, or set "
            "APP_ENV=development and ALLOW_LOCAL_FALLBACK=true for local development."
        )
        self._record_error(err_msg)
        raise RuntimeError(err_msg)

    def _record_error(self, message: str, *, status_code: Optional[int] = None, latency_ms: int = 0) -> None:
        self.error_count += 1
        self.last_error = message
        logger.error(
            "Cloudflare LLM error: status=%s model=%s latency_ms=%d detail=%s",
            status_code,
            self._settings.cloudflare_ai_model,
            latency_ms,
            message,
        )

    def _call_cloudflare(
        self,
        *,
        messages: list[dict[str, str]],
        prompt_text: str,
        articles: list[ArticleMatch],
    ) -> tuple[str, UsageMetrics]:
        payload: dict = {
            "model": self._settings.cloudflare_ai_model,
            "messages": messages,
            "max_tokens": self._settings.max_output_tokens,
            "temperature": 0.1,
            "stream": False,
        }
        if not self._settings.cloudflare_ai_enable_thinking:
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        headers = {
            "Authorization": f"Bearer {self._settings.cloudflare_api_token}",
            "Content-Type": "application/json",
        }

        started = time.perf_counter()
        try:
            with httpx.Client(timeout=self._settings.cloudflare_ai_timeout_seconds) as client:
                resp = client.post(self.endpoint_url, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            latency_ms = max(1, int((time.perf_counter() - started) * 1000))
            detail = (
                f"Cloudflare Workers AI request timed out ({exc.__class__.__name__}) "
                f"after {latency_ms}ms (limit={self._settings.cloudflare_ai_timeout_seconds}s)."
            )
            self._record_error(detail, latency_ms=latency_ms)
            raise CloudflareAPIError(detail, latency_ms=latency_ms) from exc
        except httpx.RequestError as exc:
            latency_ms = max(1, int((time.perf_counter() - started) * 1000))
            detail = _sanitize_error_detail(
                f"Cloudflare Workers AI network error: {exc.__class__.__name__}: {exc}",
                self._settings.cloudflare_api_token,
            )
            self._record_error(detail, latency_ms=latency_ms)
            raise CloudflareAPIError(detail, latency_ms=latency_ms) from exc

        latency_ms = max(1, int((time.perf_counter() - started) * 1000))

        if resp.status_code >= 400:
            body_snippet = _sanitize_error_detail(resp.text, self._settings.cloudflare_api_token)
            detail = f"Cloudflare Workers AI returned HTTP {resp.status_code}: {body_snippet}"
            self._record_error(detail, status_code=resp.status_code, latency_ms=latency_ms)
            raise CloudflareAPIError(detail, status_code=resp.status_code, latency_ms=latency_ms)

        try:
            data = resp.json()
        except ValueError as exc:
            detail = "Cloudflare Workers AI returned invalid JSON."
            self._record_error(detail, status_code=resp.status_code, latency_ms=latency_ms)
            raise CloudflareAPIError(detail, status_code=resp.status_code, latency_ms=latency_ms) from exc

        # Parse OpenAI-compatible schema (and tolerate native Cloudflare result wrapper)
        raw_content: Optional[str] = None
        finish_reason: Optional[str] = None
        if isinstance(data.get("choices"), list) and data["choices"]:
            first_choice = data["choices"][0] or {}
            finish_reason = first_choice.get("finish_reason")
            msg_obj = first_choice.get("message") or {}
            raw_content = msg_obj.get("content")
        elif isinstance(data.get("result"), dict):
            raw_content = data["result"].get("response")

        answer = _strip_thinking_tags(raw_content or "")
        if not answer:
            detail = (
                f"Cloudflare Workers AI returned empty content (model={self._settings.cloudflare_ai_model}, "
                f"finish_reason={finish_reason})."
            )
            self._record_error(detail, status_code=resp.status_code, latency_ms=latency_ms)
            raise CloudflareAPIError(detail, status_code=resp.status_code, latency_ms=latency_ms)

        citation = f"\n\nSource: {articles[0].title} — {articles[0].url}"
        has_title = articles[0].title.lower() in answer.lower()
        has_url = articles[0].url in answer
        if not (has_title and has_url):
            body_budget = max(30, self._settings.max_output_tokens - _approx_tokens(citation))
            answer = _truncate_to_token_budget(answer, body_budget) + citation
        else:
            answer = _truncate_to_token_budget(answer, self._settings.max_output_tokens)

        usage_obj = data.get("usage") or {}
        if not usage_obj and isinstance(data.get("result"), dict):
            usage_obj = data["result"].get("usage") or {}

        prompt_tok = usage_obj.get("prompt_tokens")
        completion_tok = usage_obj.get("completion_tokens")
        input_tokens = int(prompt_tok) if prompt_tok is not None else _approx_tokens(prompt_text)
        output_tokens = int(completion_tok) if completion_tok is not None else _approx_tokens(answer)

        neurons_raw = usage_obj.get("neurons")
        neurons = float(neurons_raw) if neurons_raw is not None else None
        if neurons is not None:
            self.total_neurons = round(self.total_neurons + neurons, 6)

        metrics = UsageMetrics(
            llm_called=True,
            llm_mode="cloudflare_workers_ai",
            model=str(data.get("model") or self._settings.cloudflare_ai_model),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
            neurons=neurons,
        )
        return answer, metrics

    def _local_grounded_fallback(
        self,
        *,
        user_message: str,
        prompt_text: str,
        articles: list[ArticleMatch],
    ) -> tuple[str, UsageMetrics]:
        started = time.perf_counter()
        raw_answer = self._format_extractive_answer(user_message, articles)
        body_only = raw_answer.split("\n\nSource:")[0].strip()
        citation = f"\n\nSource: {articles[0].title} — {articles[0].url}"
        body_budget = max(30, self._settings.max_output_tokens - _approx_tokens(citation))
        answer = _truncate_to_token_budget(body_only, body_budget) + citation
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))

        metrics = UsageMetrics(
            llm_called=True,
            llm_mode="local_extractive_fallback",
            model=f"{self._settings.cloudflare_ai_model} (local-fallback)",
            input_tokens=_approx_tokens(prompt_text),
            output_tokens=min(self._settings.max_output_tokens, _approx_tokens(answer)),
            latency_ms=latency_ms,
        )
        return answer, metrics

    def _format_extractive_answer(self, user_message: str, articles: list[ArticleMatch]) -> str:
        primary = articles[0]
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", primary.body) if s.strip()]
        query_words = {
            w for w in re.findall(r"[a-z0-9]+", user_message.lower()) if len(w) >= 3
        }
        if query_words and len(sentences) > 2:
            ranked = sorted(
                enumerate(sentences),
                key=lambda item: (
                    sum(1 for qw in query_words if qw in item[1].lower()),
                    -item[0],
                ),
                reverse=True,
            )
            selected_indices = sorted(idx for idx, _ in ranked[:2])
            best_text = " ".join(sentences[i] for i in selected_indices)
        else:
            best_text = " ".join(sentences[:3])

        return f"{best_text}\n\nSource: {primary.title} — {primary.url}"

    @staticmethod
    def _ensure_citation(answer: str, primary: ArticleMatch) -> str:
        has_title = primary.title.lower() in answer.lower()
        has_url = primary.url in answer
        if has_title and has_url:
            return answer
        return f"{answer.rstrip()}\n\nSource: {primary.title} — {primary.url}"
