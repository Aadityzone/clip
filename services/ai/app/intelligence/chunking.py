"""Timestamp-preserving transcript chunking for retrieval."""

from dataclasses import dataclass

from app.media_intel.schema import TranscriptSegment


@dataclass(frozen=True)
class TranscriptChunk:
    chunk_id: str
    segment_ids: tuple[str, ...]
    start_ms: int
    end_ms: int
    text: str
    speaker_ids: tuple[str, ...]
    language: str | None


def chunk_transcript(
    segments: list[TranscriptSegment], *, target_ms: int = 45_000, overlap_ms: int = 8_000
) -> list[TranscriptChunk]:
    """Group nearby transcript segments while preserving exact source intervals.

    Windows end at segment boundaries. Overlap is approximate by whole segments and never
    changes or synthesizes text/timestamps. Empty/invalid transcript segments are ignored.
    """
    if target_ms <= 0 or overlap_ms < 0 or overlap_ms >= target_ms:
        raise ValueError("require target_ms > overlap_ms >= 0")
    ordered = sorted(
        (item for item in segments if item.text.strip() and item.end_ms > item.start_ms),
        key=lambda item: (item.start_ms, item.end_ms, item.segment_id),
    )
    chunks: list[TranscriptChunk] = []
    index = 0
    while index < len(ordered):
        start_index = index
        window_start = ordered[index].start_ms
        end_index = index + 1
        while end_index < len(ordered) and ordered[end_index].end_ms - window_start <= target_ms:
            end_index += 1
        selected = ordered[start_index:end_index]
        ids = tuple(segment.segment_id for segment in selected)
        chunks.append(
            TranscriptChunk(
                chunk_id=f"chunk:{ids[0]}:{ids[-1]}",
                segment_ids=ids,
                start_ms=selected[0].start_ms,
                end_ms=selected[-1].end_ms,
                text=" ".join(segment.text.strip() for segment in selected),
                speaker_ids=tuple(sorted({s.speaker_id for s in selected if s.speaker_id})),
                language=next((s.language for s in selected if s.language), None),
            )
        )
        if end_index >= len(ordered):
            break
        threshold = selected[-1].end_ms - overlap_ms
        next_index = next(
            (i for i in range(start_index + 1, end_index) if ordered[i].start_ms >= threshold),
            end_index,
        )
        index = max(start_index + 1, next_index)
    return chunks
