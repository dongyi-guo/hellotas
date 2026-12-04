"""The optional AI step. It is switched off on the site; these check that it stays off unless asked for, that each
supported service's answer is used and cleaned up, and that any failure falls back to the keyword rules.

No network: fakes stand in for each service.
"""

import json
from types import SimpleNamespace

import pytest
from conftest import NOW, FakeFetcher
from test_pipeline import future_meetup

from hellotas_collector.config import load
from hellotas_collector.pipeline import Collector
from hellotas_collector.store import yaml

KEYS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY",
        "openai-compatible": "AI_API_KEY"}


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for key in [*KEYS.values(), "ANTHROPIC_AUTH_TOKEN", "COLLECTOR_MODEL", "COLLECTOR_AI_PROVIDER"]:
        monkeypatch.delenv(key, raising=False)


def answer_for(system: str) -> dict:
    if "score its relevance" in system:
        return {"relevant": True, "score": 85, "reason": "Local cyber security meetup open to students."}
    return {
        "title": {"en": "SecTalks Hobart: Just Spoof the Government?", "zh": "SecTalks Hobart：冒充政府？",
                  "ne": "SecTalks Hobart: सरकारको नक्कल?"},
        "summary": {"en": "A talk on email spoofing — from a real engagement.", "zh": "一次关于邮件伪造的分享。",
                    "ne": "इमेल स्पुफिङबारे कुराकानी।"},
        "location": {"en": "Mathers House, Hobart", "zh": "", "ne": ""},
        "cost": {"en": "Free", "zh": "免费", "ne": "निःशुल्क"},
        "host": "SecTalks Hobart", "slug": "sectalks-hobart-spoofing", "type": "meetup", "format": "in_person",
        "topics": ["cyber", "community", "made-up-topic"],
    }


class AuthenticationError(Exception):
    """Named like the Anthropic SDK's error for a bad key."""


class FakeAnthropic:
    def __init__(self, mode="ok"):
        self.mode, self.requests = mode, []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **params):
        self.requests.append(params)
        if self.mode == "bad key":
            raise AuthenticationError("invalid x-api-key")
        if self.mode == "refuse":
            return SimpleNamespace(stop_reason="refusal", content=[], usage=None)
        text = json.dumps(answer_for(params["system"][0]["text"]), ensure_ascii=False)
        return SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(input_tokens=1000, output_tokens=200),
                               content=[SimpleNamespace(type="text", text=text)])


class Response:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class FakeHTTP:
    """Answers like OpenAI's (and compatible services') or Gemini's API."""

    def __init__(self, style, mode="ok"):
        self.style, self.mode, self.requests = style, mode, []

    def post(self, url, json=None, headers=None, timeout=None):
        self.requests.append(json)
        if self.mode == "bad key":
            return Response(401, {"error": {"message": "Incorrect API key provided"}})
        if self.style == "gemini":
            if self.mode == "refuse":
                return Response(200, {"candidates": [{"finishReason": "SAFETY"}]})
            text = _dumps(answer_for(json["systemInstruction"]["parts"][0]["text"]))
            return Response(200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": text}]}}],
                                  "usageMetadata": {"promptTokenCount": 900, "candidatesTokenCount": 200}})
        if self.mode == "refuse":
            return Response(200, {"choices": [{"finish_reason": "stop",
                                               "message": {"content": None, "refusal": "I can't help with that."}}]})
        # Some models wrap their JSON in a code fence
        text = "```json\n" + _dumps(answer_for(json["messages"][0]["content"])) + "\n```"
        return Response(200, {"choices": [{"finish_reason": "stop", "message": {"content": text}}],
                              "usage": {"prompt_tokens": 1000, "completion_tokens": 250}})


def _dumps(data):
    return json.dumps(data, ensure_ascii=False)


def fake(provider, mode="ok"):
    if provider == "anthropic":
        return FakeAnthropic(mode)
    return FakeHTTP("gemini" if provider == "gemini" else "openai", mode)


def run_with(site, provider, client, dry_run=True):
    config = load(site / "collector" / "sources.yaml")
    config.ai.update(enabled=True, provider=provider, base_url="https://api.example/v1")
    c = Collector(site, config, now=NOW, fetcher=FakeFetcher(future_meetup()), images=False, log=lambda *a: None,
                  client=client, dry_run=dry_run)
    return c, c.run(["sectalks-hobart"])


def test_ai_stays_off_unless_switched_on(site, monkeypatch):
    for key in KEYS.values():
        monkeypatch.setenv(key, "test")
    config = load(site / "collector" / "sources.yaml")
    assert config.ai_enabled is False
    c = Collector(site, config, now=NOW, fetcher=FakeFetcher(future_meetup()), images=False, log=lambda *a: None)
    assert c.editor is None
    assert c.run(["sectalks-hobart"]).added[0].written_by == "rules"


def test_only_the_chosen_services_key_switches_it_on(site, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    c, result = run_with(site, "gemini", fake("gemini"))
    assert c.editor is None and result.added[0].written_by == "rules"
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    c, result = run_with(site, "gemini", fake("gemini"))
    assert c.editor is not None and result.added[0].written_by == "ai"


@pytest.mark.parametrize("provider", list(KEYS))
def test_each_service(site, monkeypatch, provider):
    monkeypatch.setenv(KEYS[provider], "test")
    # A rejected key or a refusal: the event is still proposed, written by the rules
    for mode in ("bad key", "refuse"):
        _, result = run_with(site, provider, fake(provider, mode))
        assert result.added[0].written_by == "rules" and result.added[0].judgement.by == "rules"
    # A good answer is used, and cleaned up to the house style
    _, result = run_with(site, provider, fake(provider), dry_run=False)
    p = result.added[0]
    assert p.written_by == "ai" and p.judgement.by == "ai"
    text = (site / p.file_path).read_text(encoding="utf-8")
    entry = yaml().load(text)
    assert "—" not in text
    assert entry["title"]["zh"] == "SecTalks Hobart：冒充政府？"
    assert list(entry["topics"]) == ["cyber", "community"]  # the made-up topic is dropped


def test_ai_answers_are_cached(site, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    first = fake("anthropic")
    run_with(site, "anthropic", first)
    assert len(first.requests) == 2  # one to judge, one to write
    again = fake("anthropic")
    _, result = run_with(site, "anthropic", again)
    assert again.requests == [] and result.ai["cache_hits"] == 2


def test_only_models_that_have_a_fallback_ask_for_one(site, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    for model, asks in (("claude-opus-5-5", True), ("claude-haiku-5-5", False)):
        monkeypatch.setenv("COLLECTOR_MODEL", model)  # also checks the variable overrides sources.yaml
        client = fake("anthropic")
        run_with(site, "anthropic", client)
        assert client.requests[0]["model"] == model
        assert ("fallbacks" in client.requests[0]) is asks
