"""KI: one client for every app. Every call is recorded in ki_aufrufe with app, quelle (origin),
model, tokens and test flag — the platform job bills from that table, the app passes only quelle/test."""
import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from solvengine_ki import KI, store


class Notes(BaseModel):
    title: str
    keywords: list[str]


def usage_ns(**kw):
    base = dict(input_tokens=0, cache_creation_input_tokens=None, cache_read_input_tokens=None, output_tokens=0)
    base.update(kw)
    return SimpleNamespace(**base)


class FakeStream:
    def __init__(self, message, fail=None):
        self.message, self.fail = message, fail

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        if self.fail:
            raise self.fail
        return iter(SimpleNamespace(type="text", text=b.text) for b in self.message.content if b.type == "text")

    def get_final_message(self):
        return self.message

    @property
    def text_stream(self):
        return (b.text for b in self.message.content)


class FakeMessages:
    def __init__(self, response=None, fail=None):
        self.response, self.fail, self.calls = response, fail, []

    def create(self, **kwargs):
        self.calls.append(("create", kwargs))
        return self.response

    def stream(self, **kwargs):
        self.calls.append(("stream", kwargs))
        return FakeStream(self.response, self.fail)

    def parse(self, **kwargs):
        self.calls.append(("parse", kwargs))
        return self.response


def fake_client(response=None, fail=None):
    return SimpleNamespace(messages=FakeMessages(response, fail), beta=SimpleNamespace(messages=FakeMessages(response)))


def message(text="Antwort", stop_reason="end_turn", **usage):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason=stop_reason,
                           usage=usage_ns(**usage))


def tool_response(data, **usage):
    block = SimpleNamespace(type="tool_use", input=data)
    return SimpleNamespace(content=[block], stop_reason="tool_use", usage=usage_ns(**usage))


@pytest.fixture
def db():
    return store.connect(sqlite_path=":memory:")


def rows(db):
    return [dict(r) for r in db.execute("SELECT * FROM ki_aufrufe ORDER BY id").fetchall()]


def ki_with(db, client, provider="bedrock", **kw):
    return KI(provider=provider, app="reprochat", store=db, client=client, fast_model="haiku-id", **kw)


def test_stream_records_app_quelle_model_and_tokens_after_the_final_message(db):
    client = fake_client(message(input_tokens=100, cache_creation_input_tokens=20, cache_read_input_tokens=300,
                                 output_tokens=40))
    ki = ki_with(db, client)
    with ki.stream(quelle="chat", model="eu.anthropic.claude-opus-5-5", messages=[], max_tokens=10) as s:
        text = "".join(e.text for e in s)
        final = s.get_final_message()
    assert text == "Antwort" and final.stop_reason == "end_turn"
    (row,) = rows(db)
    assert (row["app"], row["quelle"], row["model"], row["test"]) == ("reprochat", "chat", "eu.anthropic.claude-opus-5-5", 0)
    assert json.loads(row["usage"]) == {"input": 100, "cache_write": 20, "cache_read": 300, "output": 40}
    assert row["ts"].endswith("Z") and row["latenz_ms"] >= 0 and row["fehler"] is None
    # the app's kwargs reach the SDK unchanged; quelle/test never do
    kind, kwargs = client.messages.calls[0]
    assert kind == "stream" and kwargs["max_tokens"] == 10 and "quelle" not in kwargs and "test" not in kwargs


def test_stream_without_explicit_final_message_still_records_once(db):
    ki = ki_with(db, fake_client(message(input_tokens=1)))
    with ki.stream(quelle="chat", model="m", messages=[]) as s:
        list(s)
    with ki.stream(quelle="chat", model="m", messages=[]) as s:
        s.get_final_message()
        s.get_final_message()
    assert len(rows(db)) == 2


def test_stream_error_is_recorded_with_fehler_and_reraised(db):
    ki = ki_with(db, fake_client(message(), fail=RuntimeError("Verbindung weg")))
    with pytest.raises(RuntimeError):
        with ki.stream(quelle="chat", model="m", messages=[]) as s:
            list(s)
    (row,) = rows(db)
    assert row["fehler"] == "RuntimeError: Verbindung weg" and json.loads(row["usage"]) == {
        "input": 0, "cache_write": 0, "cache_read": 0, "output": 0}


def test_create_records_and_returns_the_message(db):
    ki = ki_with(db, fake_client(message(input_tokens=5, output_tokens=6)))
    r = ki.create(quelle="titel", test=True, model="m", messages=[], max_tokens=5)
    assert r.stop_reason == "end_turn"
    (row,) = rows(db)
    assert (row["quelle"], row["test"]) == ("titel", 1) and json.loads(row["usage"])["output"] == 6


def test_parse_on_bedrock_forces_a_tool_call_and_records_the_fast_model(db):
    client = fake_client(tool_response({"title": "Folie", "keywords": ["Uterus"]}, input_tokens=70, output_tokens=9))
    ki = ki_with(db, client, provider="bedrock")
    assert ki.parse(Notes, "Text", quelle="screening") == Notes(title="Folie", keywords=["Uterus"])
    kind, kwargs = client.messages.calls[0]
    assert kind == "create" and kwargs["tool_choice"] == {"type": "tool", "name": "emit"} and kwargs["model"] == "haiku-id"
    assert kwargs["tools"][0]["input_schema"]["properties"].keys() == {"title", "keywords"}
    (row,) = rows(db)
    assert (row["quelle"], row["model"]) == ("screening", "haiku-id") and json.loads(row["usage"])["input"] == 70


def test_parse_on_anthropic_uses_structured_outputs(db):
    resp = SimpleNamespace(stop_reason="end_turn", parsed_output=Notes(title="t", keywords=[]), usage=usage_ns(input_tokens=3))
    client = fake_client(resp)
    ki = ki_with(db, client, provider="anthropic")
    assert ki.parse(Notes, "Text", quelle="screening", model="claude-haiku-4-5").title == "t"
    assert client.messages.calls[0][0] == "parse"
    assert rows(db)[0]["model"] == "claude-haiku-4-5"


def test_parse_raises_without_structured_output_and_records_the_error(db):
    ki = ki_with(db, fake_client(SimpleNamespace(content=[], stop_reason="max_tokens", usage=usage_ns())))
    with pytest.raises(RuntimeError, match="no structured output"):
        ki.parse(Notes, "Text", quelle="screening")
    assert rows(db)[0]["fehler"].startswith("RuntimeError")


def test_fallback_beta_only_on_direct_anthropic_api_for_claude_5_models(db):
    client = fake_client(message())
    ki_with(db, client, provider="anthropic").stream(quelle="chat", model="claude-opus-5-5", messages=[])
    assert client.beta.messages.calls[0][1]["betas"] == ["server-side-fallback-2026-07-01"]
    client = fake_client(message())
    ki_with(db, client, provider="bedrock").stream(quelle="chat", model="eu.anthropic.claude-opus-5-5", messages=[])
    assert client.beta.messages.calls == [] and client.messages.calls[0][0] == "stream"


def test_without_store_calls_work_and_nothing_is_recorded():
    ki = KI(provider="bedrock", app="x", store=None, client=fake_client(message(input_tokens=1)))
    assert ki.create(quelle="q", model="m", messages=[]).stop_reason == "end_turn"


def test_recording_failure_never_breaks_the_call(db, monkeypatch):
    ki = ki_with(db, fake_client(message()))
    monkeypatch.setattr(store, "record", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db weg")))
    assert ki.create(quelle="q", model="m", messages=[]).stop_reason == "end_turn"


def test_unknown_provider_is_rejected():
    with pytest.raises(ValueError, match="AI_PROVIDER"):
        KI(provider="openai", app="x", client=fake_client())


def test_from_env_reads_provider_app_and_database(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_PROVIDER", "bedrock")
    monkeypatch.setenv("KI_APP", "reprochat")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("KI_SQLITE", str(tmp_path / "ki.sqlite"))
    monkeypatch.setenv("LLM_FAST_MODEL", "haiku-id")
    ki = KI.from_env(client=fake_client(message(input_tokens=2)))
    ki.create(quelle="q", model="m", messages=[])
    assert ki.app == "reprochat" and ki.fast_model == "haiku-id"
    assert len(rows(ki.store)) == 1


# --- provider litellm: the platform gateway (LiteLLM, Anthropic-compatible /v1/messages) ----------------
# The gateway enforces the customer's hard monthly budget and writes its own spend logs; quelle and test
# travel in the header x-litellm-spend-logs-metadata so the platform can bill per origin from there too.

def herkunft(kwargs):
    return json.loads(kwargs["extra_headers"]["x-litellm-spend-logs-metadata"])


def test_litellm_sends_quelle_and_test_flag_in_the_spend_logs_header(db):
    client = fake_client(message(input_tokens=1))
    ki = ki_with(db, client, provider="litellm")
    ki.create(quelle="titel", model="anthropic/claude-haiku-4.5", messages=[], max_tokens=5)
    with ki.stream(quelle="chat", test=True, model="anthropic/claude-sonnet-5.5", messages=[],
                   extra_headers={"x-app": "reprochat"}) as s:
        s.get_final_message()
    (kind1, k1), (kind2, k2) = client.messages.calls
    assert (kind1, herkunft(k1)) == ("create", {"quelle": "titel", "test": "0"})
    assert (kind2, herkunft(k2)) == ("stream", {"quelle": "chat", "test": "1"})
    assert k2["extra_headers"]["x-app"] == "reprochat"          # the app's own headers survive
    assert "quelle" not in k1 and "test" not in k1
    assert [r["model"] for r in rows(db)] == ["anthropic/claude-haiku-4.5", "anthropic/claude-sonnet-5.5"]


def test_litellm_parse_forces_a_tool_call_like_bedrock_and_carries_the_header(db):
    client = fake_client(tool_response({"title": "t", "keywords": []}, input_tokens=7))
    ki = ki_with(db, client, provider="litellm")
    assert ki.parse(Notes, "Text", quelle="screening").title == "t"
    kind, kwargs = client.messages.calls[0]
    assert kind == "create" and kwargs["tool_choice"] == {"type": "tool", "name": "emit"}
    assert herkunft(kwargs) == {"quelle": "screening", "test": "0"}


def test_litellm_never_uses_the_direct_api_fallback_beta(db):
    client = fake_client(message())
    ki_with(db, client, provider="litellm").stream(quelle="chat", model="claude-opus-5-5", messages=[])
    assert client.beta.messages.calls == [] and client.messages.calls[0][0] == "stream"


def test_litellm_client_talks_to_the_gateway_with_the_customer_key(monkeypatch):
    monkeypatch.setenv("LITELLM_API_KEY", "sk-test-kundenschluessel")
    monkeypatch.setenv("LITELLM_BASE_URL", "http://litellm:4000")
    c = KI._make_client("litellm", "eu-central-1")
    assert str(c.base_url).rstrip("/") == "http://litellm:4000" and c.api_key == "sk-test-kundenschluessel"
    monkeypatch.delenv("LITELLM_BASE_URL")
    assert str(KI._make_client("litellm", "eu-central-1").base_url).rstrip("/") == "http://litellm:4000"
    monkeypatch.delenv("LITELLM_API_KEY")
    with pytest.raises(ValueError, match="LITELLM_API_KEY"):
        KI._make_client("litellm", "eu-central-1")
