"""Security guardrails for local media file access in Media Intelligence APIs.

Fail-closed by default: MEDIA_STAGING_DIR must be explicitly configured.
Prevents path traversal, symlink escapes, null-byte injection, and unsafe file types.
"""

import os
from pathlib import Path

ALLOWED_MEDIA_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".mp4",
        ".mov",
        ".mkv",
        ".webm",
        ".m4v",
        ".avi",
        ".ts",
        ".flv",
        ".wav",
        ".mp3",
        ".m4a",
    }
)


class MediaPathError(ValueError):
    """Raised when a requested media path violates staging or safety rules."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def get_staging_dir() -> Path | None:
    """Return the explicitly configured staging directory, or None if unset."""
    raw = os.environ.get("MEDIA_STAGING_DIR", "").strip()
    if not raw:
        return None
    return Path(raw).resolve(strict=False)


def resolve_staged_media_path(raw_media_path: str, staging_dir: Path | None = None) -> Path:
    """Validate and resolve a requested media path strictly within staging_dir.

    Raises MediaPathError with an appropriate HTTP status code on any violation.
    """
    if staging_dir is None:
        staging_dir = get_staging_dir()
    if staging_dir is None:
        raise MediaPathError(
            "MEDIA_STAGING_DIR is not configured; local media analysis is disabled.",
            status_code=503,
        )

    if not raw_media_path or "\x00" in raw_media_path:
        raise MediaPathError("Invalid media_path.", status_code=400)

    root = staging_dir.resolve(strict=False)
    if not root.exists() or not root.is_dir():
        raise MediaPathError(
            "Configured MEDIA_STAGING_DIR does not exist or is not a directory.",
            status_code=503,
        )

    requested = Path(raw_media_path)
    # Reject explicit parent-directory traversal tokens early
    if ".." in requested.parts:
        raise MediaPathError("Path traversal is not permitted.", status_code=403)

    candidate = requested if requested.is_absolute() else (root / requested)

    # Check lexical path containment before and after resolving symlinks
    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise MediaPathError(
            "Requested path is outside MEDIA_STAGING_DIR.",
            status_code=403,
        ) from exc

    if resolved.suffix.lower() not in ALLOWED_MEDIA_EXTENSIONS:
        raise MediaPathError(
            f"Unsupported media file extension: {resolved.suffix or '(none)'}.",
            status_code=400,
        )

    if not resolved.exists():
        raise MediaPathError("Staged media file not found.", status_code=404)

    if not resolved.is_file():
        raise MediaPathError("Requested media path is not a regular file.", status_code=400)

    return resolved
