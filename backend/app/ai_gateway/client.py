"""The model client, and the one place in the whole application that is allowed to talk
to OpenAI.

Everything goes through the module-level factory `get_client()`, so tests monkeypatch
`app.ai_gateway.client.get_client` (or `gateway.get_client`) with a stub and nothing
ever touches the network.
"""

from __future__ import annotations

from typing import Protocol

from app.core.config import get_settings


class ModelClient(Protocol):
    """The narrow surface the gateway needs. A stub only has to implement these two."""

    def complete(self, *, system: str, user: str, model: str, timeout: float) -> str:
        """Return the model's reply as a JSON string."""

    def embed(self, *, text: str, model: str, timeout: float) -> list[float]:
        """Return one embedding vector."""


class OpenAIClient:
    """Thin wrapper over the OpenAI SDK. Constructed only when a key is configured."""

    def __init__(self, api_key: str) -> None:
        from openai import OpenAI  # imported lazily: the package is optional offline

        self._client = OpenAI(api_key=api_key)

    def complete(self, *, system: str, user: str, model: str, timeout: float) -> str:
        reply = self._client.chat.completions.create(
            model=model,
            timeout=timeout,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        )
        return reply.choices[0].message.content or ""

    def embed(self, *, text: str, model: str, timeout: float) -> list[float]:
        reply = self._client.embeddings.create(model=model, input=text, timeout=timeout)
        return list(reply.data[0].embedding)


def get_client() -> ModelClient | None:
    """The live client, or None when AI is switched off or no key is configured.

    None means "use the fallback": the gateway never raises just because AI is off.
    """
    settings = get_settings()
    if not settings.ai_enabled or not settings.openai_api_key:
        return None
    return OpenAIClient(settings.openai_api_key)
