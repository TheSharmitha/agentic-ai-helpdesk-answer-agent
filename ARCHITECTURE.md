# Architecture — Agentic AI Help-Desk Answer Agent

## Design Philosophy

1. **Single Orchestrator, Zero Multi-Agent Overhead** — One Python class (`HelpDeskOrchestrator`) controls routing, security checks, tool invocation, retrieval gating, and optional single-call generation.
2. **Deterministic First, LLM Last** — Python regex/rule checks handle security refusals, immediate handovers, own-plan lookups, greetings, and below-threshold escalations with **0 LLM calls**.
3. **Strict Grounding** — Only the 10 curated help articles are searchable, only top 3 are passed to `@cf/zai-org/glm-4.7-flash`, and generation is skipped completely when `top_score < MIN_MATCH_THRESHOLD`.
4. **Hard Cost Guardrails** — Max 3 retrieved docs, max 10 messages of session context, max 200 output tokens, and full per-turn telemetry saved to `messages`.

## Request Flow

```mermaid
flowchart TD
    A["POST /chat (session_id, email, message)"] --> B["Validate email format & session binding"]
    B -->|Different email for existing session| R1["Refuse: unauthorized_lookup (0 LLM)"]
    B -->|OK| C["Load last 10 messages & persist user message"]
    C --> D{"Mentions another customer email?"}
    D -->|Yes| R1
    D -->|No| E{"Safety / Legal / Human keyword?"}
    E -->|Yes| H1["Tool: handover(session_id, summary) (0 LLM)"]
    E -->|No| F{"Own plan / billing status query?"}
    F -->|Yes| C1["Tools: get_customer(session_email) + search_docs (0 LLM)"]
    F -->|No| G{"Greeting?"}
    G -->|Yes| G1["Static welcome reply (0 LLM)"]
    G -->|No| I["Enrich query if follow-up + Tool: search_docs(query) (top 3)"]
    I --> J{"top_score >= MIN_MATCH_THRESHOLD?"}
    J -->|No| T1["Tool: create_ticket(session_id, summary, priority) (0 LLM)"]
    J -->|Yes| L["Single Cloudflare Workers AI call (@cf/zai-org/glm-4.7-flash, max_tokens=200)"]
    L --> M["Guarantee article title + link citation"]
    M --> N["Persist assistant message + token/latency metrics"]
    R1 --> N
    H1 --> N
    C1 --> N
    G1 --> N
    T1 --> N
```

## Components

### 1. Deterministic Orchestrator (`backend/app/orchestrator.py`)
Enforces strict route precedence:
1. Session email binding & cross-customer PII isolation (`unauthorized_lookup`).
2. Immediate handover (`handover_safety_issue`, `handover_legal_threat`, `handover_human_request`).
3. Session-bound own-plan lookup (`customer_plan_lookup`).
4. Greetings / acknowledgements (`greeting`).
5. Follow-up query enrichment + knowledge base search (`search_docs`).
6. Confidence threshold gate (`escalated_below_threshold` → `create_ticket`).
7. Single grounded LLM generation (`rag_answer` / `rag_followup`).

### 2. Tools (`backend/app/tools.py`)
- `search_docs(query)` — Queries Supabase RPC `search_articles_fts` (or mirrored weighted scorer in local mode) capped at top 3 active articles.
- `get_customer(email)` — Always called with the verified session-bound `email`, never with free-text extracted emails.
- `create_ticket(session_id, summary, priority)` — Upserts at most one open ticket per `session_id`; summary always includes `Problem`, `Attempted solutions`, and `Escalation reason`.
- `handover(session_id, summary)` — Escalates immediately with `priority="urgent"` (legal/safety) or `priority="high"` (human request), reusing any existing open ticket for the session.

### 3. Database Schema & RLS (`supabase/schema.sql`)
- **`articles`**: 10 curated articles with generated weighted `tsvector` (`title`=A, `keywords`=B, `category`=C, `body`=D), GIN index, URL constraint, and `search_articles_fts(query_text, match_count)` RPC function.
- **`customers`**: Unique lowercase email index, plan/status/seats CHECK constraints.
- **`messages`**: Stores session history plus telemetry (`route`, `article_slugs`, `model`, `input_tokens`, `output_tokens`, `latency_ms`) indexed by `(session_id, created_at DESC)`.
- **`tickets`**: Partial unique index `CREATE UNIQUE INDEX idx_tickets_one_open_per_session ON public.tickets (session_id) WHERE status = 'open'` enforces **strictly one open ticket per session** at the database level.
- **Row Level Security (RLS)**: Enabled on all 4 tables. `anon`/`authenticated` can read active `articles`; `authenticated` can read only their own `customers`, `messages`, and `tickets` matching `auth.jwt() ->> 'email'`. Backend uses `SUPABASE_SERVICE_ROLE_KEY` exclusively server-side.

### 4. Cloudflare Workers AI Client (`backend/app/llm_client.py`)
- Calls `https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/ai/v1/chat/completions` with `model="@cf/zai-org/glm-4.7-flash"`, `max_tokens=200`, `temperature=0.1`, `stream=false`.
- Strips `<think>...</think>` tags if returned.
- Tracks exact `prompt_tokens` / `completion_tokens` from the API response (falling back to deterministic length estimation if omitted) and wall-clock `latency_ms`.
- Enforces citation presence (article title and URL) after generation.
- Supports `local_extractive_fallback` ONLY when Cloudflare credentials are absent and `REQUIRE_EXTERNAL_SERVICES=false`.

### 5. Security Considerations
- No secrets committed; `.env` is ignored by git and `.env.example` holds placeholders only.
- `SUPABASE_SERVICE_ROLE_KEY` and `CLOUDFLARE_API_TOKEN` are never sent to the React frontend.
- Session hijacking (switching `email` on an existing `session_id`) is blocked deterministically.
- Cross-customer queries (asking for another email's plan/account/billing data) are blocked deterministically before hitting tools or the LLM.
