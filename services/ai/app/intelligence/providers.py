"""Replaceable intelligence model protocols and an opt-in hosted embedding adapter."""

from collections.abc import Sequence
from typing import Protocol

import httpx


class EmbeddingProvider(Protocol):
    name: str
    model: str
    dimensions: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class ContextAssessmentProvider(Protocol):
    name: str
    model: str

    def assess(
        self, *, candidate: dict[str, object], evidence: list[dict[str, object]]
    ) -> dict[str, object]: ...


class ProviderUnavailable(RuntimeError):
    """Raised when a real provider is not configured or returns unusable output."""


class OpenAIEmbeddingProvider:
    """OpenAI embeddings adapter. Opt-in; never called unless explicitly configured."""

    name = "openai"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "text-embedding-3-small",
        dimensions: int = 1536,
        timeout_sec: float = 30,
    ) -> None:
        if not api_key:
            raise ProviderUnavailable("OPENAI_API_KEY is required for hosted embeddings")
        self.api_key = api_key
        self.model = model
        self.dimensions = dimensions
        self.timeout_sec = timeout_sec

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        response = httpx.post(
            "https://api.openai.com/v1/embeddings",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={"model": self.model, "input": list(texts), "dimensions": self.dimensions},
            timeout=self.timeout_sec,
        )
        response.raise_for_status()
        payload = response.json()
        data = sorted(payload.get("data", []), key=lambda item: item.get("index", -1))
        vectors = [item.get("embedding") for item in data]
        if len(vectors) != len(texts) or any(
            not isinstance(vector, list)
            or len(vector) != self.dimensions
            or any(not isinstance(value, (int, float)) for value in vector)
            for vector in vectors
        ):
            raise ProviderUnavailable("embedding provider returned invalid vector output")
        return vectors
