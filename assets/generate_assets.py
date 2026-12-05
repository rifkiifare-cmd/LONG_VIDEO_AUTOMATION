#!/usr/bin/env python3
"""
Asset Generation for LONG_VIDEO_AUTOMATION.
Generates narration (edge-tts), subtitles, downloads historical images,
fetches music/SFX, and creates thumbnails.
"""
from __future__ import annotations
import asyncio
import hashlib
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any
import edge_tts
import pysubs2
import requests
from PIL import Image, ImageDraw, ImageFont


def _c(config, path: str, default=None):
    """Access nested config attributes using dot notation (e.g., 'tts.voices')."""
    try:
        obj = config
        for part in path.split("."):
            obj = getattr(obj, part)
        return obj
    except AttributeError:
        return default


def generate_assets(video, config, state_manager):
    """Pipeline handler for asset generation phase."""
    video_id = video.video_id
    script = video.script or {}
    research = video.research_package or {}

    # Setup asset directory
    asset_dir = Path(f"/tmp/{video_id}_assets")
    asset_dir.mkdir(parents=True, exist_ok=True)

    assets = {}
    errors = []

    try:
        # 1. Generate narration audio (edge-tts)
        narration_path = asset_dir / "narration.mp3"
        asyncio.run(generate_narration(script, narration_path, config))
        assets["narration"] = str(narration_path)

        # 2. Generate subtitle file (SRT)
        subtitle_path = asset_dir / "subtitles.srt"
        generate_subtitles(script, narration_path, subtitle_path, config)
        assets["subtitles"] = str(subtitle_path)

        # 3. Download historical images
        image_assets = download_historical_images(research, asset_dir, config)
        assets["images"] = image_assets

        # 4. Generate AI illustrations for scenes without historical images
        ai_illustrations = generate_ai_illustrations(script, asset_dir, config)
        assets["ai_illustrations"] = ai_illustrations

        # 5. Get background music
        music_path = get_background_music(script, asset_dir, config)
        if music_path:
            assets["music"] = music_path

        # 6. Get sound effects
        sfx_paths = get_sound_effects(script, asset_dir, config)
        assets["sfx"] = sfx_paths

        # 7. Generate thumbnail
        thumbnail_path = asset_dir / "thumbnail.jpg"
        generate_thumbnail_from_script(script, thumbnail_path, config)
        assets["thumbnail"] = str(thumbnail_path)

        return {"success": True, "updates": {"assets": assets}}

    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"success": False, "error": str(e)}


async def generate_narration(script: dict, output_path: Path, config: dict):
    """Generate narration using edge-tts with documentary voices."""
    tts_config = _c(config, "tts", {})
    voices = _c(config, "tts.voices", ["en-US-AndrewNeural", "en-US-ChristopherNeural"])
    primary_voice = voices[0]

    # Combine all narration text
    full_text = " ".join([
        scene.get("narration", "").replace("[PAUSE]", " ... ").replace("[BEAT]", " ... ")
        for scene in script.get("scenes", [])
    ])

    # Add SSML-like pacing with edge-tts
    communicate = edge_tts.Communicate(
        text=full_text,
        voice=primary_voice,
        rate="+0%",
        pitch="+0Hz",
    )

    await communicate.save(str(output_path))
    print(f"Generated narration: {output_path} ({output_path.stat().st_size / 1024:.1f} KB)")


def generate_subtitles(script: dict, audio_path: Path, output_path: Path, config: dict):
    """Generate SRT subtitles synchronized with narration timing."""
    subs = pysubs2.SSAFile()
    current_time = 0.0

    for scene in script.get("scenes", []):
        text = scene.get("subtitle_text") or scene.get("narration", "")
        if not text.strip():
            continue

        # Clean pacing cues from subtitles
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

    # Set style for documentary subtitles
    subs.styles["Default"].fontname = "Source Serif Pro"
    subs.styles["Default"].fontsize = 48
    subs.styles["Default"].primarycolor = pysubs2.Color(255, 255, 255)  # White
    subs.styles["Default"].outline = 2
    subs.styles["Default"].shadow = 1
    subs.styles["Default"].margin_v = 80

    subs.save(str(output_path))
    print(f"Generated subtitles: {output_path} ({len(subs)} cues)")


def download_historical_images(research: dict, asset_dir: Path, config: dict) -> list[dict]:
    """Download verified high-res historical images from public domain sources."""
    images_dir = asset_dir / "historical_images"
    images_dir.mkdir(exist_ok=True)

    downloaded = []
    visual_assets = research.get("visual_assets", [])

    for i, asset in enumerate(visual_assets[:20]):  # Limit to 20 images
        url = asset.get("url") or asset.get("image_url")
        if not url:
            continue

        # Verify it's a public domain source
        source = asset.get("source", "").lower()
        allowed_sources = ["wikimedia commons", "library of congress", "loc", "archive.org", "public domain"]
        if not any(s in source for s in allowed_sources):
            continue

        try:
            # Download with timeout
            resp = requests.get(url, timeout=30, stream=True)
            resp.raise_for_status()

            # Check content type
            content_type = resp.headers.get("Content-Type", "")
            if not content_type.startswith("image/"):
                continue

            # Determine extension
            ext = ".jpg"
            if "png" in content_type:
                ext = ".png"
            elif "webp" in content_type:
                ext = ".webp"

            # Generate filename from URL hash
            url_hash = hashlib.md5(url.encode()).hexdigest()[:12]
            filename = f"hist_{i:02d}_{url_hash}{ext}"
            filepath = images_dir / filename

            # Save image
            with open(filepath, "wb") as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    f.write(chunk)

            # Verify image quality (min 800px width)
            try:
                with Image.open(filepath) as img:
                    if img.width < 800 or img.height < 600:
                        filepath.unlink()
                        continue
            except Exception:
                filepath.unlink()
                continue

            downloaded.append({
                "id": f"hist_{i:02d}",
                "path": str(filepath),
                "source": asset.get("source", ""),
                "title": asset.get("title", ""),
                "url": url,
                "width": img.width if 'img' in locals() else 0,
                "height": img.height if 'img' in locals() else 0,
            })
            print(f"Downloaded historical image: {filename}")

        except Exception as e:
            print(f"Failed to download {url}: {e}")
            continue

    print(f"Downloaded {len(downloaded)} historical images")
    return downloaded


def generate_ai_illustrations(script: dict, asset_dir: Path, config: dict) -> list[dict]:
    """
    Generate AI illustrations for scenes lacking historical images.
    Uses ComfyUI API (deployed separately on Modal) or local Stable Diffusion.
    """
    illustrations_dir = asset_dir / "ai_illustrations"
    illustrations_dir.mkdir(exist_ok=True)

    sd_config = _c(config, "assets.stable_diffusion", {})
    style_prompt = _c(config, "assets.stable_diffusion.style_prompt", "")
    negative_prompt = _c(config, "assets.stable_diffusion.negative_prompt", "")

    # This would call a ComfyUI endpoint - placeholder for now
    # Real implementation: POST to ComfyUI /prompt endpoint with workflow
    generated = []

    # Identify scenes needing AI illustrations
    scenes_needing_ai = []
    for scene in script.get("scenes", []):
        if scene.get("visual_type") in ["ken_burns"] and not scene.get("asset_ids"):
            scenes_needing_ai.append(scene)
        elif scene.get("visual_type") in ["text_quote", "diagram"]:
            scenes_needing_ai.append(scene)

    # For each scene, generate illustration
    for i, scene in enumerate(scenes_needing_ai[:15]):  # Limit
        prompt = scene.get("visual_prompt", "")
        if not prompt:
            continue

        # Enhanced prompt with style
        full_prompt = f"{prompt}, {style_prompt}"

        # Placeholder - real implementation calls ComfyUI API
        # result = call_comfyui_api(full_prompt, negative_prompt, sd_config)

        # For now, create a placeholder entry
        generated.append({
            "id": f"ai_{scene.get('scene_id', i):02d}",
            "scene_id": scene.get("scene_id"),
            "prompt": full_prompt,
            "negative_prompt": negative_prompt,
            "status": "pending_comfyui",
            "path": "",
        })

    print(f"Queued {len(generated)} AI illustrations for ComfyUI generation")
    return generated


def get_background_music(script: dict, asset_dir: Path, config: dict) -> str | None:
    """Select and copy appropriate background music from local library."""
    music_config = _c(config, "assets.music", {})
    local_cache = Path(_c(config, "assets.music.local_cache", "assets/music"))

    if not local_cache.exists():
        print(f"Music cache not found: {local_cache}")
        return None

    # Determine mood from script (first scene with music_mood)
    target_mood = "somber"
    for scene in script.get("scenes", []):
        if scene.get("music_mood"):
            target_mood = scene["music_mood"]
            break

    # Find matching music file
    mood_dir = local_cache / target_mood
    if not mood_dir.exists():
        mood_dir = local_cache

    music_files = list(mood_dir.glob("*.mp3")) + list(mood_dir.glob("*.wav")) + list(mood_dir.glob("*.ogg"))
    if not music_files:
        music_files = list(local_cache.rglob("*.mp3")) + list(local_cache.rglob("*.wav"))

    if music_files:
        import random
        selected = random.choice(music_files)
        # Copy to asset dir
        dest = asset_dir / f"music_{selected.stem}{selected.suffix}"
        import shutil
        shutil.copy2(selected, dest)
        print(f"Selected music: {selected.name} for mood '{target_mood}'")
        return str(dest)

    return None


def get_sound_effects(script: dict, asset_dir: Path, config: dict) -> list[str]:
    """Get sound effects for scene transitions."""
    sfx_config = _c(config, "assets.sfx", {})
    local_cache = Path(_c(config, "assets.sfx.local_cache", "assets/sfx"))

    if not local_cache.exists():
        return []

    sfx_paths = []
    # Collect unique SFX categories needed
    needed_sfx = set()
    for scene in script.get("scenes", []):
        for sfx in scene.get("sfx", []):
            needed_sfx.add(sfx)

    for sfx_name in needed_sfx:
        sfx_file = local_cache / f"{sfx_name}.wav"
        if not sfx_file.exists():
            sfx_file = local_cache / f"{sfx_name}.mp3"
        if sfx_file.exists():
            dest = asset_dir / sfx_file.name
            import shutil
            shutil.copy2(sfx_file, dest)
            sfx_paths.append(str(dest))

    return sfx_paths


def generate_thumbnail_from_script(script: dict, output_path: Path, config: dict):
    """Generate YouTube thumbnail from script metadata."""
    visual_style = _c(config, "visual_style", {})
    colors = _c(config, "visual_style.colors", {})
    fonts = _c(config, "visual_style.fonts", {})

    # Create base image (1280x720 for YouTube thumbnail)
    width, height = 1280, 720
    img = Image.new("RGB", (width, height), colors.get("primary", "#1B2A4A"))
    draw = ImageDraw.Draw(img)

    # Title text
    title = script.get("title", "Historical Documentary")

    # Try to load font
    try:
        title_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 72)
        subtitle_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 36)
    except:
        title_font = ImageFont.load_default()
        subtitle_font = ImageFont.load_default()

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
    y = height * 0.3
    gold = (255, 215, 0)  # Gold accent
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=title_font)
        x = (width - bbox[2]) // 2
        # Shadow
        draw.text((x + 4, y + 4), line, font=title_font, fill=(0, 0, 0))
        # Main text
        draw.text((x, y), line, font=title_font, fill=gold)
        y += bbox[3] - bbox[1] + 15

    # Subtitle
    subtitle = "Historical Documentary"
    bbox = draw.textbbox((0, 0), subtitle, font=subtitle_font)
    x = (width - bbox[2]) // 2
    y = height * 0.7
    draw.text((x + 2, y + 2), subtitle, font=subtitle_font, fill=(0, 0, 0))
    draw.text((x, y), subtitle, font=subtitle_font, fill=(255, 255, 255))

    # Decorative line
    line_y = height * 0.55
    draw.line([(width * 0.2, line_y), (width * 0.8, line_y)], fill=gold, width=4)

    img.save(output_path, "JPEG", quality=95)
    print(f"Generated thumbnail: {output_path}")


if __name__ == "__main__":
    import yaml
    config_path = Path(__file__).parent.parent / "config" / "settings.yaml"
    with open(config_path) as f:
        config = yaml.safe_load(f)

    # Test narration generation
    test_script = {
        "scenes": [
            {"scene_id": 1, "narration": "June 18th, 1815. Dawn breaks over a sodden Belgian field. [PAUSE] Napoleon surveys the ridge where Wellington waits."},
            {"scene_id": 2, "narration": "The Emperor has fought sixty battles. He has never lost one. [BEAT] Today, that changes."},
        ]
    }

    import asyncio
    asyncio.run(generate_narration(test_script, Path("/tmp/test_narration.mp3"), config))
    print("Test narration generated")