"""Tani model do sprawdzania rad w plikach gry: JSON według schematu, bez wyszukiwarki.

Kolejność (decyzja właściciela 2026-12-10): Claude Haiku (``claude-haiku-5-5``), gdy jest klucz
Anthropic; inaczej OpenAI z tanim modelem (domyślnie ``gpt-6-luna``, 0,10 / 0,50 USD za 1M tokenów,
ten sam co w wyszukiwaniu rad). ``SUPPORTER_VERIFY_MODEL`` zmienia model: nazwa ``claude-*`` wybiera
Anthropic (tylko z kluczem), każda inna to model OpenAI. Żadnych narzędzi i żadnego wyszukiwania w sieci:
model ocenia tylko fragmenty plików gry, które mu podajemy.

Klucze tylko z keyringu „EU4 Supporter” (``anthropic``, ``openai``) albo zmiennych środowiskowych;
nigdy ich nie logujemy (``scrub``).
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx2 as httpx

from eu4_supporter.community import credentials
from eu4_supporter.community.base import scrub
from eu4_supporter.community.pricing import estimate_cost_usd

log = logging.getLogger("eu4_supporter.community.verify")

MODEL_ENV = "SUPPORTER_VERIFY_MODEL"
HAIKU_MODEL = "claude-haiku-5-5"
JUDGE_MODEL = "claude-sonnet-5-6"
"""Ocenia fakty. Haiku zostawiał bez werdyktu nawet to, co miał przed sobą (premie z miejsc w parlamencie)."""
JUDGE_TIMEOUT = 120.0
OPENAI_MODEL = "gpt-6-luna"
"""Najtańszy znany model OpenAI w ``pricing.TOKEN_PRICES`` (0,10 / 0,50 USD za 1M tokenów)."""
OPENAI_URL = "https://api.openai.com/v1/responses"
TIMEOUT = 40.0
CONNECT_TIMEOUT = 5.0
REASONING_EFFORT = "low"
"""Domyślny wysiłek rozumowania (wyciąganie twierdzeń). Ocenę wołamy z ``effort="medium"``: przy "low"
gpt-6-luna w kalibracji 2026-12-10 często nie dawał werdyktu mimo linii z ``defines.lua`` we
fragmentach; "medium" kosztuje kilkaset tokenów więcej (ok. 0,0003 USD)."""


class VerifyModelError(Exception):
    """Wywołanie modelu nie dało poprawnego JSON-a. ``usage`` to zużycie, które i tak kosztowało."""

    def __init__(self, message: str, *, usage: "CallUsage | None" = None) -> None:
        super().__init__(message)
        self.usage = usage or CallUsage()


@dataclass
class CallUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    usd: float = 0.0
    calls: int = 0

    def add(self, other: "CallUsage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.usd = round(self.usd + other.usd, 6)
        self.calls += other.calls

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class JsonReply:
    data: dict[str, Any]
    usage: CallUsage = field(default_factory=CallUsage)


class JsonModel(Protocol):
    """Jedno wywołanie modelu z odpowiedzią w JSON według ``schema`` (wszystkie pola wymagane)."""

    provider: str
    model: str

    async def complete_json(self, *, system: str, user: str, schema: dict[str, Any], name: str,
                            max_tokens: int, effort: str = REASONING_EFFORT) -> JsonReply: ...


def _price(provider: str, model: str, tokens_in: int, tokens_out: int) -> float:
    cost = estimate_cost_usd(provider, model, {"input_tokens": tokens_in, "output_tokens": tokens_out})
    return float(cost or 0.0)


def _parse(text: str, usage: CallUsage) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except ValueError:
        raise VerifyModelError("model zwrócił nieczytelny JSON", usage=usage) from None
    if not isinstance(data, dict):
        raise VerifyModelError("model zwrócił JSON, który nie jest obiektem", usage=usage)
    return data


class OpenAIJsonModel:
    """Responses API przez REST (jak ``openai_provider``), ``text.format`` = ``json_schema`` (strict),
    bez narzędzi i bez zapisu odpowiedzi po stronie OpenAI (``store: false``)."""

    provider = "openai"

    def __init__(self, api_key: str, *, model: str = OPENAI_MODEL, transport: Any = None,
                 timeout: float = TIMEOUT) -> None:
        self._key = api_key
        self.model = model
        self._transport = transport
        self._timeout = timeout

    def __repr__(self) -> str:
        return f"OpenAIJsonModel(model={self.model!r})"

    def request_body(self, *, system: str, user: str, schema: dict[str, Any], name: str,
                     max_tokens: int, effort: str = REASONING_EFFORT) -> dict[str, Any]:
        return {
            "model": self.model,
            "input": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "text": {"format": {"type": "json_schema", "name": name, "schema": schema, "strict": True}},
            "reasoning": {"effort": effort},
            "max_output_tokens": max_tokens,
            "store": False,
        }

    async def complete_json(self, *, system: str, user: str, schema: dict[str, Any], name: str,
                            max_tokens: int, effort: str = REASONING_EFFORT) -> JsonReply:
        body = self.request_body(system=system, user=user, schema=schema, name=name, max_tokens=max_tokens,
                                 effort=effort)
        timeout = httpx.Timeout(self._timeout, connect=min(CONNECT_TIMEOUT, self._timeout))
        started = time.monotonic()
        async with httpx.AsyncClient(transport=self._transport, timeout=timeout, follow_redirects=False) as client:
            try:
                response = await client.post(OPENAI_URL, json=body, headers={
                    "Authorization": f"Bearer {self._key}", "Content-Type": "application/json"})
            except httpx.HTTPError as exc:
                raise VerifyModelError(f"brak połączenia z OpenAI ({type(exc).__name__})") from exc
        log.info("Weryfikacja OpenAI %s: HTTP %s w %.1f s", self.model, response.status_code,
                 time.monotonic() - started)
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        if response.status_code != 200:
            error = payload.get("error") if isinstance(payload, dict) else None
            detail = scrub(str((error or {}).get("message", "")) if isinstance(error, dict) else "", self._key)
            raise VerifyModelError(f"OpenAI HTTP {response.status_code}: {detail}")
        raw = payload.get("usage") or {}
        usage = CallUsage(int(raw.get("input_tokens") or 0), int(raw.get("output_tokens") or 0), calls=1)
        usage.usd = _price("openai", self.model, usage.input_tokens, usage.output_tokens)
        texts = []
        for item in payload.get("output") or []:
            if isinstance(item, dict) and item.get("type") == "message":
                texts += [str(b.get("text") or "") for b in item.get("content") or []
                          if isinstance(b, dict) and b.get("type") == "output_text"]
        if payload.get("status") == "incomplete" or not "".join(texts).strip():
            raise VerifyModelError("OpenAI nie skończyło odpowiedzi (limit tokenów)", usage=usage)
        return JsonReply(_parse("".join(texts), usage), usage)


class AnthropicJsonModel:
    """Claude przez oficjalne SDK, ``output_config.format`` = ``json_schema``, niski wysiłek."""

    provider = "anthropic"

    def __init__(self, api_key: str, *, model: str = HAIKU_MODEL, client: Any = None,
                 timeout: float = TIMEOUT) -> None:
        if client is None:
            import anthropic
            client = anthropic.AsyncAnthropic(api_key=api_key, timeout=timeout, max_retries=1)
        self._client = client
        self.model = model

    def __repr__(self) -> str:
        return f"AnthropicJsonModel(model={self.model!r})"

    async def complete_json(self, *, system: str, user: str, schema: dict[str, Any], name: str,
                            max_tokens: int, effort: str = REASONING_EFFORT) -> JsonReply:
        import anthropic
        try:
            response = await self._client.messages.create(
                model=self.model, max_tokens=max_tokens, system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            )
        except anthropic.APIStatusError as exc:
            raise VerifyModelError(f"Anthropic HTTP {exc.status_code}") from None
        except anthropic.APIConnectionError:
            raise VerifyModelError("brak połączenia z Anthropic") from None
        raw = response.usage
        usage = CallUsage(int(getattr(raw, "input_tokens", 0) or 0), int(getattr(raw, "output_tokens", 0) or 0),
                          calls=1)
        usage.usd = _price("anthropic", self.model, usage.input_tokens, usage.output_tokens)
        if response.stop_reason in ("refusal", "max_tokens", "schema_enforcement_failed"):
            raise VerifyModelError(f"Anthropic: {response.stop_reason}", usage=usage)
        text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text")
        return JsonReply(_parse(text, usage), usage)


def load_anthropic_key() -> str | None:
    """Klucz Claude z keyringu (konto ``anthropic``) albo ``ANTHROPIC_API_KEY``. Podmieniane w testach."""
    from eu4_supporter.credentials import load_api_key
    try:
        return load_api_key()
    except Exception:  # noqa: BLE001 - keyring niedostępny: jak brak klucza
        return None


def load_openai_key() -> str | None:
    return credentials.load_key("openai")


def build_json_model(*, transport: Any = None, default: str = HAIKU_MODEL, timeout: float = TIMEOUT) -> JsonModel | None:
    """Claude (``default``) z kluczem Anthropic, inaczej OpenAI; ``None``, gdy żaden nie ma klucza."""
    wanted = os.environ.get(MODEL_ENV, "").strip()
    anthropic_key = load_anthropic_key()
    if anthropic_key and (not wanted or wanted.startswith("claude-")):
        return AnthropicJsonModel(anthropic_key, model=wanted or default, timeout=timeout)
    openai_key = load_openai_key()
    if openai_key:
        model = wanted if wanted and not wanted.startswith("claude-") else OPENAI_MODEL
        return OpenAIJsonModel(openai_key, model=model, transport=transport)
    return None


def build_judge_model() -> JsonModel | None:
    return build_json_model(default=JUDGE_MODEL, timeout=JUDGE_TIMEOUT)
