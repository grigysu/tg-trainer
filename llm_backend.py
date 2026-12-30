"""Local LLM backend.

llama.cpp's `llama-server` and vLLM both offer the OpenAI chat format, so the only
difference between them is LLM_BASE_URL in .env. Everything else in the project
calls `generate(messages, temperature, max_tokens)` and knows nothing about servers.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass

import httpx

from config import Settings


class LLMError(Exception):
    """The local model did not answer; the message is safe to show to the user."""


class AnswerCutOff(LLMError):
    """The answer reached the token limit. `text` is the part that was written."""

    def __init__(self, text: str):
        super().__init__("The model's answer was cut off by the token limit.")
        self.text = text


@dataclass
class CallStats:
    label: str
    seconds: float
    prompt_tokens: int
    completion_tokens: int


def _keep_formulas(text: str) -> str:
    """In JSON, the start of \\frac or \\rho is read as a control character, which destroys the formula."""
    commands = "frac|forall|beta|begin|bar|theta|times|tau|text|tfrac|rho|right|nabla|neq|nu"
    return re.sub(rf"(?<!\\)\\(?=(?:{commands})(?![a-z]))", r"\\\\", text)


class LocalLLM:
    def __init__(self, settings: Settings):
        self.base_url = settings.llm_base_url
        self.model = settings.llm_model
        self.context_tokens = settings.llm_context
        headers = {"Authorization": f"Bearer {settings.llm_api_key}"} if settings.llm_api_key else {}
        self._client = httpx.AsyncClient(timeout=settings.llm_timeout, headers=headers)
        self._slots = asyncio.Semaphore(settings.llm_parallel)  # never more requests than server slots
        self.calls: list[CallStats] = []

    async def generate(
        self,
        messages: list[dict],
        temperature: float = 0.3,
        max_tokens: int = 1024,
        schema: dict | None = None,
        label: str = "",
    ) -> str:
        """Return the model's reply. With `schema`, the server forces matching JSON."""
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            # Thinking text would use up the token limit before the answer starts.
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": label or "answer", "schema": schema, "strict": True},
            }
        async with self._slots:
            started = time.perf_counter()
            try:
                reply = await self._client.post(f"{self.base_url}/chat/completions", json=payload)
            except httpx.TimeoutException as exc:
                raise LLMError("The local model took too long to answer.") from exc
            except httpx.HTTPError as exc:
                raise LLMError("The local model server is not running or cannot be reached.") from exc
            seconds = time.perf_counter() - started

        if reply.status_code != 200:
            raise LLMError(f"The local model server returned an error ({reply.status_code}): {reply.text[:200]}")
        data = reply.json()
        usage = data.get("usage") or {}
        self.calls.append(
            CallStats(label, seconds, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        )
        choice = data["choices"][0]
        text = (choice["message"].get("content") or "").strip()
        if choice.get("finish_reason") == "length":
            raise AnswerCutOff(text)
        return text

    async def generate_json(
        self, messages: list[dict], schema: dict, temperature: float = 0.3, max_tokens: int = 2048, label: str = ""
    ) -> dict:
        """Like `generate`, but parsed. One retry, because small models sometimes ramble."""
        last: Exception | None = None
        for attempt in range(2):
            try:
                text = await self.generate(messages, temperature + 0.2 * attempt, max_tokens, schema, label)
                return json.loads(_keep_formulas(text))
            except (json.JSONDecodeError, LLMError) as exc:
                last = exc
                if isinstance(exc, LLMError) and not isinstance(exc, AnswerCutOff):
                    raise
        if isinstance(last, LLMError):
            raise last
        raise LLMError("The model did not return valid JSON.") from last

    async def is_ready(self) -> bool:
        try:
            reply = await self._client.get(f"{self.base_url}/models", timeout=5)
            return reply.status_code == 200
        except httpx.HTTPError:
            return False

    async def can_see(self) -> bool:
        """True when the server was started with a picture reader (llama.cpp: --mmproj)."""
        try:
            reply = await self._client.get(f"{self.base_url.removesuffix('/v1')}/props", timeout=5)
            return bool(reply.json()["modalities"]["vision"])
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return False

    async def close(self) -> None:
        await self._client.aclose()
