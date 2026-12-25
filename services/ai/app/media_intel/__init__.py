"""Clip Finder Media Intelligence subsystem (Agent 1).

Converts real long-form video files into synchronized, provenance-tracked
MediaTimelineV1 representations without fabricating missing ML outputs.
"""

from app.media_intel.pipeline import AnalysisConfig, MediaIntelligencePipeline
from app.media_intel.schema import SCHEMA_VERSION, MediaTimelineV1

__all__ = [
    "AnalysisConfig",
    "MediaIntelligencePipeline",
    "MediaTimelineV1",
    "SCHEMA_VERSION",
]
