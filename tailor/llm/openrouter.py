"""OpenRouter through the OpenAI-compatible API. Other OpenAI-compatible hosts work too."""

from __future__ import annotations

import time

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI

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
                raise LLMError(plain_status(e.status_code, self.model, e.message)) from e
            except APITimeoutError as e:
                if attempt < 1:
                    continue
                raise LLMError(f"OpenRouter did not answer in time (model {self.model}). It may be busy; "
                               f"try again in a minute.") from e
            except APIConnectionError as e:
                raise LLMError("Could not reach OpenRouter. Check your internet connection and try again.") from e
        raise LLMError(f"{self.model} is rate-limited right now (free models often are). "
                       f"Wait a minute and try again, or pick another model in config/settings.toml.")


def plain_status(code: int, model: str, detail: str = "") -> str:
    """A sentence a person can act on, for an HTTP error from OpenRouter."""
    if code == 401:
        return "OpenRouter rejected the API key. Check OPENROUTER_API_KEY in .env, then restart the app."
    if code == 402:
        return (f"Your OpenRouter account has no credit for {model}. Add credit, or choose a free model "
                f"(ending in :free) in config/settings.toml. `tailor check-llm --list-free` lists them.")
    if code == 403:
        return f"OpenRouter refused the request for {model} (403). The prompt may have been flagged; try again."
    if code == 404:
        return (f"The model {model} is not available on OpenRouter. Pick another in config/settings.toml; "
                f"`tailor check-llm --list-free` lists free ones.")
    if code == 429:
        return (f"{model} is rate-limited right now (free models often are). Wait a minute and try again, "
                f"or pick another model in config/settings.toml.")
    if code >= 500:
        return f"OpenRouter or the model provider had a problem ({code}). Try again in a minute."
    return f"OpenRouter returned an error ({code}) for {model}: {detail}"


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
