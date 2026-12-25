const API_BASE = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')

async function handleResponse(res) {
  const text = await res.text()
  let data = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = { detail: text }
  }
  if (!res.ok) {
    const message = (data && data.detail) || `HTTP ${res.status}`
    throw new Error(message)
  }
  return data
}

export async function fetchHealth() {
  return handleResponse(await fetch(`${API_BASE}/health`))
}

export async function fetchMetrics() {
  return handleResponse(await fetch(`${API_BASE}/metrics`))
}

export async function fetchArticles() {
  return handleResponse(await fetch(`${API_BASE}/articles`))
}

export async function sendChatMessage({ session_id, email, message }) {
  return handleResponse(
    await fetch(`${API_BASE}/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id, email, message }),
    }),
  )
}
