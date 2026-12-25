-- Supabase PostgreSQL schema for Agentic AI Help-Desk Answer Agent
-- Tables: articles, customers, messages, tickets
-- Includes Full-Text Search (tsvector trigger + GIN), constraints,
-- partial unique index (one open ticket per session), search RPC function,
-- and Row Level Security (RLS).

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------------------------------------------------------------------------
-- 1. articles (10 curated help-desk articles)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.articles (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL DEFAULT 'general',
    body TEXT NOT NULL,
    keywords TEXT[] NOT NULL DEFAULT '{}',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    search_vector tsvector,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT articles_url_https_chk CHECK (url ~ '^https?://')
);

CREATE INDEX IF NOT EXISTS idx_articles_search_vector
    ON public.articles USING GIN (search_vector);

CREATE INDEX IF NOT EXISTS idx_articles_active
    ON public.articles (is_active)
    WHERE is_active = TRUE;

-- Maintain weighted tsvector via trigger (avoids PG 42P17 immutability error
-- because array_to_string() is STABLE, not IMMUTABLE).
CREATE OR REPLACE FUNCTION public.articles_update_search_vector()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.search_vector :=
        setweight(to_tsvector('english', coalesce(NEW.title, '')), 'A') ||
        setweight(to_tsvector('english', coalesce(array_to_string(NEW.keywords, ' '), '')), 'B') ||
        setweight(to_tsvector('english', coalesce(NEW.category, '')), 'C') ||
        setweight(to_tsvector('english', coalesce(NEW.body, '')), 'D');
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_articles_search_vector ON public.articles;
CREATE TRIGGER trg_articles_search_vector
    BEFORE INSERT OR UPDATE OF title, keywords, category, body
    ON public.articles
    FOR EACH ROW EXECUTE FUNCTION public.articles_update_search_vector();

-- ---------------------------------------------------------------------------
-- 2. customers
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email TEXT NOT NULL,
    full_name TEXT NOT NULL,
    plan TEXT NOT NULL,
    billing_status TEXT NOT NULL DEFAULT 'active',
    seats_limit INTEGER NOT NULL DEFAULT 1,
    renewal_date DATE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT customers_email_format_chk CHECK (position('@' IN email) > 1),
    CONSTRAINT customers_plan_chk CHECK (plan IN ('free', 'starter', 'pro', 'enterprise')),
    CONSTRAINT customers_billing_status_chk CHECK (billing_status IN ('active', 'past_due', 'trialing', 'canceled')),
    CONSTRAINT customers_seats_limit_chk CHECK (seats_limit > 0)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_customers_email_lower
    ON public.customers (lower(email));

-- ---------------------------------------------------------------------------
-- 3. messages (conversation history + token/latency/model telemetry)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id TEXT NOT NULL,
    email TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    route TEXT,
    article_slugs TEXT[] NOT NULL DEFAULT '{}',
    model TEXT,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT messages_role_chk CHECK (role IN ('user', 'assistant', 'system')),
    CONSTRAINT messages_input_tokens_chk CHECK (input_tokens >= 0),
    CONSTRAINT messages_output_tokens_chk CHECK (output_tokens >= 0),
    CONSTRAINT messages_latency_ms_chk CHECK (latency_ms >= 0)
);

CREATE INDEX IF NOT EXISTS idx_messages_session_created
    ON public.messages (session_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_messages_email_lower
    ON public.messages (lower(email));

-- ---------------------------------------------------------------------------
-- 4. tickets (at most ONE open ticket per session)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.tickets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ticket_number TEXT NOT NULL UNIQUE DEFAULT ('HD-' || upper(substring(replace(gen_random_uuid()::text, '-', '') FROM 1 FOR 8))),
    session_id TEXT NOT NULL,
    email TEXT NOT NULL,
    summary TEXT NOT NULL,
    problem TEXT NOT NULL DEFAULT '',
    attempted_solutions TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'medium',
    status TEXT NOT NULL DEFAULT 'open',
    escalation_type TEXT NOT NULL DEFAULT 'unsupported',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT tickets_priority_chk CHECK (priority IN ('low', 'medium', 'high', 'urgent')),
    CONSTRAINT tickets_status_chk CHECK (status IN ('open', 'pending', 'resolved', 'closed')),
    CONSTRAINT tickets_escalation_type_chk CHECK (
        escalation_type IN ('unsupported', 'human_request', 'legal_threat', 'safety_issue', 'low_confidence')
    )
);

-- Enforce strictly one open ticket per session at the database level
CREATE UNIQUE INDEX IF NOT EXISTS idx_tickets_one_open_per_session
    ON public.tickets (session_id)
    WHERE status = 'open';

CREATE INDEX IF NOT EXISTS idx_tickets_session_id
    ON public.tickets (session_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_tickets_status_priority
    ON public.tickets (status, priority);

-- ---------------------------------------------------------------------------
-- Full-Text Search RPC (used by FastAPI backend via PostgREST RPC)
-- Returns up to 3 matching active articles with normalized score in [0, 1].
-- Combines ts_rank_cd with query-term coverage so single coincidental words
-- on off-topic questions stay below MIN_MATCH_THRESHOLD (0.30).
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.search_articles_fts(
    query_text TEXT,
    match_count INTEGER DEFAULT 3
)
RETURNS TABLE (
    id UUID,
    slug TEXT,
    title TEXT,
    url TEXT,
    category TEXT,
    body TEXT,
    keywords TEXT[],
    score DOUBLE PRECISION
)
LANGUAGE sql
STABLE
SECURITY INVOKER
AS $$
    WITH tokens AS (
        SELECT DISTINCT tok
        FROM unnest(
            string_to_array(
                regexp_replace(lower(coalesce(trim(query_text), '')), '[^a-z0-9\s]+', ' ', 'g'),
                ' '
            )
        ) AS tok
        WHERE length(tok) >= 2
          AND tok NOT IN (
              'the', 'and', 'for', 'are', 'but', 'not', 'you', 'all', 'can', 'had',
              'her', 'was', 'one', 'our', 'out', 'has', 'how', 'what', 'when', 'where',
              'who', 'why', 'with', 'from', 'this', 'that', 'does', 'did', 'into',
              'your', 'about', 'have', 'will', 'would', 'could', 'should', 'please',
              'also', 'very', 'just', 'like', 'some', 'more', 'need', 'want', 'does',
              'take', 'long'
          )
        LIMIT 16
    ),
    cleaned AS (
        SELECT
            websearch_to_tsquery('english', coalesce(trim(query_text), '')) AS tsq_and,
            to_tsquery(
                'english',
                coalesce(
                    NULLIF((SELECT string_agg(tok, ' | ') FROM tokens), ''),
                    '__no_match__'
                )
            ) AS tsq_or,
            GREATEST((SELECT count(*) FROM tokens), 1)::DOUBLE PRECISION AS total_tokens
    ),
    scored AS (
        SELECT
            a.id,
            a.slug,
            a.title,
            a.url,
            a.category,
            a.body,
            a.keywords,
            (
                ts_rank_cd(a.search_vector, c.tsq_and, 32) * 0.65 +
                ts_rank_cd(a.search_vector, c.tsq_or, 32) * 0.35
            )::DOUBLE PRECISION AS raw_score,
            (
                SELECT count(*)::DOUBLE PRECISION
                FROM tokens t
                WHERE a.search_vector @@ plainto_tsquery('english', t.tok)
            ) / c.total_tokens AS coverage,
            (a.search_vector @@ c.tsq_and) AS exact_all_match
        FROM public.articles a
        CROSS JOIN cleaned c
        WHERE a.is_active = TRUE
          AND a.search_vector IS NOT NULL
          AND (a.search_vector @@ c.tsq_and OR a.search_vector @@ c.tsq_or)
    ),
    final_scores AS (
        SELECT
            s.*,
            CASE
                WHEN s.exact_all_match THEN
                    LEAST(1.0, GREATEST(0.65, (s.raw_score / NULLIF(s.raw_score + 0.12, 0)) * 0.8 + s.coverage * 0.35))
                WHEN s.coverage <= 0.25 THEN
                    LEAST(0.22, (s.raw_score / NULLIF(s.raw_score + 0.30, 0)) * 0.4 + s.coverage * 0.25)
                ELSE
                    LEAST(1.0, (s.raw_score / NULLIF(s.raw_score + 0.18, 0)) * 0.55 + s.coverage * 0.55)
            END AS norm_score
        FROM scored s
    )
    SELECT
        f.id,
        f.slug,
        f.title,
        f.url,
        f.category,
        f.body,
        f.keywords,
        round(f.norm_score::numeric, 4)::DOUBLE PRECISION AS score
    FROM final_scores f
    ORDER BY f.norm_score DESC, f.raw_score DESC
    LIMIT LEAST(GREATEST(match_count, 1), 3);
$$;

-- ---------------------------------------------------------------------------
-- Row Level Security (RLS)
-- Backend uses SUPABASE_SERVICE_ROLE_KEY / secret key (bypasses RLS).
-- Direct anon/authenticated access is strictly locked down (no writes).
-- ---------------------------------------------------------------------------
ALTER TABLE public.articles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.customers ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.tickets ENABLE ROW LEVEL SECURITY;

-- Articles: public read-only access for active help articles
DROP POLICY IF EXISTS articles_read_active ON public.articles;
CREATE POLICY articles_read_active
    ON public.articles
    FOR SELECT
    TO anon, authenticated
    USING (is_active = TRUE);

-- Customers: authenticated users may read ONLY their own row matching JWT email
DROP POLICY IF EXISTS customers_read_own ON public.customers;
CREATE POLICY customers_read_own
    ON public.customers
    FOR SELECT
    TO authenticated
    USING (lower(email) = lower(coalesce(auth.jwt() ->> 'email', '')));

-- Messages: authenticated users may read ONLY their own messages matching JWT email
DROP POLICY IF EXISTS messages_read_own ON public.messages;
CREATE POLICY messages_read_own
    ON public.messages
    FOR SELECT
    TO authenticated
    USING (lower(email) = lower(coalesce(auth.jwt() ->> 'email', '')));

-- Tickets: authenticated users may read ONLY their own tickets matching JWT email
DROP POLICY IF EXISTS tickets_read_own ON public.tickets;
CREATE POLICY tickets_read_own
    ON public.tickets
    FOR SELECT
    TO authenticated
    USING (lower(email) = lower(coalesce(auth.jwt() ->> 'email', '')));

-- Explicitly revoke write privileges from anon/authenticated roles
REVOKE INSERT, UPDATE, DELETE ON public.articles FROM anon, authenticated;
REVOKE INSERT, UPDATE, DELETE ON public.customers FROM anon, authenticated;
REVOKE INSERT, UPDATE, DELETE ON public.messages FROM anon, authenticated;
REVOKE INSERT, UPDATE, DELETE ON public.tickets FROM anon, authenticated;
REVOKE SELECT ON public.customers, public.messages, public.tickets FROM anon;

GRANT SELECT ON public.articles TO anon, authenticated;
GRANT SELECT ON public.customers, public.messages, public.tickets TO authenticated;
GRANT ALL ON public.articles, public.customers, public.messages, public.tickets TO service_role;
GRANT EXECUTE ON FUNCTION public.search_articles_fts(TEXT, INTEGER) TO service_role;

-- Explicit updated_at maintenance trigger
CREATE OR REPLACE FUNCTION public.set_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_articles_updated_at ON public.articles;
CREATE TRIGGER trg_articles_updated_at
    BEFORE UPDATE ON public.articles
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

DROP TRIGGER IF EXISTS trg_customers_updated_at ON public.customers;
CREATE TRIGGER trg_customers_updated_at
    BEFORE UPDATE ON public.customers
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

DROP TRIGGER IF EXISTS trg_tickets_updated_at ON public.tickets;
CREATE TRIGGER trg_tickets_updated_at
    BEFORE UPDATE ON public.tickets
    FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();
