"""High-recall, evidence-backed moment proposal generation."""

from app.discovery.generator import discover_candidates, discover_from_timeline
from app.discovery.schemas import DiscoveryRequest, DiscoveryResponse

__all__ = [
    "DiscoveryRequest",
    "DiscoveryResponse",
    "discover_candidates",
    "discover_from_timeline",
]
