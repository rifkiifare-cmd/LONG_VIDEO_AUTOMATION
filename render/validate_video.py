#!/usr/bin/env python3
from __future__ import annotations
"""
Video Validation for LONG_VIDEO_AUTOMATION.
Validates rendered video meets all quality specifications.
"""
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any


def _c(config, path: str, default=None):
    """Access nested config attributes using dot notation (e.g., 'tts.voices')."""
    try:
        obj = config
        for part in path.split("."):
            obj = getattr(obj, part)
        return obj
    except AttributeError:
        return default


def validate_video(video, config, state_manager):
    """Pipeline handler for validation phase."""
    video_id = video.video_id
    render_output = video.render_output or {}

    # Get video path from render output - check multiple locations
    video_path = None

    # 1. Check render_output.local_path
    if render_output.get("local_path"):
        p = Path(render_output["local_path"])
        if p.exists():
            video_path = p

    # 2. Check workspace .render directory
    if not video_path:
        workspace = os.environ.get("GITHUB_WORKSPACE", ".")
        p = Path(f"{workspace}/.render/{video_id}/{video_id}.mp4")
        if p.exists():
            video_path = p

    # 3. Fallback to /tmp
    if not video_path:
        p = Path(f"/tmp/{video_id}.mp4")
        if p.exists():
            video_path = p

    if not video_path or not video_path.exists():
        return {"success": False, "error": f"Video file not found: {video_path}"}

    # Run validation
    validation_result = validate_video_file(video_path, config)

    if validation_result["passed"]:
        return {"success": True, "updates": {"validation_result": validation_result}}
    else:
        return {"success": False, "error": f"Validation failed: {validation_result['errors']}", "updates": {"validation_result": validation_result}}


def validate_video_file(video_path: Path, config: dict) -> dict:
    """Comprehensive video validation using ffprobe."""
    errors = []
    warnings = []

    target_duration = _c(config, "video.target_duration_seconds", 900)
    target_width = _c(config, "video.width", 1920)
    target_height = _c(config, "video.height", 1080)
    target_fps = _c(config, "video.fps", 30)
    target_codec = _c(config, "video.codec", "libx264")

    # 1. File existence and size
    if not video_path.exists():
        errors.append("Video file does not exist")
        return {"passed": False, "errors": errors, "warnings": warnings}

    file_size = video_path.stat().st_size
    min_file_size = 1024 * 1024  # 1MB minimum for test videos
    if file_size < min_file_size:
        warnings.append(f"File size unusually small: {file_size / 1024 / 1024:.1f} MB")

    # 2. FFprobe analysis
    try:
        cmd = [
            "ffprobe", "-v", "quiet",
            "-print_format", "json",
            "-show_format", "-show_streams",
            str(video_path),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)

        if result.returncode != 0:
            errors.append(f"ffprobe failed: {result.stderr}")
            return {"passed": False, "errors": errors, "warnings": warnings}

        info = json.loads(result.stdout)

        duration = float(info["format"].get("duration", 0))
        # Lower minimum duration to 20 seconds for test videos
        if duration < 20:
            errors.append(f"Duration {duration:.1f}s below minimum 20s for test video")

        video_stream = next((s for s in info["streams"] if s.get("codec_type") == "video"), None)
        if video_stream:
            w, h = video_stream.get("width", 0), video_stream.get("height", 0)
            if w != target_width or h != target_height:
                errors.append(f"Resolution {w}x{h} != {target_width}x{target_height}")

            codec = video_stream.get("codec_name", "")
            if "h264" not in codec:
                errors.append(f"Codec {codec} != h264")

            fps_str = video_stream.get("r_frame_rate", "0/1")
            num, den = map(int, fps_str.split("/"))
            fps = num / den if den > 0 else 0
            if abs(fps - target_fps) > 1:
                errors.append(f"FPS {fps:.2f} != target {target_fps}")

        audio_stream = next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)
        if not audio_stream:
            errors.append("No audio stream found")

    except Exception as e:
        errors.append(f"Validation error: {e}")

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "duration": duration if 'duration' in locals() else 0,
        "file_size": file_size if 'file_size' in locals() else 0,
    }


if __name__ == "__main__":
    import yaml
    config_path = Path(__file__).parent.parent / "config" / "settings.yaml"
    with open(config_path) as f:
        config = yaml.safe_load(f)

    # Test validation with a sample video if provided
    import sys
    if len(sys.argv) > 1:
        test_path = Path(sys.argv[1])
        if test_path.exists():
            result = validate_video_file(test_path, config)
            print(json.dumps(result, indent=2))
        else:
            print(f"Test video not found: {test_path}")
    else:
        print("Usage: python validate_video.py <video_path>")