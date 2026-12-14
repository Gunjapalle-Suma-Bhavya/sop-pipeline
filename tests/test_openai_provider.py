"""Offline unit tests for OpenAICompatibleProvider (using httpx.MockTransport)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from sop_pipeline.config import SOPConfig, load_config
from sop_pipeline.engine import SOPPipelineRunner, make_provider
from sop_pipeline.models import CHAPTER_SPECS, ChapterStatus
from sop_pipeline.providers import (
    OpenAICompatibleProvider,
    ProviderError,
    ProviderTimeoutError,
    ProviderTruncationError,
)
from sop_pipeline.rag import load_corpus_chunks


def test_openai_provider_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("SOP_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="OPENAI_API_KEY"):
        OpenAICompatibleProvider()


def test_openai_provider_complete_repair_and_audit_with_custom_base_url() -> None:
    seen_urls: list[str] = []
    seen_auth: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        seen_auth.append(request.headers.get("Authorization", ""))
        body = json.loads(request.content.decode("utf-8"))
        user_msg = json.loads(body["messages"][1]["content"])

        if "draft" in user_msg:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": json.dumps(
                                    {
                                        "legal_fraction": 1.0,
                                        "safety_fraction": 1.0,
                                        "evidence_fraction": 1.0,
                                        "clarity_fraction": 1.0,
                                        "findings": [],
                                    }
                                )
                            },
                        }
                    ]
                },
            )

        cid = user_msg["chapter_id"]
        draft_json = json.dumps(
            {
                "id": cid,
                "title": user_msg.get("title", "Test Chapter"),
                "summary": "Valid OpenAI-compatible SOP chapter summary aligned with MHCA 2017.",
                "steps": [
                    {
                        "order": 1,
                        "owner": "First Responder",
                        "action": "Assess immediate risk, never leave student alone, and call 112.",
                        "sla_minutes": 0,
                        "contact": "112",
                        "evidence_ids": ["CIT:INST_OPS:p4:sec2_1"],
                    },
                    {
                        "order": 2,
                        "owner": "Campus Counsellor",
                        "action": "Connect with Tele-MANAS (14416) and document anonymized intake.",
                        "sla_minutes": 15,
                        "contact": "14416",
                        "evidence_ids": ["CIT:TELEMANAS:p2:sec1"],
                    },
                ],
                "prohibited_actions": ["Never isolate student in a locked space"],
                "static_sha256": None,
                "provisional": False,
            }
        )
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": draft_json}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = OpenAICompatibleProvider(
        model="custom-credits-model",
        api_key="sk-credits-test",
        base_url="https://credits.example.invalid/v1/",
        http_client=client,
    )

    chunks = load_corpus_chunks(Path(__file__).resolve().parents[1] / "knowledge_base")
    raw = provider.complete("CH-01", "Governance", chunks[:2])
    assert json.loads(raw)["id"] == "CH-01"
    assert seen_urls[0] == "https://credits.example.invalid/v1/chat/completions"
    assert seen_auth[0] == "Bearer sk-credits-test"

    audit = provider.audit_chapter("CH-01", json.loads(raw), chunks[:2])
    assert audit is not None and audit["legal_fraction"] == 1.0


def test_openai_provider_detects_truncation_and_timeout() -> None:
    def trunc_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "length", "message": {"content": '{"id": "CH-01"'}}]},
        )

    p_trunc = OpenAICompatibleProvider(
        api_key="sk-test",
        http_client=httpx.Client(transport=httpx.MockTransport(trunc_handler)),
    )
    with pytest.raises(ProviderTruncationError):
        p_trunc.complete("CH-01", "Governance", [])

    def timeout_handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated read timeout")

    p_timeout = OpenAICompatibleProvider(
        api_key="sk-test",
        max_retries=2,
        http_client=httpx.Client(transport=httpx.MockTransport(timeout_handler)),
    )
    with pytest.raises(ProviderTimeoutError):
        p_timeout.complete("CH-01", "Governance", [])


def test_config_and_runner_with_openai_provider(
    isolated_env: SOPConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SOP_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-credits-env")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://proxy.example.invalid/v1")
    monkeypatch.setenv("SOP_MODEL", "credits-gpt")

    cfg = load_config()
    assert cfg.provider == "openai"
    assert cfg.model == "credits-gpt"
    assert cfg.base_url == "https://proxy.example.invalid/v1"

    provider = make_provider(cfg)
    assert isinstance(provider, OpenAICompatibleProvider)
    assert provider.model == "credits-gpt"
    assert provider.base_url == "https://proxy.example.invalid/v1"

    # Also run end-to-end single-chapter pipeline via mocked HTTP transport
    def ok_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_msg = json.loads(body["messages"][1]["content"])
        if "draft" in user_msg:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": json.dumps(
                                    {
                                        "legal_fraction": 1.0,
                                        "safety_fraction": 1.0,
                                        "evidence_fraction": 1.0,
                                        "clarity_fraction": 1.0,
                                        "findings": [],
                                    }
                                )
                            },
                        }
                    ]
                },
            )
        content = json.dumps(
            {
                "id": "CH-01",
                "title": "Governance, Scope & Emergency Sequencing",
                "summary": "Valid OpenAI-compatible SOP chapter summary aligned with MHCA 2017.",
                "steps": [
                    {
                        "order": 1,
                        "owner": "First Responder",
                        "action": "Assess immediate risk, never leave student alone, and call 112.",
                        "sla_minutes": 0,
                        "contact": "112",
                        "evidence_ids": ["CIT:INST_OPS:p4:sec2_1"],
                    },
                    {
                        "order": 2,
                        "owner": "Campus Counsellor",
                        "action": "Connect Tele-MANAS (14416) and notify warden.",
                        "sla_minutes": 15,
                        "contact": "14416",
                        "evidence_ids": ["CIT:TELEMANAS:p2:sec1"],
                    },
                ],
                "prohibited_actions": ["Never leave student alone"],
                "static_sha256": None,
                "provisional": False,
            }
        )
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": {"content": content}}],
                "usage": {"prompt_tokens": 500, "completion_tokens": 200, "total_tokens": 700},
            },
        )

    mock_http = httpx.Client(transport=httpx.MockTransport(ok_handler))
    wired_provider = OpenAICompatibleProvider(
        model="gpt-4o-mini",
        api_key="sk-credits-env",
        base_url="https://proxy.example.invalid/v1",
        http_client=mock_http,
    )
    runner = SOPPipelineRunner(isolated_env, provider=wired_provider)
    manifest, code = runner.execute(mode="run", specs=[CHAPTER_SPECS[0]])
    assert code == 0
    assert manifest.chapters["CH-01"].status == ChapterStatus.ACCEPTED_PASS
    assert manifest.usage_summary["api_calls"] == 2
    assert manifest.usage_summary["prompt_tokens"] == 500
    assert manifest.usage_summary["completion_tokens"] == 200
    assert manifest.usage_summary["total_tokens"] == 700
    assert manifest.usage_summary["cost_usd"] is not None
