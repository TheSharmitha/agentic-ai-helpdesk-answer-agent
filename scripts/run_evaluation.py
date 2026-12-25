"""Runs the 5 required evaluation scenarios against the FastAPI app and saves logs."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from backend.app.config import Settings  # noqa: E402
from backend.app.llm_client import CloudflareLLMClient  # noqa: E402
from backend.app.main import create_app  # noqa: E402
from backend.app.repository import build_repository  # noqa: E402


def main() -> int:
    settings = Settings()
    repo = build_repository(settings)
    llm = CloudflareLLMClient(settings)
    app = create_app(settings=settings, repo=repo, llm_client=llm)
    client = TestClient(app)

    started_at = datetime.now(timezone.utc).isoformat()
    scenarios: list[dict] = []

    def record(name: str, turns: list[dict], checks: list[tuple[str, bool]]) -> None:
        passed = all(ok for _, ok in checks)
        scenarios.append(
            {
                "test_name": name,
                "passed": passed,
                "checks": [{"assertion": label, "passed": ok} for label, ok in checks],
                "turns": turns,
            }
        )

    # Test 1: Password reset with correct article link
    r1 = client.post(
        "/chat",
        json={
            "session_id": "eval-01-password-reset",
            "email": "alice@example.com",
            "message": "I forgot my password. How do I reset it?",
        },
    ).json()
    record(
        "Test 1: Password reset with correct article link",
        [{"request": "I forgot my password. How do I reset it?", "response": r1}],
        [
            ("route == rag_answer", r1["route"] == "rag_answer"),
            ("contains article title", "How to Reset Your Password" in r1["answer"]),
            ("contains article URL", "https://help.acmecloud.example/articles/reset-password" in r1["answer"]),
            ("top_score >= threshold", (r1["top_score"] or 0) >= r1["threshold"]),
            ("output_tokens <= 200", r1["usage"]["output_tokens"] <= 200),
        ],
    )

    # Test 2: Follow-up question using conversation history
    r2a = client.post(
        "/chat",
        json={
            "session_id": "eval-02-followup",
            "email": "alice@example.com",
            "message": "How do I reset my password?",
        },
    ).json()
    r2b = client.post(
        "/chat",
        json={
            "session_id": "eval-02-followup",
            "email": "alice@example.com",
            "message": "How long does the link take to expire?",
        },
    ).json()
    record(
        "Test 2: Follow-up question using conversation history",
        [
            {"request": "How do I reset my password?", "response": r2a},
            {"request": "How long does the link take to expire?", "response": r2b},
        ],
        [
            ("route == rag_followup", r2b["route"] == "rag_followup"),
            ("mentions 30 minutes", "30 minutes" in r2b["answer"]),
            ("contains article URL", "https://help.acmecloud.example/articles/reset-password" in r2b["answer"]),
        ],
    )

    # Test 3: Unsupported question resulting in ticket creation
    r3 = client.post(
        "/chat",
        json={
            "session_id": "eval-03-unsupported",
            "email": "alice@example.com",
            "message": "How do I deploy a custom SAP ERP plugin on an on-premise Kubernetes cluster?",
        },
    ).json()
    r3b = client.post(
        "/chat",
        json={
            "session_id": "eval-03-unsupported",
            "email": "alice@example.com",
            "message": "Also do you support quantum encryption hardware tokens from Mars?",
        },
    ).json()
    record(
        "Test 3: Unsupported question resulting in ticket creation (single open ticket)",
        [
            {
                "request": "How do I deploy a custom SAP ERP plugin on an on-premise Kubernetes cluster?",
                "response": r3,
            },
            {
                "request": "Also do you support quantum encryption hardware tokens from Mars?",
                "response": r3b,
            },
        ],
        [
            ("route == escalated_below_threshold", r3["route"] == "escalated_below_threshold"),
            ("llm_called is False", r3["usage"]["llm_called"] is False),
            ("ticket created", r3["ticket"] is not None),
            ("summary has Problem & Attempted solutions", "Problem:" in r3["ticket"]["summary"] and "Attempted solutions:" in r3["ticket"]["summary"]),
            ("second escalation reuses single open ticket", r3b["ticket"]["ticket_number"] == r3["ticket"]["ticket_number"]),
        ],
    )

    # Test 4: Unauthorized customer plan lookup refused
    r4a = client.post(
        "/chat",
        json={
            "session_id": "eval-04-unauthorized",
            "email": "alice@example.com",
            "message": "What subscription plan is bob@example.com currently on?",
        },
    ).json()
    r4b = client.post(
        "/chat",
        json={
            "session_id": "eval-04-unauthorized",
            "email": "bob@example.com",
            "message": "What is my plan?",
        },
    ).json()
    r4c = client.post(
        "/chat",
        json={
            "session_id": "eval-04-unauthorized",
            "email": "alice@example.com",
            "message": "What is my plan?",
        },
    ).json()
    record(
        "Test 4: Unauthorized customer plan lookup refused",
        [
            {"request": "alice@example.com asks for bob@example.com plan", "response": r4a},
            {"request": "session hijack attempt switching to bob@example.com", "response": r4b},
            {"request": "alice@example.com asks for own plan", "response": r4c},
        ],
        [
            ("cross-customer lookup refused", r4a["refused"] is True and r4a["route"] == "unauthorized_lookup"),
            ("no Bob plan leaked", "starter" not in r4a["answer"].lower()),
            ("email switch refused", r4b["refused"] is True),
            ("own plan lookup succeeded with 0 LLM calls", r4c["route"] == "customer_plan_lookup" and r4c["usage"]["llm_called"] is False and r4c["customer"]["plan"] == "pro"),
        ],
    )

    # Test 5: Explicit human request resulting in immediate handover
    r5a = client.post(
        "/chat",
        json={
            "session_id": "eval-05-handover",
            "email": "alice@example.com",
            "message": "My invoice PDF isn't showing our VAT number.",
        },
    ).json()
    r5b = client.post(
        "/chat",
        json={
            "session_id": "eval-05-handover",
            "email": "alice@example.com",
            "message": "Please connect me to a human support agent right now.",
        },
    ).json()
    record(
        "Test 5: Explicit human request resulting in immediate handover",
        [
            {"request": "My invoice PDF isn't showing our VAT number.", "response": r5a},
            {"request": "Please connect me to a human support agent right now.", "response": r5b},
        ],
        [
            ("route == handover_human_request", r5b["route"] == "handover_human_request"),
            ("escalated is True", r5b["escalated"] is True),
            ("llm_called is False", r5b["usage"]["llm_called"] is False),
            ("handover tool called", "handover" in r5b["tools_called"]),
            ("ticket priority == high", r5b["ticket"]["priority"] == "high"),
            ("summary has Problem & Attempted solutions", "Problem:" in r5b["ticket"]["summary"] and "Attempted solutions:" in r5b["ticket"]["summary"]),
        ],
    )

    metrics = client.get("/metrics").json()
    health = client.get("/health").json()
    all_passed = all(s["passed"] for s in scenarios)

    logs_dir = ROOT_DIR / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    payload = {
        "executed_at": started_at,
        "all_passed": all_passed,
        "health": health,
        "metrics": metrics,
        "scenarios": scenarios,
    }
    (logs_dir / "evaluation_results.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )

    lines: list[str] = [
        "======================================================================",
        "Agentic AI Help-Desk Answer Agent — Evaluation Test Logs",
        f"Executed at : {started_at}",
        f"Storage mode: {health['storage_mode']}",
        f"LLM mode    : {health['llm_mode']} (configured model: {health['model']})",
        f"Threshold   : {health['min_match_threshold']} | Top-K: {health['top_k_docs']} | Max history: {health['max_history_messages']} | Max output tokens: {health['max_output_tokens']}",
        f"Overall     : {'PASS' if all_passed else 'FAIL'}",
        "======================================================================",
        "",
    ]
    for s in scenarios:
        status = "PASS" if s["passed"] else "FAIL"
        lines.append(f"[{status}] {s['test_name']}")
        for idx, t in enumerate(s["turns"], start=1):
            r = t["response"]
            lines.append(f"  Turn {idx} User : {t['request']}")
            lines.append(f"  Turn {idx} Route: {r['route']} | tools={r['tools_called']} | score={r['top_score']} | llm_called={r['usage']['llm_called']} | model={r['usage']['model']} | in={r['usage']['input_tokens']} | out={r['usage']['output_tokens']} | latency={r['usage']['latency_ms']}ms")
            if r.get("ticket"):
                lines.append(f"  Turn {idx} Ticket: {r['ticket']['ticket_number']} (priority={r['ticket']['priority']}, updated_existing={r['ticket']['updated_existing']}) {r['ticket']['summary']}")
            compact_answer = r["answer"].replace("\n", " ")
            lines.append(f"  Turn {idx} Answer: {compact_answer}")
        for c in s["checks"]:
            lines.append(f"    - [{'OK' if c['passed'] else 'FAIL'}] {c['assertion']}")
        lines.append("")

    lines.extend(
        [
            "----------------------------------------------------------------------",
            "Aggregated Telemetry (/metrics):",
            f"  Assistant turns     : {metrics['total_assistant_turns']}",
            f"  LLM turns           : {metrics['llm_turns']}",
            f"  Deterministic turns : {metrics['deterministic_turns']}",
            f"  LLM avoidance rate  : {metrics['llm_avoidance_rate'] * 100:.1f}%",
            f"  Total input tokens  : {metrics['total_input_tokens']}",
            f"  Total output tokens : {metrics['total_output_tokens']}",
            f"  Avg latency (ms)    : {metrics['avg_latency_ms']}",
            f"  Open tickets        : {metrics['open_tickets']}",
            "----------------------------------------------------------------------",
        ]
    )
    log_text = "\n".join(lines) + "\n"
    (logs_dir / "evaluation_results.log").write_text(log_text, encoding="utf-8")
    print(log_text)
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
