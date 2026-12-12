"""A stand-in provider for tests. It records every request it receives."""

from __future__ import annotations

import json
from typing import Callable

from tailor.llm.base import Message

Responder = Callable[[str, list[Message]], object]


class FakeProvider:
    name = "fake"

    def __init__(self, responder: Responder | dict[str, object], model: str = "fake-model"):
        self.model = model
        self._responder = responder
        self.requests: list[tuple[str, list[Message]]] = []

    def complete(self, step: str, messages: list[Message]) -> str:
        self.requests.append((step, messages))
        if callable(self._responder):
            reply = self._responder(step, messages)
        else:
            reply = self._responder[step]
            if callable(reply):
                reply = reply(step, messages)
        return reply if isinstance(reply, str) else json.dumps(reply)

    def payloads(self, step: str) -> list[str]:
        """Everything sent for one step, as one string per request."""
        return ["\n".join(m["content"] for m in msgs) for s, msgs in self.requests if s == step]
