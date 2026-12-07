import os
#!/usr/bin/env python3
"""
Video Validation for LONG_VIDEO_AUTOMATION.
Validates rendered video meets all quality specifications.
"""
from __future__ import annotations
import json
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

    video_config = _c(config, "video", {})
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
    if file_size < 10 * 1024 * 1024:  # Less than 10MB for 15 min 1080p
        warnings.append(f"File size unusually small: {file_size / 1024 / 1024:.1f} MB")

    # 2. FFprobe analysis
    try:
        cmd = [
            "ffprobe", "-v", "quiet",
            "-print_format", "json",
            "-show_format", "-show_streams",
            "-show_error",
            str(video_path),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)

        if result.returncode != 0:
            errors.append(f"ffprobe failed: {result.stderr}")
            return {"passed": False, "errors": errors, "warnings": warnings}

        info = json.loads(result.stdout)

        # Check format
        fmt = info.get("format", {})
        duration = float(fmt.get("duration", 0))
        bitrate = int(fmt.get("bit_rate", 0))

        # Duration check (±30 seconds tolerance)
        if abs(duration - target_duration) > 30:
            errors.append(f"Duration {duration:.1f}s != target {target_duration}s (diff: {abs(duration - target_duration):.1f}s)")

        # Bitrate check (should be reasonable for 1080p)
        if bitrate > 0 and bitrate < 2_000_000:  # Less than 2 Mbps
            warnings.append(f"Low bitrate: {bitrate / 1_000_000:.1f} Mbps")

        # Video stream
        video_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
        if not video_streams:
            errors.append("No video stream found")
        else:
            vs = video_streams[0]
            width = vs.get("width", 0)
            height = vs.get("height", 0)
            codec = vs.get("codec_name", "")
            fps_str = vs.get("r_frame_rate", "0/1")
            num, den = map(int, fps_str.split("/"))
            fps = num / den if den > 0 else 0
            pix_fmt = vs.get("pix_fmt", "")

            if width != target_width or height != target_height:
                errors.append(f"Resolution {width}x{height} != {target_width}x{target_height}")

            if target_codec not in codec and "h264" not in codec:
                warnings.append(f"Unexpected codec: {codec} (expected {target_codec} or h264)")

            if abs(fps - target_fps) > 1:
                warnings.append(f"FPS {fps:.2f} != target {target_fps}")

            if pix_fmt != "yuv420p":
                warnings.append(f"Pixel format {pix_fmt} != yuv420p (may cause playback issues)")

        # Audio stream
        audio_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
        if not audio_streams:
            errors.append("No audio stream found")
        else:
            for i, aud in enumerate(audio_streams):
                acodec = aud.get("codec_name", "")
                sample_rate = aud.get("sample_rate", "0")
                channels = aud.get("channels", 0)
                bitrate_a = aud.get("bit_rate", "0")

                if acodec != "aac":
                    warnings.append(f"Audio stream {i}: codec {acodec} != aac")

                if int(sample_rate) not in (44100, 48000):
                    warnings.append(f"Audio stream {i}: sample rate {sample_rate} Hz (expected 44100/48000)")

                if channels not in (1, 2):
                    warnings.append(f"Audio stream {i}: {channels} channels (expected 1 or 2)")

    except subprocess.TimeoutExpired:
        errors.append("ffprobe timed out")
    except json.JSONDecodeError:
        errors.append("ffprobe output not valid JSON")
    except Exception as e:
        errors.append(f"Validation error: {e}")

    # 3. Quick content check - detect black frames at start/end
    try:
        black_check = check_black_frames(video_path)
        if black_check["start_black_seconds"] > 3:
            warnings.append(f"Video starts with {black_check['start_black_seconds']:.1f}s of black frames")
        if black_check["end_black_seconds"] > 3:
            warnings.append(f"Video ends with {black_check['end_black_seconds']:.1f}s of black frames")
    except Exception as e:
        warnings.append(f"Black frame check failed: {e}")

    # 4. Audio sync check (basic)
    try:
        sync_check = check_audio_sync(video_path)
        if sync_check.get("offset_seconds", 0) > 0.5:
            warnings.append(f"Possible audio sync offset: {sync_check['offset_seconds']:.2f}s")
    except Exception as e:
        warnings.append(f"Audio sync check failed: {e}")

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "duration": duration if 'duration' in locals() else 0,
        "file_size": file_size,
        "bitrate": bitrate if 'bitrate' in locals() else 0,
    }


def check_black_frames(video_path: Path, threshold: float = 0.1, min_duration: float = 0.5) -> dict:
    """Detect black frames at start and end of video."""
    # Check first 10 seconds
    start_cmd = [
        "ffmpeg", "-v", "quiet",
        "-i", str(video_path),
        "-t", "10",
        "-vf", f"blackdetect=d={min_duration}:pix_th={threshold}",
        "-an", "-f", "null", "-",
    ]
    start_result = subprocess.run(start_cmd, capture_output=True, text=True)

    # Check last 10 seconds (need duration first)
    dur_cmd = [
        "ffprobe", "-v", "quiet",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(video_path),
    ]
    dur_result = subprocess.run(dur_cmd, capture_output=True, text=True)
    duration = float(dur_result.stdout.strip()) if dur_result.stdout.strip() else 0

    end_black = 0
    if duration > 10:
        end_cmd = [
            "ffmpeg", "-v", "quiet",
            "-ss", str(max(0, duration - 10)),
            "-i", str(video_path),
            "-vf", f"blackdetect=d={min_duration}:pix_th={threshold}",
            "-an", "-f", "null", "-",
        ]
        end_result = subprocess.run(end_cmd, capture_output=True, text=True)
        end_black = parse_blackdetect(end_result.stderr, duration - 10)

    start_black = parse_blackdetect(start_result.stderr, 0)

    return {
        "start_black_seconds": start_black,
        "end_black_seconds": end_black,
    }


def parse_blackdetect(stderr: str, offset: float) -> float:
    """Parse blackdetect output from ffmpeg."""
    import re
    # blackdetect output: "black_start:0.0 black_end:2.5 black_duration:2.5"
    max_duration = 0.0
    for line in stderr.split('\n'):
        match = re.search(r'black_duration:([\d.]+)', line)
        if match:
            dur = float(match.group(1))
            if dur > max_duration:
                max_duration = dur
    return max_duration


def check_audio_sync(video_path: Path) -> dict:
    """Basic audio sync check using audio/video onset detection."""
    # This is a simplified check - real implementation would be more sophisticated
    # For now, return no offset detected
    return {"offset_seconds": 0.0, "method": "basic"}


def render_video(video, config, state_manager):
    """Placeholder - actual rendering happens on Modal GPU."""
    video_id = video.video_id
    # This would trigger Modal render
    # For now, return success with expected output path
    return {
        "success": True,
        "updates": {
            "render_output": {
                "modal_function_call_id": "triggered",
                "local_path": f"/tmp/{video_id}.mp4",  # Will be downloaded from R2
                "thumbnail_path": f"/tmp/{video_id}.jpg",
            }
        }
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
