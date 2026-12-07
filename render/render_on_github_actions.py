#!/usr/bin/env python3
"""
Fast FFmpeg-based Video Rendering for LONG_VIDEO_AUTOMATION.
Runs entirely on GitHub Actions Ubuntu runners (no GPU needed).
Uses direct FFmpeg for Ken Burns effects and concatenation (under 2 minutes).
"""
from __future__ import annotations
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
import edge_tts
import pysubs2
from PIL import Image, ImageDraw, ImageFont
import numpy as np
from moviepy import (
    VideoFileClip, AudioFileClip, CompositeVideoClip,
    ImageClip, ColorClip, TextClip, concatenate_videoclips,
    concatenate_audioclips, CompositeAudioClip
)
from moviepy.video.fx import CrossFadeIn, CrossFadeOut


def generate_manim_scenes(script: dict, work_dir: Path, config: dict) -> dict:
    """Generate Manim animated scenes (maps, timelines, charts) as MP4 clips."""
    manim_clips = {}
    manim_dir = work_dir / "manim"
    manim_dir.mkdir(exist_ok=True)

    manim_script = build_manim_script(script, config)
    if not manim_script:
        return {}

    script_path = work_dir / "manim_scenes.py"
    script_path.write_text(manim_script)

    cmd = [
        "python", "-m", "manim", "render", str(script_path),
        "-qh",  # high quality
        "--fps", "30",
        "--resolution", "1920,1080",
        "--media_dir", str(manim_dir),
        "-v", "WARNING",
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if result.returncode != 0:
            print(f"Manim render warning: {result.stderr}")
        else:
            print("Manim scenes rendered successfully")
    except subprocess.TimeoutExpired:
        print("Manim render timeout")
    except Exception as e:
        print(f"Manim render error: {e}")

    for mp4_file in manim_dir.rglob("*.mp4"):
        scene_name = mp4_file.stem
        manim_clips[scene_name] = str(mp4_file)

    return manim_clips


def build_manim_script(script: dict, config: dict) -> str | None:
    """Build a Manim script containing all animated scenes."""
    manim_scenes = []

    for scene in script.get("scenes", []):
        visual_type = scene.get("visual_type", "")
        scene_id = scene.get("scene_id", 0)

        # Handle visual_prompt being either dict or string
        visual_prompt = scene.get("visual_prompt", {})
        if isinstance(visual_prompt, str):
            visual_prompt = {}

        if visual_type == "animated_map":
            coords = visual_prompt.get("coordinates", [])
            if coords:
                manim_scenes.append(f"""
class MapScene{scene_id}(Scene):
    def construct(self):
        points = {coords}
        dots = [Dot(point=np.array([lat, lon, 0])) for lat, lon in points]
        path = VMobject()
        path.set_points_smoothly([d.get_center() for d in dots])
        self.play(Create(path), run_time=8)
        self.wait(2)
""")

        elif visual_type == "timeline":
            events = visual_prompt.get("events", [])
            if events:
                manim_scenes.append(f"""
class TimelineScene{scene_id}(Scene):
    def construct(self):
        timeline = NumberLine(x_range=[0, {len(events)}, 1], length=14)
        dots = []
        for i, event in enumerate({events}):
            dot = Dot(timeline.number_to_point(i))
            label = Text(event["label"], font_size=24).next_to(dot, UP)
            dots.append(VGroup(dot, label))
        self.play(Create(timeline), *[FadeIn(d) for d in dots], run_time=10)
        self.wait(2)
""")

        elif visual_type == "data_chart":
            data = visual_prompt.get("data", [])
            if data:
                manim_scenes.append(f"""
class ChartScene{scene_id}(Scene):
    def construct(self):
        chart = BarChart(
            values={data},
            bar_names=[str(i) for i in range(len({data}))],
            y_range=[0, max({data})*1.2, max({data})/5],
            x_length=10, y_length=6
        )
        self.play(Create(chart), run_time=8)
        self.wait(2)
""")

        elif visual_type == "diagram":
            manim_scenes.append(f"""
class DiagramScene{scene_id}(Scene):
    def construct(self):
        self.wait(3)
""")

    if not manim_scenes:
        return None

    return f"""
from manim import *
import numpy as np

{"".join(manim_scenes)}
"""


def _c(config, path: str, default=None):
    """Access nested config attributes using dot notation (e.g., 'tts.voices')."""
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

    # Setup workspace
    work_dir = Path(f"/tmp/{video_id}")
    work_dir.mkdir(parents=True, exist_ok=True)
    output_path = work_dir / f"{video_id}.mp4"

    try:
        print(f"[GitHub Actions] Starting fast FFmpeg render for {video_id}")

        # 1. Generate narration audio (edge-tts)
        narration_path = work_dir / "narration.mp3"
        asyncio.run(generate_narration(script, narration_path, config))

        # 2. Generate subtitle file (SRT)
        subtitle_path = work_dir / "subtitles.srt"
        generate_subtitles(script, narration_path, subtitle_path, config)

        # 3. Download/prepare scene images
        scene_images = prepare_scene_images(script, assets, work_dir, config)

        # 3b. Generate Manim animated scenes (maps, timelines, charts)
        manim_clips = generate_manim_scenes(script, work_dir, config)

        # 4. Create scene clips for each scene (handles all visual types)
        scene_clips = []
        for i, scene in enumerate(script.get("scenes", [])):
            clip_path = create_scene_clip(
                scene, scene_images, work_dir, config, f"scene_{i:03d}.mp4", script, manim_clips
            )
            if clip_path and clip_path.exists():
                scene_clips.append(str(clip_path))

        if not scene_clips:
            raise Exception("No valid scene clips created")

        # 5. Concatenate all clips with crossfade transitions via FFmpeg
        concat_path = work_dir / "concat_list.txt"
        with open(concat_path, "w") as f:
            for clip in scene_clips:
                f.write(f"file '{clip}'\n")

        temp_concat = work_dir / "temp_concat.mp4"
        concat_cmd = [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(concat_path),
            "-c", "copy",
            str(temp_concat),
        ]
        subprocess.run(concat_cmd, check=True, capture_output=True)

        # 6. Add narration audio and burn subtitles in one FFmpeg pass
        final_output = output_path
        final_cmd = [
            "ffmpeg", "-y",
            "-i", str(temp_concat),
            "-i", str(narration_path),
            "-vf", f"subtitles={subtitle_path}:force_style='FontName=DejaVu Sans,FontSize=48,PrimaryColour=&HFFFFFF,OutlineColour=&H000000,BorderStyle=3,Outline=2,Shadow=1,MarginV=80'",
            "-c:v", "libx264",
            "-preset", "medium",
            "-crf", "18",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "192k",
            "-shortest",
            "-movflags", "+faststart",
            str(final_output),
        ]
        subprocess.run(final_cmd, check=True, capture_output=True, timeout=300)

        # 7. Validate output
        validation = validate_video(final_output, config)
        if not validation["passed"]:
            raise Exception(f"Validation failed: {validation['errors']}")

        # 8. Generate thumbnail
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


async def generate_narration(script: dict, output_path: Path, config: dict):
    """Generate narration using edge-tts."""
    communicate = edge_tts.Communicate(
        text=" ".join([s.get("narration", "").replace("[PAUSE]", " ... ").replace("[BEAT]", " ... ") for s in script.get("scenes", [])]),
        voice=_c(config, "tts.voices", ["en-US-AndrewNeural"])[0],
        rate="+0%",
        pitch="+0Hz",
    )
    await communicate.save(str(output_path))
    print(f"Generated narration: {output_path}")


def generate_subtitles(script: dict, audio_path: Path, output_path: Path, config: dict):
    """Generate SRT subtitles from script with timing."""
    subs = pysubs2.SSAFile()
    current_time = 0.0

    for scene in script.get("scenes", []):
        text = scene.get("subtitle_text") or scene.get("narration", "")
        if not text.strip():
            continue

        text = text.replace("[PAUSE]", "").replace("[BEAT]", "").strip()
        if not text:
            continue

        start_time = scene.get("start_time", current_time)
        end_time = scene.get("end_time", start_time + 5.0)
        duration = end_time - start_time
        if duration <= 0:
            duration = 5.0
            end_time = start_time + duration

        start_ms = int(start_time * 1000)
        end_ms = int(end_time * 1000)

        event = pysubs2.SSAEvent(
            start=start_ms,
            end=end_ms,
            text=text,
            style="Default",
        )
        subs.append(event)
        current_time = end_time

    subs.styles["Default"].fontname = "DejaVu Sans"
    subs.styles["Default"].fontsize = 48
    subs.styles["Default"].primarycolor = pysubs2.Color(255, 255, 255)
    subs.styles["Default"].outline = 2
    subs.styles["Default"].shadow = 1
    subs.styles["Default"].margin_v = 80

    subs.save(str(output_path))
    print(f"Generated subtitles: {output_path} ({len(subs)} cues)")


def prepare_scene_images(script: dict, assets: dict, work_dir: Path, config: dict) -> dict:
    """Download/prepare images for each scene."""
    images_dir = work_dir / "scene_images"
    images_dir.mkdir(exist_ok=True)

    scene_images = {}

    # Get historical images from assets
    hist_images = assets.get("images", [])

    for i, scene in enumerate(script.get("scenes", [])):
        visual_type = scene.get("visual_type", "ken_burns")
        scene_key = f"scene_{i}"

        if visual_type == "ken_burns" and scene.get("asset_ids"):
            asset_id = scene["asset_ids"][0]
            # Find matching historical image
            for hist in hist_images:
                if hist.get("id") == asset_id and hist.get("path"):
                    src = Path(hist["path"])
                    if src.exists():
                        dst = images_dir / f"{scene_key}{src.suffix}"
                        shutil.copy2(src, dst)
                        scene_images[scene_key] = dst
                        break

        # If no historical image, create a placeholder gradient
        if scene_key not in scene_images:
            scene_images[scene_key] = create_placeholder_image(scene, images_dir / f"{scene_key}.jpg", config)

    return scene_images


def create_placeholder_image(scene: dict, output_path: Path, config: dict) -> Path:
    """Create a placeholder image for scenes without historical images."""
    width = _c(config, "video.width", 1920)
    height = _c(config, "video.height", 1080)

    # Create a gradient background based on scene mood
    mood_colors = {
        "somber": [(30, 30, 60), (10, 10, 30)],
        "tense": [(80, 20, 20), (40, 10, 10)],
        "triumphant": [(20, 60, 30), (10, 30, 15)],
        "mysterious": [(40, 20, 60), (20, 10, 30)],
        "peaceful": [(30, 60, 80), (15, 30, 40)],
        "dramatic": [(60, 20, 20), (30, 10, 10)],
    }
    mood = scene.get("music_mood", "somber")
    color1, color2 = mood_colors.get(mood, mood_colors["somber"])

    img = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(img)

    # Vertical gradient
    for y in range(height):
        ratio = y / height
        r = int(color1[0] * (1 - ratio) + color2[0] * ratio)
        g = int(color1[1] * (1 - ratio) + color2[1] * ratio)
        b = int(color1[2] * (1 - ratio) + color2[2] * ratio)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # Add scene title text
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 48)
    except:
        font = ImageFont.load_default()

    text = scene.get("visual_prompt", "Historical Scene")[:80]
    if isinstance(text, dict):
        text = str(text.get("label", text))

    bbox = draw.textbbox((0, 0), text, font=font)
    x = (width - bbox[2]) // 2
    y = height // 2
    draw.text((x + 2, y + 2), text, font=font, fill=(0, 0, 0))
    draw.text((x, y), text, font=font, fill=(255, 255, 255))

    img.save(output_path, "JPEG", quality=90)
    return output_path


def create_scene_clip(scene: dict, scene_images: dict, work_dir: Path, config: dict, output_name: str, script: dict, manim_clips: dict) -> Path:
    """Create a video clip for a single scene based on visual type."""
    visual_type = scene.get("visual_type", "ken_burns")
    duration = scene.get("end_time", 10) - scene.get("start_time", 0)
    if duration <= 0:
        duration = 10

    width = _c(config, "video.width", 1920)
    height = _c(config, "video.height", 1080)

    if visual_type == "ken_burns" and scene.get("asset_ids"):
        asset_id = scene["asset_ids"][0]
        img_path = find_asset_image(asset_id, scene_images, work_dir)
        if img_path and img_path.exists():
            return create_ken_burns_clip(img_path, duration, width, height, output_name, work_dir)

    elif visual_type in ["animated_map", "timeline", "data_chart", "diagram"]:
        manim_key = f"{visual_type}{scene.get('scene_id', '')}"
        if manim_key in manim_clips:
            return create_manim_clip(manim_clips[manim_key], duration, output_name, work_dir)

    elif visual_type == "text_quote":
        return create_text_quote_clip(scene, duration, width, height, config, output_name, work_dir)

    elif visual_type == "title_card":
        return create_title_card_clip(scene, duration, width, height, config, output_name, work_dir)

    # For ken_burns without asset_ids, or fallback, create placeholder
    # Generate placeholder image and apply Ken Burns
    scene_key = None
    for i, s in enumerate(script.get("scenes", [])):
        if s.get("scene_id") == scene.get("scene_id"):
            scene_key = f"scene_{i}"
            break

    if not scene_key:
        scene_key = list(scene_images.keys())[0] if scene_images else None

    if scene_key and scene_key in scene_images:
        img_path = scene_images[scene_key]
    else:
        # Create placeholder image on the fly
        img_path = create_placeholder_image(scene, work_dir / f"placeholder_{output_name}.jpg", config)
        if not img_path:
            return None

    return create_ken_burns_clip(img_path, duration, width, height, output_name, work_dir)


def create_ken_burns_clip(img_path: Path, duration: float, width: int, height: int, output_path: Path, work_dir: Path) -> Path:
    """Create Ken Burns pan/zoom effect for a single scene using FFmpeg."""
    if duration <= 0:
        duration = 10

    # Ken Burns zoompan: slow zoom from 1.0 to 1.15 over duration
    zoom_factor = 1.15
    zoom_speed = (1.15 - 1.0) / (duration * 30)  # per frame

    # Use -framerate 30 for input to ensure 30 fps input
    # zoompan d=N generates exactly N frames at given fps
    # -t duration limits output duration exactly
    temp_path = work_dir / f"temp_{duration}s.mp4"

    cmd = [
        "ffmpeg", "-y",
        "-framerate", "30",
        "-loop", "1", "-i", str(img_path),
        "-vf", f"zoompan=z='min(zoom+{1.15/(duration*30):.6f},{1.15})':d={int(duration*30)}:s={width}x{height}:fps=30",
        "-t", str(duration),
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-pix_fmt", "yuv420p",
        str(temp_path),
    ]

    try:
        # First pass: generate with slight over-duration
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)

        # Second pass: trim to exact duration
        output_path = work_dir / f"kb_{duration}s.mp4"

        cmd2 = [
            "ffmpeg", "-y",
            "-i", str(temp_path),
            "-t", str(duration),
            "-c", "copy",
            str(output_path),
        ]
        subprocess.run(cmd2, check=True, capture_output=True, timeout=60)

        # Cleanup temp file
        temp_path.unlink(missing_ok=True)
        return output_path
    except subprocess.CalledProcessError as e:
        print(f"FFmpeg Ken Burns failed: {e.stderr.decode()}")
        return None


def create_manim_clip(manim_path: str, duration: float, output_name: str, work_dir: Path) -> Path:
    """Trim manim clip to exact duration."""
    output_path = Path(work_dir) / output_name
    try:
        cmd = [
            "ffmpeg", "-y",
            "-i", manim_path,
            "-t", str(duration),
            "-c:v", "libx264", "-preset", "fast", "-crf", "18",
            "-pix_fmt", "yuv420p",
            str(output_path),
        ]
        subprocess.run(cmd, check=True, capture_output=True, timeout=60)
        return output_path
    except subprocess.CalledProcessError as e:
        print(f"FFmpeg manim trim failed: {e.stderr.decode()}")
        return None


def create_text_quote_clip(scene: dict, duration: float, width: int, height: int, config: dict, output_name: str, work_dir: Path) -> Path:
    """Create text quote clip using PIL directly (avoiding TextClip PIL issues)."""
    output_path = Path(work_dir) / output_name
    text = scene.get("narration", "")[:200]
    bg_color = _c(config, "visual_style.colors.neutral", "#F5F0E8")
    fg_color = _c(config, "visual_style.colors.dark", "#3D3D3D")

    def hex_to_rgb(hex_color: str):
        hex_color = hex_color.lstrip('#')
        return tuple(int(hex_color[i:i+2], 16) for i in (0, 2, 4))

    # Create image with PIL directly
    img = Image.new("RGB", (width, height), hex_to_rgb(bg_color))
    draw = ImageDraw.Draw(img)

    # Use a font that's available on the system (fallback to default if not found)
    font_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    ]
    font_path = None
    for fp in font_paths:
        if Path(fp).exists():
            font_path = fp
            break

    try:
        if font_path:
            title_font = ImageFont.truetype(font_path, 48)
        else:
            title_font = ImageFont.load_default()
    except:
        title_font = ImageFont.load_default()

    # Word wrap text
    words = text.split()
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

    # Draw text with shadow
    y = height * 0.2
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=title_font)
        x = (width - bbox[2]) // 2
        draw.text((x + 2, y + 2), line, font=title_font, fill=(0, 0, 0))
        draw.text((x, y), line, font=title_font, fill=(255, 255, 255))
        y += bbox[3] - bbox[1] + 10

    # Save to temporary file and convert to video clip
    temp_img = work_dir / "text_quote.png"
    img.save(temp_img, "PNG")

    # Create video clip from static image with duration
    from moviepy import ImageClip
    clip = ImageClip(str(temp_img)).with_duration(duration)

    return output_path


def create_title_card_clip(scene: dict, duration: float, width: int, height: int, config: dict, output_name: str, work_dir: Path) -> Path:
    """Create title card clip using PIL directly (avoiding TextClip PIL issues)."""
    output_path = Path(work_dir) / output_name
    text = scene.get("narration", scene.get("visual_prompt", "Title"))[:100]
    bg_color = _c(config, "visual_style.colors.primary", "#1B2A4A")
    fg_color = _c(config, "visual_style.colors.accent", "#FFD700")

    def hex_to_rgb(hex_color: str):
        hex_color = hex_color.lstrip('#')
        return tuple(int(hex_color[i:i+2], 16) for i in (0, 2, 4))

    # Create image with PIL directly
    img = Image.new("RGB", (width, height), hex_to_rgb(bg_color))
    draw = ImageDraw.Draw(img)

    # Use a font that's available on the system (fallback to default if not found)
    font_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    ]
    font_path = None
    for fp in font_paths:
        if Path(fp).exists():
            font_path = fp
            break

    try:
        if font_path:
            title_font = ImageFont.truetype(font_path, 72)
        else:
            title_font = ImageFont.load_default()
    except:
        title_font = ImageFont.load_default()

    # Word wrap title
    words = text.split()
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
    try:
        if font_path:
            subtitle_font = ImageFont.truetype(font_path, 36)
        else:
            subtitle_font = ImageFont.load_default()
    except:
        subtitle_font = ImageFont.load_default()

    bbox = draw.textbbox((0, 0), subtitle, font=subtitle_font)
    x = (width - bbox[2]) // 2
    y = height * 0.7
    draw.text((x + 2, y + 2), subtitle, font=subtitle_font, fill=(0, 0, 0))
    draw.text((x, y), subtitle, font=subtitle_font, fill=(255, 255, 255))

    # Decorative line
    line_y = height * 0.5
    draw.line([(width * 0.2, line_y), (width * 0.8, line_y)], fill=gold, width=4)

    # Save to temporary file and convert to video clip
    temp_img = work_dir / "title_card.png"
    img.save(temp_img, "PNG")

    # Create video clip from static image with duration
    from moviepy import ImageClip
    clip = ImageClip(str(temp_img)).with_duration(duration)

    return output_path


def validate_video(video_path: Path, config: dict) -> dict:
    """Validate rendered video meets specifications."""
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
    if file_size < 10 * 1024 * 1024:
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
        if abs(duration - target_duration) > 30:
            errors.append(f"Duration {duration:.1f}s != target {target_duration}s")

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
    """Generate YouTube thumbnail from video frame + title."""
    import subprocess

    width, height = 1280, 720

    # Extract frame at 10% of video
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

    # Add title overlay using PIL
    try:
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
    width, height = 1280, 720
    mood_colors = {
        "somber": (30, 30, 60),
        "tense": (80, 20, 20),
        "triumphant": (20, 60, 30),
        "mysterious": (40, 20, 60),
        "peaceful": (30, 60, 80),
        "dramatic": (60, 20, 20),
    }
    first_scene = script.get("scenes", [{}])[0]
    mood = first_scene.get("music_mood", "somber")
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


def find_asset_image(asset_id: str, assets: dict, work_dir: Path) -> Path | None:
    """Find local path for asset image."""
    if asset_id in assets:
        return Path(assets[asset_id])
    for ext in [".jpg", ".png", ".webp"]:
        p = work_dir / f"{asset_id}{ext}"
        if p.exists():
            return p
    return None


if __name__ == "__main__":
    import yaml
    config_path = Path(__file__).parent.parent / "config" / "settings.yaml"
    with open(config_path) as f:
        config = yaml.safe_load(f)

    print("Fast FFmpeg render module ready. Run via pipeline.")