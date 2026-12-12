"""OpenRouter through the OpenAI-compatible API. Other OpenAI-compatible hosts work too."""

from __future__ import annotations

import time

from openai import APIStatusError, OpenAI

from tailor.llm.base import LLMError, Message


class OpenAICompatibleProvider:
    name = "openrouter"

    def __init__(self, api_key: str, base_url: str, model: str, *, temperature: float = 0,
                 seed: int | None = None, timeout: float = 90):
        if not api_key:
            raise LLMError("No API key. Put OPENROUTER_API_KEY=... in .env.")
        self.model = model
        self.temperature = temperature
        self.seed = seed
        # A generic app name only; nothing about the user goes in headers.
        self.client = OpenAI(api_key=api_key, base_url=base_url, timeout=timeout,
                             default_headers={"X-Title": "Resume Tailor"})
        self._json_mode = True  # turned off if the model rejects response_format

    def complete(self, step: str, messages: list[Message]) -> str:
        kwargs = dict(model=self.model, messages=messages, temperature=self.temperature)
        if self.seed is not None:
            kwargs["seed"] = self.seed
        for attempt in range(4):
            try:
                if self._json_mode:
                    kwargs["response_format"] = {"type": "json_object"}
                else:
                    kwargs.pop("response_format", None)
                resp = self.client.chat.completions.create(**kwargs)
                content = resp.choices[0].message.content if resp.choices else None
                if not content:
                    raise LLMError(f"{step}: empty reply from {self.model}")
                return content
            except APIStatusError as e:
                if e.status_code == 400 and self._json_mode:
                    self._json_mode = False  # model does not support JSON mode; ask in the prompt only
                    continue
                if e.status_code == 429 and attempt < 3:
                    time.sleep(2 ** attempt * 3)  # free models are rate-limited
                    continue
                raise LLMError(f"{step}: {self.model} returned {e.status_code}: {e.message}") from e
        raise LLMError(f"{step}: gave up after retries")


def make_provider(settings):
    if settings.provider in ("openrouter", "openai-compatible"):
        return OpenAICompatibleProvider(
            settings.api_key or "", settings.base_url, settings.model,
            temperature=settings.temperature, seed=settings.seed, timeout=settings.timeout_seconds,
        )
    raise LLMError(f"Unknown provider {settings.provider!r}. Add it in tailor/llm/.")


def check_connection(settings, list_free: bool = False) -> int:
    """Print whether the key works, whether the model exists, and free model options."""
    if not settings.api_key:
        print("OPENROUTER_API_KEY is not set in .env.")
        return 1
    client = OpenAI(api_key=settings.api_key, base_url=settings.base_url,
                    default_headers={"X-Title": "Resume Tailor"})
    try:
        ids = sorted(m.id for m in client.models.list())
    except Exception as e:  # noqa: BLE001 - report any failure plainly
        print(f"Could not list models: {e}")
        return 1
    free = [i for i in ids if i.endswith(":free")]
    nemotron = [i for i in free if "nemotron" in i.lower()]
    print(f"Models visible to this key: {len(ids)} ({len(free)} free)")
    print("Free Nemotron models: " + (", ".join(nemotron) if nemotron else "none found"))
    if list_free:
        for i in free:
            print(f"  {i}")
    if settings.model not in ids:
        print(f"Configured model {settings.model!r} is NOT available. Set llm.model in config/settings.toml.")
        return 1
    print(f"Configured model {settings.model!r} is available. Sending a test request...")
    try:
        provider = make_provider(settings)
        reply = provider.complete("check", [
            {"role": "system", "content": "Reply with JSON only."},
            {"role": "user", "content": 'Return {"ok": true}'},
        ])
    except LLMError as e:
        print(f"Test request failed: {e}")
        return 1
    print(f"Reply: {reply[:120]}")
    return 0
