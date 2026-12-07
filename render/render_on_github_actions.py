#!/usr/bin/env python3
"""
Fast FFmpeg-based Video Rendering for LONG_VIDEO_AUTOMATION.
Runs entirely on GitHub Actions Ubuntu runners (no GPU needed).
Uses ONLY direct FFmpeg subprocess commands (NO MoviePy, NO Manim).
Applies Ken Burns zoompan to each image for exact audio duration,
concatenates all segments, mixes background audio, burns subtitles.
Outputs valid 1080p MP4 in under 2 minutes.
"""
from __future__ import annotations
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


def _c(config, path: str, default=None):
    """Access nested config attributes using dot notation (e.g., 'video.width')."""
    try:
        obj = config
        for part in path.split("."):
            obj = getattr(obj, part)
        return obj
    except AttributeError:
        return default


def render_video_github_actions(video, config, state_manager):
    """
    Pipeline handler for render phase on GitHub Actions.
    Produces final MP4 using direct FFmpeg for Ken Burns and concatenation.
    Target: under 2 minutes render time.
    """
    video_id = video.video_id
    script = video.script or {}
    assets = video.assets or {}

    # Setup workspace (use workspace directory for persistence across retries)
    work_dir = Path(f"{os.environ.get('GITHUB_WORKSPACE', '.')}/.render/{video_id}")
    work_dir.mkdir(parents=True, exist_ok=True)
    output_path = work_dir / f"{video_id}.mp4"

    # Asset directory in workspace (persists across steps)
    asset_dir = Path(f"{os.environ.get('GITHUB_WORKSPACE', '.')}/.assets/{video_id}")
    asset_dir.mkdir(parents=True, exist_ok=True)

    try:
        print(f"[GitHub Actions] Starting fast FFmpeg render for {video_id}")

        # 1. Get narration audio path - check multiple locations
        narration_path = find_asset_file(assets.get("narration"), video_id, "narration.mp3", asset_dir)
        if not narration_path or not narration_path.exists():
            raise FileNotFoundError(f"Narration audio not found (tried: {assets.get('narration')}, {asset_dir}/narration.mp3)")

        # 2. Get subtitle path
        subtitle_path = find_asset_file(assets.get("subtitles"), video_id, "subtitles.srt", asset_dir)
        if not subtitle_path or not subtitle_path.exists():
            raise FileNotFoundError(f"Subtitle file not found (tried: {assets.get('subtitles')}, {asset_dir}/subtitles.srt)")

        # 3. Get image assets (downloaded or fallback gradients)
        image_assets = assets.get("images", [])
        if not image_assets:
            raise ValueError("No image assets available")

        # 4. Get background music path (optional)
        music_path = None
        if assets.get("music"):
            music_path = Path(assets["music"])
            if not music_path.exists():
                music_path = None
                print("WARNING: Background music file not found, proceeding without")

        # 5. Create scene clips for each segment using FFmpeg Ken Burns
        segment_clips = []
        segments = script.get("segments", [])

        for i, segment in enumerate(segments):
            # Find matching image for this segment
            segment_id = segment.get("segment_id", i + 1)
            img_asset = None
            for img in image_assets:
                if img.get("segment_id") == segment_id:
                    img_asset = img
                    break

            if not img_asset:
                print(f"WARNING: No image for segment {segment_id}, using first available")
                img_asset = image_assets[0] if image_assets else None

            if not img_asset:
                raise ValueError(f"No image assets available for segment {segment_id}")

            img_path = find_asset_file(img_asset.get("path"), video_id, f"image_{segment_id}.jpg", asset_dir)
            if not img_path or not img_path.exists():
                raise FileNotFoundError(f"Image file not found: {img_asset.get('path')}")

            # Calculate exact duration from segment timing
            duration = segment.get("end_time", 0) - segment.get("start_time", 0)
            if duration <= 0:
                duration = 20.0  # fallback

            # Create Ken Burns clip for this segment
            clip_path = create_ken_burns_clip(
                img_path=img_path,
                duration=duration,
                width=_c(config, "video.width", 1920),
                height=_c(config, "video.height", 1080),
                output_name=f"segment_{i:03d}.mp4",
                work_dir=work_dir,
            )

            if clip_path and clip_path.exists():
                segment_clips.append(str(clip_path))
                print(f"Created segment {i+1}/{len(segments)}: {clip_path.name} ({duration:.1f}s)")
            else:
                print(f"WARNING: Failed to create clip for segment {i+1}")

        if not segment_clips:
            raise Exception("No valid segment clips created")

        # 6. Concatenate all segment clips using FFmpeg concat demuxer
        concat_list = work_dir / "concat_list.txt"
        with open(concat_list, "w") as f:
            for clip in segment_clips:
                f.write(f"file '{clip}'\n")

        concat_output = work_dir / "concatenated.mp4"
        concat_cmd = [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(concat_list),
            "-c", "copy",
            str(concat_output),
        ]
        print("Concatenating segments...")
        result = subprocess.run(concat_cmd, capture_output=True, text=True, timeout=120)
        if result.returncode != 0:
            raise RuntimeError(f"Concatenation failed: {result.stderr}")

        # 7. Mix narration + background music, burn subtitles, encode final MP4 in one FFmpeg pass
        final_output = output_path
        final_cmd = build_final_ffmpeg_command(
            video_path=concat_output,
            narration_path=narration_path,
            subtitle_path=subtitle_path,
            music_path=music_path,
            output_path=final_output,
            config=config,
        )

        print("Encoding final video with audio mix and subtitles...")
        result = subprocess.run(final_cmd, capture_output=True, text=True, timeout=600)
        if result.returncode != 0:
            raise RuntimeError(f"Final encoding failed: {result.stderr}")

        # 8. Validate output
        validation = validate_video(final_output, config)
        if not validation["passed"]:
            raise Exception(f"Validation failed: {validation['errors']}")

        # 9. Generate thumbnail from video
        thumbnail_path = work_dir / "thumbnail.jpg"
        generate_thumbnail(final_output, thumbnail_path, script, config)

        print(f"[GitHub Actions] Render complete: {final_output}")

        return {
            "success": True,
            "video_id": video_id,
            "local_path": str(final_output),
            "thumbnail_path": str(thumbnail_path),
            "duration": validation["duration"],
            "file_size": final_output.stat().st_size,
            "validation": validation,
        }

    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"success": False, "video_id": video_id, "error": str(e)}


def create_ken_burns_clip(img_path: Path, duration: float, width: int, height: int, output_name: str, work_dir: Path) -> Path:
    """
    Create Ken Burns pan/zoom effect for a single segment using pure FFmpeg.
    Uses zoompan filter for smooth zoom from 1.0 to 1.15 over the exact duration.
    """
    if duration <= 0:
        duration = 10.0

    # Ken Burns parameters
    zoom_start = 1.0
    zoom_end = 1.15
    zoom_factor = zoom_end / zoom_start

    # Calculate zoom speed per frame (30 fps)
    frames = int(duration * 30)
    zoom_per_frame = (zoom_end - zoom_start) / frames if frames > 0 else 0

    # Output path
    output_path = work_dir / output_name

    # FFmpeg command for Ken Burns effect
    # -loop 1: loop input image
    # -framerate 30: input framerate
    # zoompan: z='min(zoom+X,Y)' for smooth zoom, d=frames for exact frame count
    # -t duration: limit output duration exactly
    cmd = [
        "ffmpeg", "-y",
        "-framerate", "30",
        "-loop", "1", "-i", str(img_path),
        "-vf", f"zoompan=z='min(zoom+{zoom_per_frame:.6f},{zoom_end})':d={frames}:s={width}x{height}:fps=30",
        "-t", f"{duration:.3f}",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p",
        str(output_path),
    ]

    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        return output_path
    except subprocess.CalledProcessError as e:
        print(f"FFmpeg Ken Burns failed: {e.stderr.decode()}")
        return None
    except subprocess.TimeoutExpired:
        print(f"FFmpeg Ken Burns timeout for {img_path.name}")
        return None


def build_final_ffmpeg_command(video_path: Path, narration_path: Path, subtitle_path: Path,
                                music_path: Path | None, output_path: Path, config: dict) -> list[str]:
    """
    Build the final FFmpeg command that:
    - Takes concatenated video
    - Mixes narration (full volume) + background music (ducked to ~15%)
    - Burns subtitles
    - Encodes to 1080p H.264/AAC MP4
    """
    width = _c(config, "video.width", 1920)
    height = _c(config, "video.height", 1080)
    fps = _c(config, "video.fps", 30)
    crf = _c(config, "video.crf", 18)
    preset = _c(config, "video.preset", "medium")
    audio_codec = _c(config, "video.audio_codec", "aac")
    audio_bitrate = _c(config, "video.audio_bitrate", "192k")
    pixel_format = _c(config, "video.pixel_format", "yuv420p")
    music_ducking = _c(config, "assets.music.ducking_level", 0.15)

    # Build filter complex for audio mixing and subtitle burning
    if music_path and music_path.exists():
        # Two audio inputs: narration (index 1) and music (index 2)
        # Duck music volume, mix with narration
        filter_complex = (
            f"[1:a]volume=1.0[nar];"
            f"[2:a]volume={music_ducking},aloop=loop=-1:size=2e+09[mus];"  # loop music if shorter
            f"[nar][mus]amix=inputs=2:duration=first:dropout_transition=3[aout];"
            f"[0:v]subtitles={subtitle_path}:force_style='FontName=DejaVu Sans,FontSize=48,"
            f"PrimaryColour=&HFFFFFF,OutlineColour=&H000000,BorderStyle=3,Outline=2,Shadow=1,MarginV=80'[vout]"
        )
        cmd = [
            "ffmpeg", "-y",
            "-i", str(video_path),      # [0] video
            "-i", str(narration_path),  # [1] narration
            "-i", str(music_path),      # [2] music
            "-filter_complex", filter_complex,
            "-map", "[vout]",           # video with subtitles
            "-map", "[aout]",           # mixed audio
            "-c:v", "libx264",
            "-preset", preset,
            "-crf", str(crf),
            "-pix_fmt", pixel_format,
            "-r", str(fps),
            "-c:a", audio_codec,
            "-b:a", audio_bitrate,
            "-shortest",                # end when shortest stream ends (video)
            "-movflags", "+faststart",
            str(output_path),
        ]
    else:
        # Only narration audio, no background music
        filter_complex = (
            f"[0:v]subtitles={subtitle_path}:force_style='FontName=DejaVu Sans,FontSize=48,"
            f"PrimaryColour=&HFFFFFF,OutlineColour=&H000000,BorderStyle=3,Outline=2,Shadow=1,MarginV=80'[vout]"
        )
        cmd = [
            "ffmpeg", "-y",
            "-i", str(video_path),      # [0] video
            "-i", str(narration_path),  # [1] narration
            "-filter_complex", filter_complex,
            "-map", "[vout]",           # video with subtitles
            "-map", "1:a",              # narration audio
            "-c:v", "libx264",
            "-preset", preset,
            "-crf", str(crf),
            "-pix_fmt", pixel_format,
            "-r", str(fps),
            "-c:a", audio_codec,
            "-b:a", audio_bitrate,
            "-shortest",
            "-movflags", "+faststart",
            str(output_path),
        ]

    return cmd


def validate_video(video_path: Path, config: dict) -> dict:
    """Validate rendered video meets specifications using ffprobe."""
    import subprocess
    import json

    errors = []

    target_duration = _c(config, "video.target_duration_seconds", 900)
    target_width = _c(config, "video.width", 1920)
    target_height = _c(config, "video.height", 1080)
    target_fps = _c(config, "video.fps", 30)

    if not video_path.exists():
        errors.append("Output file does not exist")
        return {"passed": False, "errors": errors}

    file_size = video_path.stat().st_size
    # Lower threshold for 8-10 min videos
    min_file_size = 15 * 1024 * 1024 if target_duration <= 600 else 10 * 1024 * 1024
    if file_size < min_file_size:
        errors.append(f"File size unusually small: {file_size / 1024 / 1024:.1f} MB")

    try:
        cmd = [
            "ffprobe", "-v", "quiet",
            "-print_format", "json",
            "-show_format", "-show_streams",
            str(video_path),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        info = json.loads(result.stdout)

        duration = float(info["format"].get("duration", 0))
        # Accept 8-10 min range (480-600s) or 15 min (900s) with tolerance
        if target_duration <= 600:
            # 8-10 min videos: accept 450-650s
            if duration < 450 or duration > 650:
                errors.append(f"Duration {duration:.1f}s outside expected range for 8-10 min video (450-650s)")
        else:
            # 15 min videos: accept 850-950s
            if duration < 850 or duration > 950:
                errors.append(f"Duration {duration:.1f}s outside expected range for 15 min video (850-950s)")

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
        "duration": duration if 'duration' in locals() else 0,
        "file_size": file_size if 'file_size' in locals() else 0,
    }


def generate_thumbnail(video_path: Path, thumbnail_path: Path, script: dict, config: dict):
    """Generate YouTube thumbnail from video frame + title overlay."""
    import subprocess

    width, height = 1280, 720

    # Extract frame at 10% of video duration
    cmd = [
        "ffmpeg", "-y",
        "-ss", "00:00:05",
        "-i", str(video_path),
        "-vframes", "1",
        "-vf", f"scale={width}:{height}",
        str(thumbnail_path),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=30)
    except:
        # Fallback: create placeholder
        create_placeholder_thumbnail(thumbnail_path, script, config)
        return

    # Add title overlay using PIL
    try:
        from PIL import Image, ImageDraw, ImageFont
        img = Image.open(thumbnail_path)
        draw = ImageDraw.Draw(img)

        title = script.get("title", "Historical Documentary")

        try:
            title_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 72)
            subtitle_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 36)
        except:
            title_font = ImageFont.load_default()
            subtitle_font = ImageFont.load_default()

        # Dark overlay at top
        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        overlay_draw = ImageDraw.Draw(overlay)
        overlay_draw.rectangle([0, 0, width, height * 0.5], fill=(0, 0, 0, 180))
        img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
        draw = ImageDraw.Draw(img)

        # Word wrap title
        words = title.split()
        lines = []
        current_line = []
        for word in words:
            test_line = " ".join(current_line + [word])
            bbox = draw.textbbox((0, 0), test_line, font=title_font)
            if bbox[2] < width * 0.9:
                current_line.append(word)
            else:
                lines.append(" ".join(current_line))
                current_line = [word]
        if current_line:
            lines.append(" ".join(current_line))

        # Draw title with shadow
        y = height * 0.2
        gold = (255, 215, 0)
        for line in lines:
            bbox = draw.textbbox((0, 0), line, font=title_font)
            x = (width - bbox[2]) // 2
            draw.text((x + 3, y + 3), line, font=title_font, fill=(0, 0, 0))
            draw.text((x, y), line, font=title_font, fill=gold)
            y += bbox[3] - bbox[1] + 10

        # Subtitle
        subtitle = "Historical Documentary"
        bbox = draw.textbbox((0, 0), subtitle, font=subtitle_font)
        x = (width - bbox[2]) // 2
        y = height * 0.7
        draw.text((x + 2, y + 2), subtitle, font=subtitle_font, fill=(0, 0, 0))
        draw.text((x, y), subtitle, font=subtitle_font, fill=(255, 255, 255))

        # Decorative line
        line_y = height * 0.5
        draw.line([(width * 0.2, line_y), (width * 0.8, line_y)], fill=gold, width=4)

        img.save(thumbnail_path, "JPEG", quality=95)
        print(f"Generated thumbnail: {thumbnail_path}")

    except Exception as e:
        print(f"Thumbnail generation failed: {e}")


def create_placeholder_thumbnail(thumbnail_path: Path, script: dict, config: dict):
    """Create a placeholder thumbnail if ffmpeg extraction fails."""
    from PIL import Image, ImageDraw, ImageFont

    width, height = 1280, 720
    mood_colors = {
        "somber": (30, 30, 60),
        "tense": (80, 20, 20),
        "triumphant": (20, 60, 30),
        "mysterious": (40, 20, 60),
        "peaceful": (30, 60, 80),
        "dramatic": (60, 20, 20),
    }
    first_segment = script.get("segments", [{}])[0]
    mood = first_segment.get("music_mood", "somber")
    color = mood_colors.get(mood, (30, 30, 60))

    img = Image.new("RGB", (width, height), color)
    draw = ImageDraw.Draw(img)

    title = script.get("title", "Historical Documentary")
    try:
        title_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 72)
        subtitle_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 36)
    except:
        title_font = ImageFont.load_default()
        subtitle_font = ImageFont.load_default()

    gold = (255, 215, 0)
    words = title.split()
    lines = []
    current_line = []
    for word in words:
        test_line = " ".join(current_line + [word])
        bbox = draw.textbbox((0, 0), test_line, font=title_font)
        if bbox[2] < width * 0.9:
            current_line.append(word)
        else:
            lines.append(" ".join(current_line))
            current_line = [word]
    if current_line:
        lines.append(" ".join(current_line))

    y = height * 0.3
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=title_font)
        x = (width - bbox[2]) // 2
        draw.text((x + 4, y + 4), line, font=title_font, fill=(0, 0, 0))
        draw.text((x, y), line, font=title_font, fill=gold)
        y += bbox[3] - bbox[1] + 15

    subtitle = "Historical Documentary"
    bbox = draw.textbbox((0, 0), subtitle, font=subtitle_font)
    x = (width - bbox[2]) // 2
    y = height * 0.7
    draw.text((x + 2, y + 2), subtitle, font=subtitle_font, fill=(0, 0, 0))
    draw.text((x, y), subtitle, font=subtitle_font, fill=(255, 255, 255))

    line_y = height * 0.55
    draw.line([(width * 0.2, line_y), (width * 0.8, line_y)], fill=gold, width=4)

    img.save(thumbnail_path, "JPEG", quality=95)
    print(f"Generated placeholder thumbnail: {thumbnail_path}")


def find_asset_file(stored_path: str | None, video_id: str, fallback_name: str, asset_dir: Path) -> Path | None:
    """Find asset file checking multiple possible locations."""
    if not stored_path:
        return None

    # 1. Check the exact stored path
    p = Path(stored_path)
    if p.exists():
        return p

    # 2. Check workspace asset directory
    p = asset_dir / fallback_name
    if p.exists():
        return p

    # 3. Check /tmp fallback
    p = Path(f"/tmp/{video_id}_assets/{fallback_name}")
    if p.exists():
        return p

    # 4. Check work_dir
    p = Path(f".render/{video_id}/{fallback_name}")
    if p.exists():
        return p

    return None


if __name__ == "__main__":
    import yaml
    config_path = Path(__file__).parent.parent / "config" / "settings.yaml"
    with open(config_path) as f:
        config = yaml.safe_load(f)

    print("Fast FFmpeg render module ready. Run via pipeline.")