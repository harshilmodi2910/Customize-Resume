"""Provider interface and the response cache.

Every LLM call in the app goes through CachedLLM. It asks for JSON, keys the
cache on everything that can change the answer (step, prompt version, model,
and the exact messages), and returns the parsed object. Same input, same
output, and no second API call.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Protocol

Message = dict[str, str]  # {"role": "system" | "user", "content": "..."}


class Provider(Protocol):
    name: str
    model: str

    def complete(self, step: str, messages: list[Message]) -> str:
        """Return the model's raw text reply. Temperature 0, JSON requested."""
        ...


class LLMError(RuntimeError):
    pass


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def parse_json_reply(text: str):
    """Parse a JSON object or array from a reply that may have fences or chatter."""
    cleaned = _FENCE_RE.sub("", text.strip())
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    # Some models think out loud first. Take the last top-level JSON value.
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = cleaned.find(opener), cleaned.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise LLMError("The model's reply could not be read (it was not the expected JSON). Try again; if it "
                   "keeps happening, pick another model in config/settings.toml.")


def cache_key(step: str, prompt_version: str, model: str, messages: list[Message]) -> str:
    payload = json.dumps(
        {"step": step, "prompt_version": prompt_version, "model": model, "messages": messages},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class CachedLLM:
    def __init__(self, provider: Provider, cache_dir: Path | None):
        self.provider = provider
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.calls = 0  # real API calls made, for tests and the audit

    @property
    def model(self) -> str:
        return self.provider.model

    def ask_json(self, step: str, prompt_version: str, messages: list[Message], *, use_cache: bool = True):
        key = cache_key(step, prompt_version, self.provider.model, messages)
        path = self.cache_dir / step / f"{key}.json" if self.cache_dir else None
        if use_cache and path and path.exists():
            return json.loads(path.read_text(encoding="utf-8"))["parsed"]

        self.calls += 1
        raw = self.provider.complete(step, messages)
        parsed = parse_json_reply(raw)
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({"model": self.provider.model, "prompt_version": prompt_version,
                            "raw": raw, "parsed": parsed}, ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
        return parsed
