#!/usr/bin/env python3
"""
CPU-based Video Rendering for LONG_VIDEO_AUTOMATION.
Runs entirely on GitHub Actions Ubuntu runners (no GPU needed).
Uses FFmpeg (libx264) for Ken Burns effects, Manim for animations,
and MoviePy for composition.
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
from moviepy import (
    VideoFileClip, AudioFileClip, CompositeVideoClip,
    ImageClip, ColorClip, TextClip, concatenate_videoclips,
    concatenate_audioclips, CompositeAudioClip
)
from moviepy.video.fx import CrossFadeIn, CrossFadeOut
from PIL import Image, ImageDraw, ImageFont
import numpy as np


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
    Produces final MP4 using CPU-only FFmpeg/libx264.
    """
    video_id = video.video_id
    script = video.script or {}
    assets = video.assets or {}

    # Setup workspace
    work_dir = Path(f"/tmp/{video_id}")
    work_dir.mkdir(parents=True, exist_ok=True)
    output_path = work_dir / f"{video_id}.mp4"

    try:
        print(f"[GitHub Actions] Starting CPU render for {video_id}")

        # 1. Generate narration audio (edge-tts)
        narration_path = work_dir / "narration.mp3"
        asyncio.run(generate_narration(script, narration_path, config))

        # 2. Generate subtitle file (SRT)
        subtitle_path = work_dir / "subtitles.srt"
        generate_subtitles(script, narration_path, subtitle_path, config)

        # 3. Generate Manim animated scenes (maps, timelines, charts)
        manim_clips = generate_manim_scenes(script, work_dir, config)

        # 4. Create scene clips (Ken Burns on historical images + Manim clips)
        scene_clips = []
        for scene in script.get("scenes", []):
            clip = create_scene_clip(scene, assets, config, work_dir, manim_clips)
            if clip:
                scene_clips.append(clip)

        if not scene_clips:
            raise Exception("No valid scene clips created")

        # 5. Concatenate scenes with transitions
        final_video = concatenate_with_transitions(scene_clips, config)

        # 6. Add narration audio
        narration_audio = AudioFileClip(str(narration_path))
        final_video = final_video.with_audio(narration_audio)

        # 7. Add background music (ducked)
        if assets.get("music"):
            music_path = Path(assets["music"])
            if music_path.exists():
                music = AudioFileClip(str(music_path))
                music = music.with_volume_scaled(_c(config, "assets.music.ducking_level", 0.15))
                if music.duration < final_video.duration:
                    loops = int(final_video.duration / music.duration) + 1
                    music = concatenate_audioclips([music] * loops)
                music = music.subclipped(0, final_video.duration)
                final_video = final_video.with_audio(CompositeAudioClip([final_video.audio, music]))

        # 8. Burn in subtitles
        final_video = burn_subtitles(final_video, subtitle_path, config, work_dir)

        # 9. Write final video with libx264 (CPU)
        print(f"[GitHub Actions] Writing final video to {output_path}")
        final_video.write_videofile(
            str(output_path),
            fps=_c(config, "video.fps", 30),
            codec="libx264",
            preset="medium",
            bitrate="8M",
            audio_codec="aac",
            audio_bitrate="192k",
            threads=4,
            ffmpeg_params=[
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
            ],
        )

        # 10. Validate output
        validation = validate_video(output_path, config)
        if not validation["passed"]:
            raise Exception(f"Validation failed: {validation['errors']}")

        # 11. Generate thumbnail
        thumbnail_path = work_dir / "thumbnail.jpg"
        generate_thumbnail(final_video, thumbnail_path, script, config)

        # Cleanup
        final_video.close()
        narration_audio.close()

        return {
            "success": True,
            "video_id": video_id,
            "local_path": str(output_path),
            "thumbnail_path": str(thumbnail_path),
            "duration": validation["duration"],
            "file_size": output_path.stat().st_size,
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

    subs.styles["Default"].fontname = "Source Serif Pro"
    subs.styles["Default"].fontsize = 48
    subs.styles["Default"].primarycolor = pysubs2.Color(255, 255, 255)
    subs.styles["Default"].outline = 2
    subs.styles["Default"].shadow = 1
    subs.styles["Default"].margin_v = 80

    subs.save(str(output_path))
    print(f"Generated subtitles: {output_path} ({len(subs)} cues)")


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


def create_scene_clip(scene: dict, assets: dict, config: dict, work_dir: Path, manim_clips: dict):
    """Create a video clip for a single scene."""
    visual_type = scene.get("visual_type", "ken_burns")
    duration = scene.get("end_time", 10) - scene.get("start_time", 0)
    if duration <= 0:
        duration = 10

    width = _c(config, "video.width", 1920)
    height = _c(config, "video.height", 1080)

    if visual_type == "ken_burns" and scene.get("asset_ids"):
        asset_id = scene["asset_ids"][0]
        img_path = find_asset_image(asset_id, assets, work_dir)
        if img_path and img_path.exists():
            return create_ken_burns_clip(img_path, duration, width, height, scene)

    elif visual_type in ["animated_map", "timeline", "data_chart", "diagram"]:
        manim_key = f"{visual_type}{scene.get('scene_id', '')}"
        if manim_key in manim_clips:
            return VideoFileClip(manim_clips[manim_key]).with_duration(duration)

    elif visual_type == "text_quote":
        return create_text_quote_clip(scene, duration, width, height, config)

    def hex_to_rgb(hex_color: str):
        """Convert hex color to RGB tuple."""
        hex_color = hex_color.lstrip('#')
        return tuple(int(hex_color[i:i+2], 16) for i in (0, 2, 4))

    color = _c(config, "visual_style.colors.primary", "#1B2A4A")
    rgb_color = hex_to_rgb(color)
    return ColorClip(size=(width, height), color=rgb_color, duration=duration)


def create_ken_burns_clip(img_path: Path, duration: float, width: int, height: int, scene: dict):
    """Create Ken Burns pan/zoom effect using FFmpeg filter."""
    output_path = img_path.parent / f"kb_{img_path.stem}_{duration}s.mp4"
    zoom_factor = 1.15

    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", str(img_path),
        "-vf", f"zoompan=z='min(zoom+0.0015,{zoom_factor})':d={int(duration*30)}:s={width}x{height}:fps=30",
        "-t", str(duration),
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-pix_fmt", "yuv420p",
        str(output_path)
    ]

    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        return VideoFileClip(str(output_path))
    except subprocess.CalledProcessError as e:
        print(f"FFmpeg Ken Burns failed, falling back to MoviePy: {e}")
        return create_ken_burns_moviepy(img_path, duration, width, height)


def create_ken_burns_moviepy(img_path: Path, duration: float, width: int, height: int):
    """Fallback Ken Burns using MoviePy."""
    from moviepy import ImageClip
    import numpy as np
    from PIL import Image

    clip = ImageClip(str(img_path)).with_duration(duration)

    def resize_frame(get_frame, t):
        frame = get_frame(t)
        progress = t / duration
        zoom = 1.0 + 0.15 * progress
        h, w = frame.shape[:2]
        new_h, new_w = int(h / zoom), int(w / zoom)
        top = (h - new_h) // 2
        left = (w - new_w) // 2
        cropped = frame[top:top+new_h, left:left+new_w]
        return np.array(Image.fromarray(cropped).resize((width, height), Image.LANCZOS))

    return clip.transform(resize_frame)


def create_text_quote_clip(scene: dict, duration: float, width: int, height: int, config: dict):
    """Create text quote clip with typewriter effect."""
    text = scene.get("narration", "")[:200]
    bg_color = _c(config, "visual_style.colors.neutral", "#F5F0E8")
    fg_color = _c(config, "visual_style.colors.dark", "#3D3D3D")

    def hex_to_rgb(hex_color: str):
        """Convert hex color to RGB tuple."""
        hex_color = hex_color.lstrip('#')
        return tuple(int(hex_color[i:i+2], 16) for i in (0, 2, 4))

    bg = ColorClip(size=(width, height), color=hex_to_rgb(bg_color), duration=duration)

    # Use a font that's available on the system
    import os
    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    if not os.path.exists(font_path):
        font_path = None  # Use default

    # TextClip expects hex string for color parameter, not RGB tuple
    txt = TextClip(
        text=text,
        font_size=60,
        color=fg_color,  # Pass hex string directly
        font=font_path,
        method="caption",
        size=(width * 0.8, None),
    ).with_duration(duration).with_position("center")

    return CompositeVideoClip([bg, txt])


def concatenate_with_transitions(clips: list, config: dict):
    """Concatenate clips with cross-dissolve transitions."""
    if len(clips) == 1:
        return clips[0]

    transition_duration = _c(config, "visual_style.motion.transition_cross_dissolve", 1.5)
    transition_duration = min(transition_duration, min(c.duration for c in clips) / 2)

    processed = []
    for i, clip in enumerate(clips):
        if i > 0:
            clip = clip.with_effects([CrossFadeIn(transition_duration)])
        if i < len(clips) - 1:
            clip = clip.with_effects([CrossFadeOut(transition_duration)])
        processed.append(clip)

    return concatenate_videoclips(processed, method="compose")


def burn_subtitles(video, subtitle_path: Path, config: dict, work_dir: Path):
    """Burn subtitles into video using FFmpeg."""
    output_path = work_dir / "with_subs.mp4"

    try:
        temp_video = work_dir / "temp_no_subs.mp4"
        video.write_videofile(
            str(temp_video),
            fps=30, codec="libx264", preset="medium", crf=18,
            audio_codec="aac", audio_bitrate="192k",
            threads=4, ffmpeg_params=["-pix_fmt", "yuv420p"]
        )

        cmd = [
            "ffmpeg", "-y",
            "-i", str(temp_video),
            "-vf", f"subtitles={subtitle_path}:force_style='FontName=Source Serif Pro,FontSize=48,PrimaryColour=&HFFFFFF,OutlineColour=&H000000,BorderStyle=3,Outline=2,Shadow=1,MarginV=80'",
            "-c:a", "copy",
            str(output_path),
        ]
        subprocess.run(cmd, check=True, capture_output=True, timeout=180)

        return VideoFileClip(str(output_path))
    except Exception as e:
        print(f"Subtitle burning failed: {e}, returning video without subs")
        return video


def validate_video(video_path: Path, config: dict) -> dict:
    """Validate rendered video meets specifications."""
    import subprocess
    import json

    errors = []

    video_config = _c(config, "video", {})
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


def generate_thumbnail(video, thumbnail_path: Path, script: dict, config: dict):
    """Generate YouTube thumbnail from video frame + title."""
    visual_style = _c(config, "visual_style", {})
    colors = _c(config, "visual_style.colors", {})
    fonts = _c(config, "visual_style.fonts", {})

    width, height = 1280, 720
    frame = video.get_frame(video.duration * 0.1)
    img = Image.fromarray(frame)
    img = img.resize((width, height), Image.LANCZOS)
    draw = ImageDraw.Draw(img)

    title = script.get("title", "Historical Documentary")

    try:
        title_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 72)
        subtitle_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 36)
    except:
        title_font = ImageFont.load_default()
        subtitle_font = ImageFont.load_default()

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
    gold = (255, 215, 0)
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
    print(f"Generated thumbnail: {thumbnail_path}")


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

    print("Render module ready. Run via pipeline.")