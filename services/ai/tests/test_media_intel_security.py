"""Security tests for Media Intelligence staging path restrictions."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.media_intel.security import MediaPathError, resolve_staged_media_path


def _create_tiny_mp4(path: Path) -> Path:
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=#111111:s=160x120:r=24:d=1",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(path),
    ]
    subprocess.run(cmd, check=True)
    return path


def test_fails_closed_when_staging_dir_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MEDIA_STAGING_DIR", raising=False)
    with pytest.raises(MediaPathError) as exc_info:
        resolve_staged_media_path("sample.mp4")
    assert exc_info.value.status_code == 503


def test_rejects_path_traversal(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    with pytest.raises(MediaPathError) as exc_info:
        resolve_staged_media_path("../secret.mp4", staging_dir=staging)
    assert exc_info.value.status_code == 403


def test_rejects_absolute_path_outside_staging_root(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"data")
    with pytest.raises(MediaPathError) as exc_info:
        resolve_staged_media_path(str(outside), staging_dir=staging)
    assert exc_info.value.status_code == 403


def test_rejects_null_byte_in_path(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    with pytest.raises(MediaPathError) as exc_info:
        resolve_staged_media_path("video.mp4\x00.txt", staging_dir=staging)
    assert exc_info.value.status_code == 400


def test_rejects_unsupported_file_extensions(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    for name in ("secrets.env", "script.py", "notes.txt"):
        (staging / name).write_text("x", encoding="utf-8")
        with pytest.raises(MediaPathError) as exc_info:
            resolve_staged_media_path(name, staging_dir=staging)
        assert exc_info.value.status_code == 400


def test_rejects_symlink_escape(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"outside")
    link = staging / "escape.mp4"
    try:
        os.symlink(outside, link)
    except OSError:
        pytest.skip("OS policy does not permit creating symlinks without elevation.")
    with pytest.raises(MediaPathError) as exc_info:
        resolve_staged_media_path("escape.mp4", staging_dir=staging)
    assert exc_info.value.status_code == 403


def test_missing_valid_extension_inside_staging_returns_404(tmp_path: Path) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    with pytest.raises(MediaPathError) as exc_info:
        resolve_staged_media_path("missing.mp4", staging_dir=staging)
    assert exc_info.value.status_code == 404


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg required")
def test_api_allows_valid_staged_media_and_blocks_traversal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    _create_tiny_mp4(staging / "valid.mp4")
    monkeypatch.setenv("MEDIA_STAGING_DIR", str(staging))

    client = TestClient(app)
    ok = client.post(
        "/api/v1/media-intel/analyze",
        json={"project_id": "p1", "source_id": "s1", "media_path": "valid.mp4"},
    )
    assert ok.status_code == 200
    assert ok.json()["schema_version"] == "media_timeline.v1"

    blocked = client.post(
        "/api/v1/media-intel/analyze",
        json={"project_id": "p1", "source_id": "s1", "media_path": "../outside.mp4"},
    )
    assert blocked.status_code == 403
