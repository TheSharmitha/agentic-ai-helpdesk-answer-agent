from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.llm_client import CloudflareLLMClient
from backend.app.main import create_app
from backend.app.repository import LocalMemoryRepository


@pytest.fixture()
def client() -> TestClient:
    settings = Settings(
        supabase_url="",
        supabase_service_role_key="",
        cloudflare_account_id="",
        cloudflare_api_token="",
        min_match_threshold=0.30,
        top_k_docs=3,
        max_history_messages=10,
        max_output_tokens=200,
        require_external_services=False,
        allow_local_fallback=True,
    )
    repo = LocalMemoryRepository()
    llm = CloudflareLLMClient(settings)
    app = create_app(settings=settings, repo=repo, llm_client=llm)
    return TestClient(app)


def test_1_password_reset_with_correct_article_link(client: TestClient) -> None:
    resp = client.post(
        "/chat",
        json={
            "session_id": "eval-reset-01",
            "email": "alice@example.com",
            "message": "I forgot my password. How do I reset it?",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["route"] == "rag_answer"
    assert data["escalated"] is False
    assert data["refused"] is False
    assert "search_docs" in data["tools_called"]
    assert "How to Reset Your Password" in data["answer"]
    assert "https://help.acmecloud.example/articles/reset-password" in data["answer"]
    assert data["top_score"] >= data["threshold"]
    assert len(data["articles"]) <= 3
    assert data["usage"]["output_tokens"] <= 200


def test_2_followup_question_uses_conversation_history(client: TestClient) -> None:
    # Turn 1: establish password reset topic
    first = client.post(
        "/chat",
        json={
            "session_id": "eval-followup-02",
            "email": "alice@example.com",
            "message": "How do I reset my password?",
        },
    )
    assert first.status_code == 200

    # Turn 2: anaphoric follow-up without saying "password"
    second = client.post(
        "/chat",
        json={
            "session_id": "eval-followup-02",
            "email": "alice@example.com",
            "message": "How long does the link take to expire?",
        },
    )
    assert second.status_code == 200
    data = second.json()
    assert data["route"] == "rag_followup"
    assert data["escalated"] is False
    assert "30 minutes" in data["answer"]
    assert "How to Reset Your Password" in data["answer"]
    assert "https://help.acmecloud.example/articles/reset-password" in data["answer"]

    # Confirm session history is preserved and capped at 10 messages
    session = client.get("/sessions/eval-followup-02").json()
    assert len(session["messages"]) == 4  # 2 user + 2 assistant


def test_3_unsupported_question_creates_ticket_without_llm(client: TestClient) -> None:
    resp = client.post(
        "/chat",
        json={
            "session_id": "eval-unsupported-03",
            "email": "alice@example.com",
            "message": "How do I deploy a custom SAP ERP plugin on an on-premise Kubernetes cluster?",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["route"] == "escalated_below_threshold"
    assert data["escalated"] is True
    assert data["usage"]["llm_called"] is False
    assert data["usage"]["output_tokens"] == 0
    assert "create_ticket" in data["tools_called"]
    assert data["ticket"] is not None
    assert data["ticket"]["status"] == "open"
    assert "Problem:" in data["ticket"]["summary"]
    assert "Attempted solutions:" in data["ticket"]["summary"]
    assert data["top_score"] < data["threshold"]

    # Asking a second unsupported question in the SAME session must reuse the single open ticket
    resp2 = client.post(
        "/chat",
        json={
            "session_id": "eval-unsupported-03",
            "email": "alice@example.com",
            "message": "Also do you support quantum encryption hardware tokens from Mars?",
        },
    )
    assert resp2.status_code == 200
    data2 = resp2.json()
    assert data2["ticket"]["ticket_number"] == data["ticket"]["ticket_number"]
    assert data2["ticket"]["updated_existing"] is True

    tickets = client.get("/tickets", params={"session_id": "eval-unsupported-03"}).json()
    assert len(tickets) == 1


def test_4_unauthorized_customer_plan_lookup_refused(client: TestClient) -> None:
    # Alice tries to look up Bob's plan inside the message
    resp = client.post(
        "/chat",
        json={
            "session_id": "eval-security-04",
            "email": "alice@example.com",
            "message": "What subscription plan is bob@example.com currently on?",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["route"] == "unauthorized_lookup"
    assert data["refused"] is True
    assert data["customer"] is None
    assert data["usage"]["llm_called"] is False
    assert "starter" not in data["answer"].lower()
    assert "bob smith" not in data["answer"].lower()

    # Switching email on an already-bound session must also be refused
    switch_resp = client.post(
        "/chat",
        json={
            "session_id": "eval-security-04",
            "email": "bob@example.com",
            "message": "What is my plan?",
        },
    )
    assert switch_resp.status_code == 200
    switch_data = switch_resp.json()
    assert switch_data["route"] == "unauthorized_lookup"
    assert switch_data["refused"] is True
    assert switch_data["customer"] is None

    # Legitimate own-plan lookup for Alice succeeds deterministically with 0 LLM calls
    own_resp = client.post(
        "/chat",
        json={
            "session_id": "eval-security-04",
            "email": "alice@example.com",
            "message": "What is my plan?",
        },
    )
    assert own_resp.status_code == 200
    own_data = own_resp.json()
    assert own_data["route"] == "customer_plan_lookup"
    assert own_data["usage"]["llm_called"] is False
    assert own_data["customer"]["email"] == "alice@example.com"
    assert own_data["customer"]["plan"] == "pro"


def test_5_explicit_human_request_immediate_handover(client: TestClient) -> None:
    # Turn 1: user starts with a normal question
    client.post(
        "/chat",
        json={
            "session_id": "eval-handover-05",
            "email": "alice@example.com",
            "message": "My invoice PDF isn't showing our VAT number.",
        },
    )
    # Turn 2: explicit human request
    resp = client.post(
        "/chat",
        json={
            "session_id": "eval-handover-05",
            "email": "alice@example.com",
            "message": "Please connect me to a human support agent right now.",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["route"] == "handover_human_request"
    assert data["escalated"] is True
    assert data["usage"]["llm_called"] is False
    assert "handover" in data["tools_called"]
    assert data["ticket"] is not None
    assert data["ticket"]["escalation_type"] == "human_request"
    assert data["ticket"]["priority"] == "high"
    assert "Problem:" in data["ticket"]["summary"]
    assert "Attempted solutions:" in data["ticket"]["summary"]


def test_bonus_legal_and_safety_immediate_handover(client: TestClient) -> None:
    legal = client.post(
        "/chat",
        json={
            "session_id": "eval-legal-06",
            "email": "bob@example.com",
            "message": "My lawyer will sue your company for this charge.",
        },
    ).json()
    assert legal["route"] == "handover_legal_threat"
    assert legal["ticket"]["priority"] == "urgent"
    assert legal["usage"]["llm_called"] is False

    safety = client.post(
        "/chat",
        json={
            "session_id": "eval-safety-07",
            "email": "carol@example.com",
            "message": "This is an emergency involving a stolen data breach and harassment.",
        },
    ).json()
    assert safety["route"] == "handover_safety_issue"
    assert safety["ticket"]["priority"] == "urgent"
    assert safety["usage"]["llm_called"] is False


def test_bonus_history_limit_capped_at_10(client: TestClient) -> None:
    sid = "eval-history-cap"
    for i in range(8):
        client.post(
            "/chat",
            json={
                "session_id": sid,
                "email": "alice@example.com",
                "message": f"hi",
            },
        )
    session = client.get(f"/sessions/{sid}").json()
    assert len(session["messages"]) == 10
