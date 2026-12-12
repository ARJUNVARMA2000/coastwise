from __future__ import annotations

import asyncio
import hashlib
import json
import random
import time
from email.utils import parsedate_to_datetime

import httpx


class ModelError(RuntimeError):
    pass


class RateLimited(ModelError):
    """HTTP 429: rejected before generation, so nothing was billed."""


def retry_delay(header: str | None, attempt: int) -> float:
    """Retry-After may be a delay in seconds or an HTTP date."""
    if header:
        try:
            if header.strip().isdigit():
                return float(header)
            return max(0.0, parsedate_to_datetime(header).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            pass
    return 2 ** attempt + random.uniform(0, 0.5)


class OpenRouter:
    """Small HTTP adapter. Credentials never enter run metadata or request logs."""

    def __init__(self, api_key: str, model: str, provider: str = "", max_usd: float = 1.0,
                 max_tokens: int = 4000, max_total_tokens: int = 150000,
                 transport=None, max_attempts: int = 3, timeout_seconds: int = 120,
                 capture_responses: bool = False, ledger=None):
        self.api_key, self.model, self.provider = api_key, model, provider
        self.max_usd, self.max_tokens = max_usd, max_tokens
        self.max_total_tokens = max_total_tokens
        self.spent = 0.0
        self.reserved = 0.0
        self.tokens = 0
        self.logs: list[dict] = []
        self.pricing: dict | None = None
        if not 1 <= max_attempts <= 3:
            raise ValueError("max_attempts must be between 1 and 3")
        self.max_attempts = max_attempts
        self.retry_at = 0.0
        self.deadline = float("inf")
        self.request_limit = None
        self.dispatched = 0
        self.on_rate_limit = None
        self.ledger = ledger
        self.capture_responses = capture_responses
        self.responses: list[dict] = []
        self.http = httpx.AsyncClient(base_url="https://openrouter.ai/api/v1/", timeout=timeout_seconds,
                                     transport=transport)

    async def close(self):
        await self.http.aclose()
        self.api_key = ""

    async def models(self) -> list[dict]:
        resp = await self.http.get("models")
        resp.raise_for_status()
        return resp.json()["data"]

    async def check_key(self):
        """The model catalog is public, so it cannot catch a bad key. Ask about the key itself before any
        report text is sent. Only a clear rejection stops the run."""
        checked = await self.http.get("key", headers={"Authorization": f"Bearer {self.api_key}"})
        if checked.status_code == 401:
            raise ModelError("OpenRouter rejected the API key (HTTP 401). Ask the key owner to check it.")
        if checked.status_code == 402 or (checked.is_success and checked.json()["data"].get("limit_remaining") == 0):
            raise ModelError("OpenRouter credits are exhausted. Contact the key owner before starting another extraction.")

    async def preflight(self, tools: bool = False):
        if not self.api_key:
            raise ModelError("Add an OpenRouter API key or configure OPENROUTER_API_KEY on the server.")
        catalog = await self.models()
        selected = next((m for m in catalog if m["id"] == self.model), None)
        if selected is None:
            raise ModelError("Model not found in the OpenRouter catalog. Refresh models and select an exact ID.")
        supported = set(selected.get("supported_parameters", []))
        if not ({"response_format", "structured_outputs"} & supported):
            raise ModelError("Selected model does not advertise structured output support.")
        if tools and "tools" not in supported:
            raise ModelError("Method B with loop requires a model that supports tools.")
        self.pricing = selected.get("pricing")
        if not self.pricing or any(self.pricing.get(k) is None for k in ("prompt", "completion")):
            raise ModelError("Model pricing is unavailable, so the run's cost cap cannot be checked.")
        # Explicit temperature only when supported; unsupported parameters must not be ignored.
        self.temperature_supported = "temperature" in supported
        self.reasoning_supported = "reasoning" in supported or "reasoning_effort" in supported
        if getattr(self, "reasoning_effort", None) == "high" and not self.reasoning_supported:
            raise ModelError("The selected model cannot accept the required high reasoning setting.")
        if self.ledger is not None:
            await self.preflight_budget_endpoint()
        overrides = self.pricing.get("overrides", [])
        self.budget_pricing = {name: max(float(self.pricing.get(name, 0)),
            *(float(p.get(name, self.pricing.get(name, 0))) for p in overrides)) if overrides else float(self.pricing.get(name, 0))
            for name in ("prompt", "completion", "request")}

    async def preflight_budget_endpoint(self):
        """Pin a verified route and reserve for its entire possible input context."""
        response = await self.http.get(f"models/{self.model}/endpoints")
        response.raise_for_status()
        candidates = [e for e in response.json()["data"]["endpoints"] if e.get("tag") == self.provider]
        if len(candidates) != 1:
            raise ModelError("A unique OpenRouter endpoint tag is required for the durable budget")
        endpoint = candidates[0]
        if "structured_outputs" not in endpoint.get("supported_parameters", []):
            raise ModelError("The pinned OpenRouter endpoint does not advertise JSON Schema support")
        self.pricing = endpoint["pricing"]
        self.context_length = int(endpoint["context_length"])
        if self.context_length < self.max_tokens or not all(k in self.pricing for k in ("prompt", "completion")):
            raise ModelError("The pinned endpoint lacks a usable context or pricing bound")

    async def call(self, messages: list[dict], schema: dict | None = None,
                   tools: list[dict] | None = None) -> dict:
        if self.pricing is None:
            raise ModelError("Run preflight before making a model request")
        body = {"model": self.model, "messages": messages, "max_tokens": self.max_tokens,
                "provider": {"require_parameters": True, "allow_fallbacks": False},
                "stream": False}
        if self.provider:
            body["provider"]["only"] = [self.provider]
        # Anthropic thinking controls its own temperature.
        high_reasoning = getattr(self, "reasoning_effort", None) == "high"
        if getattr(self, "temperature_supported", False) and not (high_reasoning and self.model.startswith("anthropic/")):
            body["temperature"] = 0
        if getattr(self, "reasoning_effort", None) and getattr(self, "reasoning_supported", False):
            body["reasoning"] = {"enabled": False} if self.reasoning_effort == "none" else {"effort": self.reasoning_effort}
        if schema is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "inspection_extraction", "strict": True, "schema": schema}}
        if tools:
            body["tools"] = tools
        # UTF-8 byte length is a conservative token allowance, including schema/tool payload.
        allowance = len(json.dumps(body).encode()) + self.max_tokens
        prices = getattr(self, "budget_pricing", self.pricing)
        if self.ledger is not None or high_reasoning:
            # OpenRouter's routing limits are in dollars per million tokens, except per request.
            body["provider"]["max_price"] = {
                "prompt": float(prices["prompt"]) * 1_000_000,
                "completion": float(prices["completion"]) * 1_000_000,
                "request": float(prices.get("request", 0)),
            }
        if self.ledger is not None:
            # Cached input can also be billed. Use the higher published per-token rate.
            prompt_rate = max(float(tier.get(key, 0)) for tier in (self.pricing, *self.pricing.get("overrides", []))
                              for key in ("prompt", "input_cache_read", "input_cache_write"))
            estimate = self.context_length * prompt_rate + self.max_tokens * prices["completion"] + prices["request"]
        else:
            estimate = ((allowance - self.max_tokens) * float(prices["prompt"]) +
                        self.max_tokens * float(prices["completion"]) + float(prices.get("request", 0)))
        stage = getattr(self, "stage", None)
        for attempt in range(self.max_attempts):
            # Chunks share one client. Space out callers leaving a cooldown, without holding a reservation.
            while True:
                if self.request_limit is not None and self.dispatched >= self.request_limit:
                    raise ModelError("Request limit reached" + (" after HTTP 429." if attempt else "."))
                now = time.monotonic()
                if self.retry_at <= now:
                    break
                if self.retry_at >= self.deadline:
                    raise RateLimited("HTTP 429. The provider's wait exceeds the remaining run time.")
                await asyncio.sleep(self.retry_at - now)
            if self.retry_at and now - self.retry_at < 0.25:
                self.retry_at = now + 0.25
            if self.reserved + estimate > self.max_usd or self.tokens + allowance > self.max_total_tokens:
                raise ModelError("Run budget reached. Raise the cap or use fewer pages/output tokens.")
            started = time.monotonic()
            entry = {"model_requested": self.model, "provider_requested": self.provider or None,
                     "attempt": attempt + 1, "reserved_usd": estimate}
            if stage:
                entry["stage"] = stage
            if "reasoning" in body:
                entry["reasoning"] = body["reasoning"]
            reservation = None
            if self.ledger is not None:
                fingerprint = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
                reservation = self.ledger.reserve(estimate, entry, fingerprint)
                entry["ledger_attempt_id"] = reservation
            self.dispatched += 1
            self.reserved += estimate
            self.tokens += allowance
            try:
                resp = await self.http.post("chat/completions", json=body, headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "X-OpenRouter-Title": "Coastwise inspection workbench"})
                entry["http_status"] = resp.status_code
                if resp.status_code == 429:
                    # No generation happened, so this attempt's reservation is released.
                    self.reserved -= estimate
                    self.tokens -= allowance
                    if self.max_attempts > 1:
                        delay = retry_delay(resp.headers.get("Retry-After"), attempt)
                        self.retry_at = max(self.retry_at, time.monotonic() + delay)
                    entry.update(reserved_usd=0.0, usage={"cost": 0.0}, error="HTTP 429")
                    if attempt + 1 >= self.max_attempts:
                        raise RateLimited(f"OpenRouter returned HTTP 429. Reached the {self.max_attempts}-attempt limit.")
                    if self.on_rate_limit:
                        self.on_rate_limit(attempt + 2)
                    continue
                if resp.status_code == 402:
                    raise ModelError("OpenRouter reported insufficient credits (HTTP 402). Contact the key owner.")
                if resp.is_error:
                    raise ModelError(f"OpenRouter returned HTTP {resp.status_code}. Check model/provider, credits, and key.")
                data = resp.json()
                if self.capture_responses:
                    self.responses.append(data)
                if "error" in data or not data.get("choices"):
                    raise ModelError("OpenRouter returned an error or no completion")
                entry.update({"generation_id": data.get("id"), "model_returned": data.get("model"),
                              "provider_returned": data.get("provider"), "usage": data.get("usage", {})})
                cost = data.get("usage", {}).get("cost")
                if cost is not None:
                    self.spent += float(cost)
                    self.reserved += float(cost) - estimate
                choice = data["choices"][0]
                entry["finish_reason"] = choice.get("finish_reason")
                if choice.get("finish_reason") in ("length", "content_filter", "error"):
                    raise ModelError(f"Completion stopped with {choice['finish_reason']}; partial data was not accepted")
                message = choice.get("message", {})
                if message.get("refusal"):
                    raise ModelError("The model refused this request")
                return message
            except httpx.TransportError as exc:
                entry["error"] = type(exc).__name__
                # An interrupted response may already have been billed.
                raise ModelError("OpenRouter connection failed. Billing is unknown, so this request was not repeated.") from exc
            finally:
                entry["seconds"] = round(time.monotonic() - started, 3)
                self.logs.append(entry)
                if reservation is not None:
                    self.ledger.settle(reservation, entry)
        raise ModelError("OpenRouter request failed")


def parse_completion(message: dict) -> dict:
    content = message.get("content")
    if not isinstance(content, str):
        raise ModelError("The model did not return a JSON object")
    try:
        value = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ModelError("The model returned invalid JSON") from exc
    if not isinstance(value, dict):
        raise ModelError("The model returned JSON that was not an object")
    return value
