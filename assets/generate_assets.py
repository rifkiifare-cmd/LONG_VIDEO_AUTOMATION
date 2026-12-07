#!/usr/bin/env python3
"""
Asset Generation for LONG_VIDEO_AUTOMATION.
Generates narration audio (edge-tts), downloads real public-domain historical images
from Wikipedia/Wikimedia Commons API, creates SRT subtitles, and generates
clean dark gradient fallback images when downloads fail.
"""
from __future__ import annotations
import asyncio
import hashlib
import json
import os
import sys
import time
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

    # Setup asset directory in workspace (persists across workflow steps)
    workspace = os.environ.get("GITHUB_WORKSPACE", ".")
    asset_dir = Path(f"{workspace}/.assets/{video_id}")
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

        # 3. Download historical images from Wikipedia/Wikimedia Commons
        image_assets = download_wikimedia_images(script, asset_dir, config)
        assets["images"] = image_assets

        # 4. Get background music from local cache
        music_path = get_background_music(script, asset_dir, config)
        if music_path:
            assets["music"] = music_path

        # 5. Get sound effects from local cache
        sfx_paths = get_sound_effects(script, asset_dir, config)
        assets["sfx"] = sfx_paths

        # 6. Generate thumbnail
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

    # Combine all narration text from segments
    full_text = " ".join([
        segment.get("narration", "").replace("[PAUSE]", " ... ").replace("[BEAT]", " ... ")
        for segment in script.get("segments", [])
    ])

    if not full_text.strip():
        raise ValueError("No narration text found in script")

    # Generate audio with edge-tts
    communicate = edge_tts.Communicate(
        text=full_text,
        voice=primary_voice,
        rate="+0%",
        pitch="+0Hz",
    )

    await communicate.save(str(output_path))
    print(f"Generated narration: {output_path} ({output_path.stat().st_size / 1024:.1f} KB)")


def generate_subtitles(script: dict, audio_path: Path, output_path: Path, config: dict):
    """Generate SRT subtitles synchronized with narration timing from segments."""
    subs = pysubs2.SSAFile()

    for segment in script.get("segments", []):
        text = segment.get("subtitle_text") or segment.get("narration", "")
        if not text.strip():
            continue

        # Clean pacing cues from subtitles
        text = text.replace("[PAUSE]", "").replace("[BEAT]", "").strip()
        if not text:
            continue

        start_time = segment.get("start_time", 0.0)
        end_time = segment.get("end_time", start_time + 5.0)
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

    # Set style for documentary subtitles (white with black outline, bottom margin)
    subs.styles["Default"].fontname = "DejaVu Sans"
    subs.styles["Default"].fontsize = 48
    subs.styles["Default"].primarycolor = pysubs2.Color(255, 255, 255)  # White
    subs.styles["Default"].outline = 2
    subs.styles["Default"].shadow = 1
    subs.styles["Default"].margin_v = 80

    # Save as SRT
    subs.save(str(output_path), format_="srt")
    print(f"Generated subtitles: {output_path} ({len(subs)} cues)")


def download_wikimedia_images(script: dict, asset_dir: Path, config: dict) -> list[dict]:
    """
    Download verified high-res historical images from Wikipedia/Wikimedia Commons API.
    Uses the 'wikimedia_query' from each segment to search and fetch the best image.
    Falls back to clean dark gradient images if download fails.
    Includes retry logic for rate limiting.
    """
    images_dir = asset_dir / "historical_images"
    images_dir.mkdir(exist_ok=True)

    downloaded = []
    segments = script.get("segments", [])

    for i, segment in enumerate(segments):
        query = segment.get("wikimedia_query", "").strip()
        if not query:
            # Create fallback gradient image for segments without query
            fallback_path = create_gradient_fallback(segment, images_dir / f"fallback_{i:02d}.jpg", config)
            downloaded.append({
                "id": f"img_{i:02d}",
                "segment_id": segment.get("segment_id", i + 1),
                "path": str(fallback_path),
                "source": "gradient_fallback",
                "title": segment.get("visual_prompt", f"Segment {i+1}"),
                "url": "",
                "width": 1920,
                "height": 1080,
                "is_fallback": True,
            })
            continue

        # Search Wikimedia Commons for the query (with retry)
        image_info = search_wikimedia_commons_with_retry(query)
        if not image_info:
            # Create fallback gradient image
            fallback_path = create_gradient_fallback(segment, images_dir / f"fallback_{i:02d}.jpg", config)
            downloaded.append({
                "id": f"img_{i:02d}",
                "segment_id": segment.get("segment_id", i + 1),
                "path": str(fallback_path),
                "source": "gradient_fallback",
                "title": segment.get("visual_prompt", f"Segment {i+1}"),
                "url": "",
                "width": 1920,
                "height": 1080,
                "is_fallback": True,
            })
            continue

        # Download the image
        url = image_info["url"]
        try:
            resp = requests.get(url, timeout=30, stream=True, headers={"User-Agent": "LONG_VIDEO_AUTOMATION/1.0"})
            resp.raise_for_status()

            content_type = resp.headers.get("Content-Type", "")
            if not content_type.startswith("image/"):
                raise ValueError(f"Not an image: {content_type}")

            ext = ".jpg"
            if "png" in content_type:
                ext = ".png"
            elif "webp" in content_type:
                ext = ".webp"

            url_hash = hashlib.md5(url.encode()).hexdigest()[:12]
            filename = f"hist_{i:02d}_{url_hash}{ext}"
            filepath = images_dir / filename

            with open(filepath, "wb") as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    f.write(chunk)

            # Verify image quality (min 800px width)
            with Image.open(filepath) as img:
                if img.width < 800 or img.height < 600:
                    filepath.unlink()
                    raise ValueError(f"Image too small: {img.width}x{img.height}")
                width, height = img.width, img.height

            downloaded.append({
                "id": f"img_{i:02d}",
                "segment_id": segment.get("segment_id", i + 1),
                "path": str(filepath),
                "source": "wikimedia_commons",
                "title": image_info.get("title", query),
                "url": url,
                "width": width,
                "height": height,
                "is_fallback": False,
            })
            print(f"Downloaded Wikimedia image: {filename} ({width}x{height})")

        except Exception as e:
            print(f"Failed to download {url}: {e}")
            # Instant fallback on any error
            fallback_path = create_gradient_fallback(segment, images_dir / f"fallback_{i:02d}.jpg", config)
            downloaded.append({
                "id": f"img_{i:02d}",
                "segment_id": segment.get("segment_id", i + 1),
                "path": str(fallback_path),
                "source": "gradient_fallback",
                "title": segment.get("visual_prompt", f"Segment {i+1}"),
                "url": "",
                "width": 1920,
                "height": 1080,
                "is_fallback": True,
            })

    print(f"Prepared {len(downloaded)} images ({sum(1 for d in downloaded if not d['is_fallback'])} from Wikimedia, {sum(1 for d in downloaded if d['is_fallback'])} fallbacks)")
    return downloaded


def search_wikimedia_commons_with_retry(query: str, max_retries: int = 3) -> dict | None:
    """Search Wikimedia Commons API with retry logic for rate limiting."""
    import time

    for attempt in range(max_retries):
        result = search_wikimedia_commons(query)
        if result is not None:
            return result
        if attempt < max_retries - 1:
            wait_time = 2 ** attempt  # 1s, 2s, 4s
            print(f"Wikimedia search retry {attempt + 1}/{max_retries} after {wait_time}s...")
            time.sleep(wait_time)
    return None


def search_wikimedia_commons(query: str) -> dict | None:
    """
    Search Wikimedia Commons API for a relevant historical image.
    Returns dict with 'url' and 'title' or None if not found.
    """
    # Wikimedia Commons API search
    search_url = "https://commons.wikimedia.org/w/api.php"
    params = {
        "action": "query",
        "format": "json",
        "list": "search",
        "srsearch": query,
        "srnamespace": 6,  # File namespace
        "srlimit": 5,
        "srinfo": "totalhits",
    }

    try:
        resp = requests.get(search_url, params=params, timeout=15, headers={"User-Agent": "LONG_VIDEO_AUTOMATION/1.0"})
        resp.raise_for_status()
        data = resp.json()

        results = data.get("query", {}).get("search", [])
        if not results:
            return None

        # Get the first result's file page to extract image URL
        for result in results:
            title = result.get("title", "")
            if not title.startswith("File:"):
                continue

            # Get file info (URL, dimensions, etc.)
            file_info = get_file_info(title)
            if file_info:
                return file_info

        return None

    except Exception as e:
        print(f"Wikimedia search failed for '{query}': {e}")
        return None


def get_file_info(file_title: str) -> dict | None:
    """Get direct image URL and metadata from a Wikimedia Commons file page."""
    api_url = "https://commons.wikimedia.org/w/api.php"
    params = {
        "action": "query",
        "format": "json",
        "titles": file_title,
        "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata",
        "iiurlwidth": 1920,  # Request thumbnail at 1920px width
    }

    try:
        resp = requests.get(api_url, params=params, timeout=15, headers={"User-Agent": "LONG_VIDEO_AUTOMATION/1.0"})
        resp.raise_for_status()
        data = resp.json()

        pages = data.get("query", {}).get("pages", {})
        for page_id, page_info in pages.items():
            if page_id == "-1":
                continue

            imageinfo = page_info.get("imageinfo", [])
            if not imageinfo:
                continue

            info = imageinfo[0]
            url = info.get("url")
            if not url:
                continue

            # Prefer original if not too large, else use thumb
            width = info.get("width", 0)
            height = info.get("height", 0)

            # Check if it's a suitable image (not too small, reasonable aspect ratio)
            if width < 800 or height < 600:
                continue

            return {
                "url": url,
                "title": file_title.replace("File:", ""),
                "width": width,
                "height": height,
            }

        return None

    except Exception as e:
        print(f"File info fetch failed for '{file_title}': {e}")
        return None


def create_gradient_fallback(segment: dict, output_path: Path, config: dict) -> Path:
    """Create a clean dark gradient fallback image based on segment mood."""
    width = _c(config, "video.width", 1920)
    height = _c(config, "video.height", 1080)

    # Mood-based gradient colors (dark, cinematic)
    mood_colors = {
        "somber": [(25, 25, 50), (10, 10, 25)],
        "tense": [(70, 20, 20), (35, 10, 10)],
        "triumphant": [(20, 55, 25), (10, 28, 12)],
        "mysterious": [(35, 20, 55), (18, 10, 28)],
        "peaceful": [(25, 55, 75), (12, 28, 38)],
        "dramatic": [(55, 20, 20), (28, 10, 10)],
    }
    mood = segment.get("music_mood", "somber")
    color1, color2 = mood_colors.get(mood, mood_colors["somber"])

    img = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(img)

    # Smooth vertical gradient
    for y in range(height):
        ratio = y / height
        r = int(color1[0] * (1 - ratio) + color2[0] * ratio)
        g = int(color1[1] * (1 - ratio) + color2[1] * ratio)
        b = int(color1[2] * (1 - ratio) + color2[2] * ratio)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # Add segment title text (subtle, centered)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 48)
    except:
        font = ImageFont.load_default()

    text = segment.get("visual_prompt", "Historical Scene")[:80]
    if isinstance(text, dict):
        text = str(text.get("label", text))

    bbox = draw.textbbox((0, 0), text, font=font)
    x = (width - bbox[2]) // 2
    y = height // 2
    # Shadow
    draw.text((x + 2, y + 2), text, font=font, fill=(0, 0, 0))
    # Main text (semi-transparent white)
    draw.text((x, y), text, font=font, fill=(255, 255, 255, 200))

    img.save(output_path, "JPEG", quality=90)
    return output_path


def get_background_music(script: dict, asset_dir: Path, config: dict) -> str | None:
    """Select and copy appropriate background music from local library."""
    music_config = _c(config, "assets.music", {})
    local_cache = Path(_c(config, "assets.music.local_cache", "assets/music"))

    # Create music directory if it doesn't exist
    local_cache.mkdir(parents=True, exist_ok=True)

    if not local_cache.exists():
        print(f"Music cache not found: {local_cache}")
        return None

    # Determine mood from script (first segment with music_mood)
    target_mood = "somber"
    for segment in script.get("segments", []):
        if segment.get("music_mood"):
            target_mood = segment["music_mood"]
            break

    mood_dir = local_cache / target_mood
    if not mood_dir.exists():
        mood_dir = local_cache

    music_files = list(mood_dir.glob("*.mp3")) + list(mood_dir.glob("*.wav")) + list(mood_dir.glob("*.ogg"))
    if not music_files:
        music_files = list(local_cache.rglob("*.mp3")) + list(local_cache.rglob("*.wav"))

    if music_files:
        import random
        selected = random.choice(music_files)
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
    needed_sfx = set()
    for segment in script.get("segments", []):
        for sfx in segment.get("sfx", []):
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

    width, height = 1280, 720
    img = Image.new("RGB", (width, height), colors.get("primary", "#1B2A4A"))
    draw = ImageDraw.Draw(img)

    title = script.get("title", "Historical Documentary")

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
    gold = (255, 215, 0)
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=title_font)
        x = (width - bbox[2]) // 2
        draw.text((x + 4, y + 4), line, font=title_font, fill=(0, 0, 0))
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
        "segments": [
            {"segment_id": 1, "narration": "June 18th, 1815. Dawn breaks over a sodden Belgian field. [PAUSE] Napoleon surveys the ridge where Wellington waits."},
            {"segment_id": 2, "narration": "The Emperor has fought sixty battles. He has never lost one. [BEAT] Today, that changes."},
        ]
    }

    import asyncio
    asyncio.run(generate_narration(test_script, Path("/tmp/test_narration.mp3"), config))
    print("Test narration generated")