"""KI — the one client every Solvengine app uses for LLM calls.

Provider is configuration (AI_PROVIDER: bedrock = AWS Bedrock EU inference profile, anthropic = direct
API, litellm = the platform's KI gateway with the customer's key and hard monthly budget), swapping it
touches no app. Every call records app, quelle (where in the app it came from),
model, tokens, latency, error and test flag in ki_aufrufe; the platform prices and bills from there.
Apps only pass quelle=… (and test=True for E2E users). Recording never breaks a call.
"""
from __future__ import annotations

import json
import logging
import os
import time

from . import store as _store

log = logging.getLogger("solvengine_ki")

PROVIDERS = ("bedrock", "anthropic", "litellm")
GATEWAY_URL = "http://litellm:4000"                 # platform gateway (LiteLLM), reachable in every customer network
HERKUNFT_HEADER = "x-litellm-spend-logs-metadata"   # gateway writes quelle/test into its spend logs (platform bills from there)
# Claude 5.x models can decline via safety classifiers; server-side fallback reroutes those requests.
# Only on the direct Anthropic API (not on Bedrock).
FALLBACK_MODELS = ("claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-sonnet-5-5")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def usage_dict(u) -> dict:
    """Anthropic usage object → the four token counts the platform bills."""
    if u is None:
        return {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0}
    return {
        "input": getattr(u, "input_tokens", 0) or 0,
        "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0,
        "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
        "output": getattr(u, "output_tokens", 0) or 0,
    }


class KI:
    def __init__(self, *, provider: str, app: str, store=None, client=None, region: str = "eu-central-1",
                 fast_model: str | None = None):
        if provider not in PROVIDERS:
            raise ValueError(f"AI_PROVIDER must be one of {PROVIDERS}, not {provider!r}")
        self.provider, self.app, self.store, self.fast_model = provider, app, store, fast_model
        self.client = client or self._make_client(provider, region)

    @staticmethod
    def _make_client(provider: str, region: str):
        import anthropic

        if provider == "bedrock":
            return anthropic.AnthropicBedrock(aws_region=region, max_retries=4)
        if provider == "litellm":
            key = os.getenv("LITELLM_API_KEY")
            if not key:
                raise ValueError("AI_PROVIDER=litellm braucht LITELLM_API_KEY (Kundenschlüssel, ki-ctl.sh key <slug>)")
            return anthropic.Anthropic(api_key=key, base_url=os.getenv("LITELLM_BASE_URL") or GATEWAY_URL, max_retries=4)
        return anthropic.Anthropic(max_retries=4)

    @classmethod
    def from_env(cls, client=None) -> "KI":
        """AI_PROVIDER, AWS_REGION, KI_APP, LLM_FAST_MODEL; recording to DATABASE_URL (platform) or
        KI_SQLITE (local file); neither → no recording."""
        st = _store.connect(database_url=os.getenv("DATABASE_URL") or None, sqlite_path=os.getenv("KI_SQLITE") or None)
        return cls(provider=os.getenv("AI_PROVIDER", "bedrock"), app=os.getenv("KI_APP", ""), store=st, client=client,
                   region=os.getenv("AWS_REGION", "eu-central-1"), fast_model=os.getenv("LLM_FAST_MODEL") or None)

    # --- recording -------------------------------------------------------------------------------
    def _record(self, *, model: str, usage, quelle: str, test: bool, t0: float, fehler: str | None = None) -> None:
        if self.store is None:
            return
        try:
            _store.record(self.store, ts=_now(), app=self.app, quelle=quelle, model=model, usage=usage_dict(usage),
                          latenz_ms=int((time.time() - t0) * 1000), fehler=fehler, test=test)
        except Exception as e:  # billing data must never take the app down; the platform job notices gaps
            # ERROR: die Abrechnungs- und Budgetgrundlage hat eine Lücke, der Aufrufer merkt davon nichts
            log.error("ki_aufrufe: Aufruf nicht protokolliert (%s)", type(e).__name__)

    def _herkunft(self, kwargs: dict, quelle: str, test: bool) -> dict:
        """Gateway: quelle and test flag travel as header into the spend logs; other providers: unchanged."""
        if self.provider != "litellm":
            return kwargs
        headers = dict(kwargs.get("extra_headers") or {})
        headers[HERKUNFT_HEADER] = json.dumps({"quelle": quelle, "test": "1" if test else "0"})
        return {**kwargs, "extra_headers": headers}

    # --- calls -----------------------------------------------------------------------------------
    def stream(self, *, quelle: str, test: bool = False, **kwargs):
        """Streaming context manager like client.messages.stream(); usage is recorded with the final message."""
        t0 = time.time()
        kwargs = self._herkunft(kwargs, quelle, test)
        if self.provider == "anthropic" and kwargs.get("model") in FALLBACK_MODELS:
            manager = self.client.beta.messages.stream(
                betas=["server-side-fallback-2026-07-01"], extra_body={"fallbacks": "default"}, **kwargs)
        else:
            manager = self.client.messages.stream(**kwargs)
        return _Stream(self, manager, model=kwargs.get("model", ""), quelle=quelle, test=test, t0=t0)

    def create(self, *, quelle: str, test: bool = False, **kwargs):
        t0 = time.time()
        kwargs = self._herkunft(kwargs, quelle, test)
        try:
            r = self.client.messages.create(**kwargs)
        except Exception as e:
            self._record(model=kwargs.get("model", ""), usage=None, quelle=quelle, test=test, t0=t0,
                         fehler=f"{type(e).__name__}: {e}")
            raise
        self._record(model=kwargs.get("model", ""), usage=getattr(r, "usage", None), quelle=quelle, test=test, t0=t0)
        return r

    def parse(self, schema, prompt: str, system: str = "", model: str | None = None, max_tokens: int = 16000, *,
              quelle: str, test: bool = False):
        """Structured output validated against a pydantic schema. Bedrock and gateway: forced tool call (works
        on every Claude model and every route); direct API: structured outputs."""
        model = model or self.fast_model
        if not model:
            raise ValueError("parse(): kein Modell — model=… oder LLM_FAST_MODEL setzen")
        messages = [{"role": "user", "content": prompt}]
        extra = self._herkunft({}, quelle, test)
        t0 = time.time()
        try:
            if self.provider in ("bedrock", "litellm"):
                tool = {"name": "emit", "description": "Return the result.", "input_schema": schema.model_json_schema()}
                r = self.client.messages.create(model=model, max_tokens=max_tokens, system=system, messages=messages,
                                                tools=[tool], tool_choice={"type": "tool", "name": "emit"}, **extra)
                block = next((b for b in r.content if b.type == "tool_use"), None)
                if r.stop_reason in ("refusal", "max_tokens") or block is None:
                    raise RuntimeError(f"LLM returned no structured output (stop_reason={r.stop_reason})")
                out = schema.model_validate(block.input)
            else:
                r = self.client.messages.parse(model=model, max_tokens=max_tokens, system=system, messages=messages,
                                               output_format=schema)
                if r.stop_reason in ("refusal", "max_tokens") or r.parsed_output is None:
                    raise RuntimeError(f"LLM returned no structured output (stop_reason={r.stop_reason})")
                out = r.parsed_output
        except Exception as e:
            self._record(model=model, usage=getattr(locals().get("r"), "usage", None), quelle=quelle, test=test, t0=t0,
                         fehler=f"{type(e).__name__}: {e}")
            raise
        self._record(model=model, usage=getattr(r, "usage", None), quelle=quelle, test=test, t0=t0)
        return out


class _Stream:
    """Wraps the SDK stream manager: iteration and attributes pass through; usage is recorded exactly once,
    when get_final_message() is called or the context closes (error → fehler)."""

    def __init__(self, ki: KI, manager, *, model: str, quelle: str, test: bool, t0: float):
        self._ki, self._manager, self._model, self._quelle, self._test, self._t0 = ki, manager, model, quelle, test, t0
        self._stream = None
        self._final = None
        self._recorded = False

    def __enter__(self):
        self._stream = self._manager.__enter__()
        return self

    def __exit__(self, et, ev, tb):
        if not self._recorded:
            if et is None:
                try:
                    self.get_final_message()
                except Exception as e:  # stream closed before the end: record what we know
                    # swallowed here (the caller already consumed the stream) → ERROR, error type only
                    log.error("ki stream: Stream vorzeitig beendet, keine Endnachricht (%s)", type(e).__name__)
                    self._done(usage=None, fehler=f"{type(e).__name__}: {e}")
            else:
                self._done(usage=None, fehler=f"{et.__name__}: {ev}")
        return self._manager.__exit__(et, ev, tb)

    def __iter__(self):
        return iter(self._stream)

    def __getattr__(self, name):  # text_stream, current_message_snapshot, …
        return getattr(self._stream, name)

    def get_final_message(self):
        if self._final is None:
            self._final = self._stream.get_final_message()
            self._done(usage=getattr(self._final, "usage", None))
        return self._final

    def _done(self, *, usage, fehler: str | None = None) -> None:
        if self._recorded:
            return
        self._recorded = True
        self._ki._record(model=self._model, usage=usage, quelle=self._quelle, test=self._test, t0=self._t0, fehler=fehler)
