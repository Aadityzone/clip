"""Replaceable semantic embedding providers for transcript topic transitions."""

from collections.abc import Sequence
from importlib import import_module
from typing import Protocol, cast

from app.discovery.schemas import NarrativeArc, TranscriptSpan


class TranscriptEmbeddingProvider(Protocol):
    """Provide semantic vectors without owning transcript generation or final ranking."""

    @property
    def provider_id(self) -> str: ...

    def encode(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...


class NarrativeArcProvider(Protocol):
    """Find story setup/payoff links across transcript windows and return provenance."""

    @property
    def provider_id(self) -> str: ...

    def detect(self, spans: Sequence[TranscriptSpan]) -> Sequence[NarrativeArc]: ...


class SentenceTransformerEmbeddingProvider:
    """Explicitly loaded local SentenceTransformers adapter.

    Construction loads the configured model and may retrieve model weights. The
    package is optional and is never imported or downloaded by the baseline path.
    """

    def __init__(self, model_id: str = "sentence-transformers/all-MiniLM-L6-v2") -> None:
        try:
            module = import_module("sentence_transformers")
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError(
                "Install the AI service 'discovery' extra to enable semantic embeddings."
            ) from exc
        sentence_transformer = cast(type, module.SentenceTransformer)
        self._model_id = model_id
        self._model = sentence_transformer(model_id)

    @property
    def provider_id(self) -> str:
        return self._model_id

    def encode(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        vectors = self._model.encode(
            list(texts),
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return cast(Sequence[Sequence[float]], vectors.tolist())
