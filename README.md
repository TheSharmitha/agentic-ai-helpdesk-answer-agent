# Agentic AI Help-Desk Answer Agent

A production-minded MVP for a single-orchestrator help-desk answer agent built with **FastAPI**, **Supabase PostgreSQL (Full-Text Search)**, **Cloudflare Workers AI (`@cf/zai-org/glm-4.7-flash`)**, and **React (Vite)**.

## Key Features

- **Single Orchestrator + Deterministic Python Routing** — Avoids unnecessary LLM calls; never uses multi-agent LLM chains.
- **4 Controlled Tools**:
  1. `search_docs(query)` — Searches **only** the 10 curated help articles, capped at top 3 results.
  2. `get_customer(email)` — Retrieves account plan details strictly for the session-bound email.
  3. `create_ticket(session_id, summary, priority)` — Creates or updates the **single open ticket** per session with problem + attempted solutions.
  4. `handover(session_id, summary)` — Immediately escalates human requests, legal threats, or safety issues with 0 LLM calls.
- **Strict Grounding & Threshold Gate** — Answers strictly from retrieved articles, always includes article title and link, and **refuses to invoke the LLM** when match score < `MIN_MATCH_THRESHOLD`.
- **Session Memory & Follow-Up Handling** — Keeps the last 10 messages per session and resolves short/anaphoric follow-ups using recent conversation history.
- **Security & Privacy** — Session email binding prevents cross-customer lookups and email hijacking; Row Level Security (RLS) protects all 4 Supabase tables; all secret keys live in environment variables.
- **Cost & Latency Telemetry** — Caps generation at `MAX_OUTPUT_TOKENS=200`, tracks `input_tokens`, `output_tokens`, `latency_ms`, `neurons`, errors, and `model` per turn, and exposes live aggregates at `GET /metrics`.

> **Note on Help Articles:** No external article file was present in the workspace when initialized, so 10 realistic AcmeCloud SaaS help-desk articles are seeded in `supabase/seed.sql` and mirrored in `backend/app/seed_data.py`. Replace those 10 entries with your production help-desk articles as needed.

## Project Structure

```text
├── backend/app/
│   ├── config.py          # Environment config & cost-control limits
│   ├── main.py            # FastAPI endpoints (/chat, /health, /metrics, /articles, /sessions, /tickets)
│   ├── models.py          # Pydantic request/response & telemetry schemas
│   ├── llm_client.py      # Cloudflare Workers AI client (@cf/zai-org/glm-4.7-flash) + gated dev fallback
│   ├── orchestrator.py    # Single deterministic agent orchestrator
│   ├── repository.py      # Supabase PostgREST RPC repo (httpx) + local in-memory repo
│   ├── seed_data.py       # Canonical 10 help articles & 3 sample customers
│   └── tools.py           # search_docs, get_customer, create_ticket, handover
├── frontend/              # React (Vite) chat UI & live telemetry sidebar
├── supabase/
│   ├── schema.sql         # Tables, indexes, constraints, partial unique index, FTS RPC, RLS
│   └── seed.sql           # 10 help articles + 3 sample customers
├── tests/
│   └── test_helpdesk.py   # Pytest suite covering all 5 evaluation scenarios + bonus checks
├── scripts/
│   └── run_evaluation.py  # Generates formatted evaluation logs
├── logs/
│   ├── evaluation_results.log
│   └── evaluation_results.json
├── requirements.txt
├── .env.example
└── ARCHITECTURE.md
```

## Quick Start

### 1. Environment Variables

Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

- **Full production mode:** Fill in `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `CLOUDFLARE_ACCOUNT_ID`, and `CLOUDFLARE_API_TOKEN`, and set:
  - `APP_ENV=production`
  - `REQUIRE_EXTERNAL_SERVICES=true`
  - `ALLOW_LOCAL_FALLBACK=false`
  - `CLOUDFLARE_AI_TIMEOUT_SECONDS=45`
  - `CLOUDFLARE_AI_ENABLE_THINKING=false`
- **Local demo/test mode:** Only when intentionally running offline without credentials, set `APP_ENV=development`, `REQUIRE_EXTERNAL_SERVICES=false`, and `ALLOW_LOCAL_FALLBACK=true`. Local fallback is **never** used silently when Cloudflare or Supabase credentials are configured or when `REQUIRE_EXTERNAL_SERVICES=true`.

Key Cloudflare & safety variables:
- `CLOUDFLARE_AI_TIMEOUT_SECONDS=45` — HTTP timeout in seconds for Workers AI inference requests (raised from `20s` to handle `glm-4.7-flash` cold-start/queue latency spikes).
- `CLOUDFLARE_AI_ENABLE_THINKING=false` — Sends `chat_template_kwargs: {"enable_thinking": false}` so `@cf/zai-org/glm-4.7-flash` returns concise final answers instead of exhausting `MAX_OUTPUT_TOKENS` on internal reasoning tokens.
- `ALLOW_LOCAL_FALLBACK` — Explicitly controls whether the local extractive fallback and in-memory repository are allowed in `development` when external credentials are omitted (`false` recommended in production).

### 2. Supabase Database Setup

In the Supabase SQL Editor, run:
1. `supabase/schema.sql`
2. `supabase/seed.sql`

### 3. Run the FastAPI Backend

```bash
pip install -r requirements.txt
python -m uvicorn backend.app.main:app --port 8000
```

*(Using `python -m uvicorn` works reliably on Windows even when `uvicorn.exe` is not on `PATH`. Add `--reload` during local development.)*

Verify health: `GET http://localhost:8000/health`

### 4. Run the React Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. In local development, Vite proxies `/api/*` to `http://127.0.0.1:8000`.

**Production frontend builds:** Vite's `/api` dev proxy does **not** run in production (`npm run build`). Set `VITE_API_BASE_URL` to your deployed backend HTTPS URL (without a trailing slash) before building so requests hit the live FastAPI service directly, and add the deployed frontend origin to `CORS_ORIGINS` on the backend.

### 5. Run Evaluation Tests & Generate Logs

```bash
python -m pytest tests/test_helpdesk.py -v
python scripts/run_evaluation.py
```

Logs are written to:
- `logs/evaluation_results.log`
- `logs/evaluation_results.json`

## API Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/chat` | Accepts `{ session_id, email, message }`; returns answer, route, tools, articles, ticket, and token/latency telemetry |
| `GET` | `/health` | Returns storage mode, LLM mode, active model, threshold/token limits, and LLM error count |
| `GET` | `/metrics` | Aggregated LLM avoidance rate, token usage, neurons (in-process), avg latency, route counts, error counts, and open ticket count |
| `GET` | `/articles` | Lists the 10 curated help articles |
| `GET` | `/sessions/{session_id}` | Returns bound email, last 10 messages, and active open ticket |
| `GET` | `/tickets` | Lists tickets (optionally filtered by `?session_id=...`) |

## Sample Test Accounts

| Email | Plan | Status | Seats |
| --- | --- | --- | --- |
| `alice@example.com` | Pro | active | 25 |
| `bob@example.com` | Starter | active | 5 |
| `carol@example.com` | Enterprise | active | 250 |

## Verification Status

Verified live against **Supabase PostgreSQL (`SupabaseRepository`)** and **Cloudflare Workers AI (`@cf/zai-org/glm-4.7-flash`)** with `REQUIRE_EXTERNAL_SERVICES=true`, `ALLOW_LOCAL_FALLBACK=false`, `CLOUDFLARE_AI_ENABLE_THINKING=false`, and `CLOUDFLARE_AI_TIMEOUT_SECONDS=45`:

- **Unit tests (`python -m pytest tests/test_helpdesk.py -v`):** **7/7 passed** (uses isolated offline test fixture).
- **Live 5-scenario evaluation (`scripts/run_evaluation.py`, [evaluation_results.log](logs/evaluation_results.log)):** **PASS (5/5 scenarios)**
  - `storage_mode`: `"supabase"` (4 tables verified, `search_articles_fts` top-3 cap verified, last-10 message cap verified, PG `23505` one-open-ticket constraint verified, unauthenticated PostgREST returned `HTTP 401` on all 4 tables).
  - `llm_mode`: `"cloudflare_workers_ai"` (`@cf/zai-org/glm-4.7-flash`, `llm_errors=0`).
  - Password reset (`rag_answer`), follow-up (`rag_followup`), unsupported escalation (`escalated_below_threshold`, single open ticket reused), unauthorized cross-customer lookup & hijack refusal (`unauthorized_lookup`), and immediate human handover (`handover_human_request`) all passed.
  - Note on turn count: 10 scenario turns correspond to 9 persisted assistant rows in `/metrics` because session-hijack denials return an ephemeral response without polluting the bound session's history (`55.6%` LLM avoidance rate on the eval run).
- **Live Vite-proxy integration test (`/api/health`, `/api/articles`, `/api/chat`, `/api/sessions`, `/api/tickets`, `/api/metrics`):** All passed with `HTTP 200 OK` and `0` errors; password-reset retest after raising the timeout to `45s` returned `HTTP 200` (`2004 ms` Cloudflare inference latency, `530 in / 79 out`).
- **Remaining pre-deployment checklist:** Set `APP_ENV=production`, configure production `CORS_ORIGINS` and `VITE_API_BASE_URL`, initialize Git (`git init`) and confirm `git check-ignore .env`, and optionally test authenticated user-JWT RLS policies and automated browser click-through.
