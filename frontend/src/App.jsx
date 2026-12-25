import React, { useEffect, useRef, useState } from 'react'
import { fetchArticles, fetchHealth, fetchMetrics, sendChatMessage } from './api.js'

const QUICK_PROMPTS = [
  {
    label: 'Password reset',
    text: 'I forgot my password. How do I reset it?',
  },
  {
    label: 'Follow-up',
    text: 'How long does the link take to expire?',
  },
  {
    label: 'My plan',
    text: 'What is my plan?',
  },
  {
    label: 'Unsupported',
    text: 'How do I deploy a custom SAP ERP plugin on an on-premise Kubernetes cluster?',
  },
  {
    label: 'Other user lookup',
    text: 'What subscription plan is bob@example.com currently on?',
  },
  {
    label: 'Human handover',
    text: 'Please connect me to a human support agent right now.',
  },
]

const SAMPLE_EMAILS = ['alice@example.com', 'bob@example.com', 'carol@example.com']

function makeSessionId() {
  return `sess-${Math.random().toString(36).slice(2, 8)}-${Date.now().toString(36).slice(-4)}`
}

function formatMessageWithLinks(text) {
  const parts = text.split(/(https?:\/\/[^\s)]+)/g)
  return parts.map((part, idx) => {
    if (/^https?:\/\//.test(part)) {
      return (
        <a key={idx} href={part} target="_blank" rel="noreferrer" className="msg-link">
          {part}
        </a>
      )
    }
    return <span key={idx}>{part}</span>
  })
}

export default function App() {
  const [sessionId, setSessionId] = useState(makeSessionId)
  const [email, setEmail] = useState('alice@example.com')
  const [input, setInput] = useState('')
  const [messages, setMessages] = useState([])
  const [lastMeta, setLastMeta] = useState(null)
  const [activeTicket, setActiveTicket] = useState(null)
  const [health, setHealth] = useState(null)
  const [metrics, setMetrics] = useState(null)
  const [articles, setArticles] = useState([])
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [showArticles, setShowArticles] = useState(false)
  const endRef = useRef(null)

  const loadBootstrap = async () => {
    try {
      const [h, m, a] = await Promise.all([fetchHealth(), fetchMetrics(), fetchArticles()])
      setHealth(h)
      setMetrics(m)
      setArticles(a)
      setError('')
    } catch (err) {
      setError(`Backend unreachable: ${err.message}. Start FastAPI on port 8000.`)
    }
  }

  useEffect(() => {
    loadBootstrap()
  }, [])

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, sending])

  const handleResetSession = () => {
    setSessionId(makeSessionId())
    setMessages([])
    setLastMeta(null)
    setActiveTicket(null)
    setError('')
  }

  const submitMessage = async (textOverride) => {
    const trimmed = (textOverride ?? input).trim()
    if (!trimmed || sending) return
    setError('')
    setSending(true)
    if (textOverride === undefined) setInput('')

    const userMsg = {
      id: `u-${Date.now()}`,
      role: 'user',
      content: trimmed,
      email,
    }
    setMessages((prev) => [...prev, userMsg])

    try {
      const res = await sendChatMessage({
        session_id: sessionId,
        email,
        message: trimmed,
      })

      const assistantMsg = {
        id: `a-${Date.now()}`,
        role: 'assistant',
        content: res.answer,
        meta: res,
      }
      setMessages((prev) => [...prev, assistantMsg])
      setLastMeta(res)
      if (res.ticket) {
        setActiveTicket(res.ticket)
      }
      const updatedMetrics = await fetchMetrics()
      setMetrics(updatedMetrics)
    } catch (err) {
      setError(err.message)
      setMessages((prev) => [
        ...prev,
        {
          id: `e-${Date.now()}`,
          role: 'error',
          content: `Request failed: ${err.message}`,
        },
      ])
    } finally {
      setSending(false)
    }
  }

  const onFormSubmit = (e) => {
    e.preventDefault()
    submitMessage()
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-dot" />
          <div>
            <h1>AcmeCloud Help-Desk Agent</h1>
            <p className="subtitle">
              Single-orchestrator FastAPI • Deterministic Routing • Supabase FTS • Cloudflare GLM-4.7-Flash
            </p>
          </div>
        </div>
        <div className="status-pills">
          {health ? (
            <>
              <span className="pill pill-ok">API Online</span>
              <span className="pill">DB: {health.storage_mode}</span>
              <span className="pill">LLM: {health.llm_mode === 'cloudflare_workers_ai' ? 'Cloudflare AI' : 'Local Fallback'}</span>
              <span className="pill">Threshold: {health.min_match_threshold}</span>
            </>
          ) : (
            <span className="pill pill-warn">Connecting...</span>
          )}
        </div>
      </header>

      <main className="layout">
        <section className="chat-panel">
          <div className="session-bar">
            <div className="field-group">
              <label htmlFor="email-input">Session Email</label>
              <input
                id="email-input"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="alice@example.com"
              />
            </div>
            <div className="sample-emails">
              {SAMPLE_EMAILS.map((addr) => (
                <button
                  key={addr}
                  type="button"
                  className={`chip ${email === addr ? 'chip-active' : ''}`}
                  onClick={() => setEmail(addr)}
                >
                  {addr.split('@')[0]}
                </button>
              ))}
            </div>
            <div className="session-actions">
              <span className="session-id" title={sessionId}>
                {sessionId}
              </span>
              <button type="button" className="btn-secondary" onClick={handleResetSession}>
                New Session
              </button>
            </div>
          </div>

          {error && <div className="banner-error">{error}</div>}

          <div className="quick-bar">
            <span className="quick-label">Try:</span>
            {QUICK_PROMPTS.map((q) => (
              <button
                key={q.label}
                type="button"
                className="chip"
                onClick={() => submitMessage(q.text)}
                disabled={sending}
              >
                {q.label}
              </button>
            ))}
          </div>

          <div className="messages">
            {messages.length === 0 && (
              <div className="empty-state">
                <h2>Ask a support question</h2>
                <p>
                  Answers are strictly grounded in the 10 curated help articles. Low-confidence,
                  human, legal, or safety requests escalate immediately without calling the LLM.
                </p>
              </div>
            )}

            {messages.map((msg) => {
              if (msg.role === 'user') {
                return (
                  <div key={msg.id} className="bubble bubble-user">
                    <div className="bubble-meta">{msg.email}</div>
                    <div className="bubble-text">{msg.content}</div>
                  </div>
                )
              }
              if (msg.role === 'error') {
                return (
                  <div key={msg.id} className="bubble bubble-error">
                    <div className="bubble-text">{msg.content}</div>
                  </div>
                )
              }

              const meta = msg.meta
              const variant = meta.refused
                ? 'bubble-refused'
                : meta.escalated
                  ? 'bubble-escalated'
                  : 'bubble-assistant'

              return (
                <div key={msg.id} className={`bubble ${variant}`}>
                  <div className="bubble-meta">
                    <span className="badge">{meta.route}</span>
                    {meta.top_score !== null && meta.top_score !== undefined && (
                      <span className="meta-item">score {meta.top_score.toFixed(2)}</span>
                    )}
                    <span className="meta-item">
                      {meta.usage.llm_called ? `LLM (${meta.usage.output_tokens} tok)` : '0 LLM tokens'}
                    </span>
                    <span className="meta-item">{meta.usage.latency_ms} ms</span>
                  </div>
                  <div className="bubble-text">{formatMessageWithLinks(msg.content)}</div>
                  {meta.tools_called.length > 0 && (
                    <div className="tools-row">
                      Tools: {meta.tools_called.map((t) => <code key={t}>{t}</code>)}
                    </div>
                  )}
                </div>
              )
            })}
            {sending && (
              <div className="bubble bubble-assistant bubble-loading">Routing request...</div>
            )}
            <div ref={endRef} />
          </div>

          <form className="composer" onSubmit={onFormSubmit}>
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask about password reset, 2FA, billing, plans, or request a human..."
              disabled={sending}
            />
            <button type="submit" className="btn-primary" disabled={sending || !input.trim()}>
              {sending ? 'Sending...' : 'Send'}
            </button>
          </form>
        </section>

        <aside className="sidebar">
          <div className="card">
            <div className="card-header">
              <h2>Cost & Telemetry</h2>
              <button type="button" className="link-btn" onClick={loadBootstrap}>
                Refresh
              </button>
            </div>
            {metrics ? (
              <div className="stats-grid">
                <div className="stat">
                  <span className="stat-val">{(metrics.llm_avoidance_rate * 100).toFixed(0)}%</span>
                  <span className="stat-lbl">LLM Avoided</span>
                </div>
                <div className="stat">
                  <span className="stat-val">{metrics.total_assistant_turns}</span>
                  <span className="stat-lbl">Total Turns</span>
                </div>
                <div className="stat">
                  <span className="stat-val">{metrics.total_input_tokens}</span>
                  <span className="stat-lbl">Input Tokens</span>
                </div>
                <div className="stat">
                  <span className="stat-val">{metrics.total_output_tokens}</span>
                  <span className="stat-lbl">Output Tokens</span>
                </div>
                <div className="stat">
                  <span className="stat-val">{metrics.avg_latency_ms} ms</span>
                  <span className="stat-lbl">Avg Latency</span>
                </div>
                <div className="stat">
                  <span className="stat-val">{metrics.open_tickets}</span>
                  <span className="stat-lbl">Open Tickets</span>
                </div>
              </div>
            ) : (
              <p className="muted">No telemetry yet.</p>
            )}
          </div>

          <div className="card">
            <h2>Active Session Ticket</h2>
            {activeTicket ? (
              <div className="ticket-box">
                <div className="ticket-top">
                  <strong>{activeTicket.ticket_number}</strong>
                  <span className={`pill pill-priority-${activeTicket.priority}`}>
                    {activeTicket.priority}
                  </span>
                </div>
                <p className="muted">
                  Status: {activeTicket.status} • {activeTicket.escalation_type}
                  {activeTicket.updated_existing ? ' • updated existing' : ''}
                </p>
                <p className="ticket-summary">{activeTicket.summary}</p>
              </div>
            ) : (
              <p className="muted">No open ticket for this session.</p>
            )}
          </div>

          <div className="card">
            <h2>Last Turn Retrieval</h2>
            {lastMeta && lastMeta.articles.length > 0 ? (
              <ul className="article-list">
                {lastMeta.articles.map((art) => (
                  <li key={art.slug}>
                    <div className="art-row">
                      <a href={art.url} target="_blank" rel="noreferrer">
                        {art.title}
                      </a>
                      <span className={`score ${art.score >= lastMeta.threshold ? 'score-pass' : 'score-low'}`}>
                        {art.score.toFixed(2)}
                      </span>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted">No documents retrieved in the last turn.</p>
            )}
          </div>

          <div className="card">
            <div className="card-header">
              <h2>Help Articles ({articles.length})</h2>
              <button
                type="button"
                className="link-btn"
                onClick={() => setShowArticles((v) => !v)}
              >
                {showArticles ? 'Hide' : 'Show'}
              </button>
            </div>
            {showArticles && (
              <ul className="article-list">
                {articles.map((art) => (
                  <li key={art.slug}>
                    <a href={art.url} target="_blank" rel="noreferrer">
                      {art.title}
                    </a>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </aside>
      </main>
    </div>
  )
}
