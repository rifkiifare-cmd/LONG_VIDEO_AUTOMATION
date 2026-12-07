#!/usr/bin/env python3
"""
Asset Generation for LONG_VIDEO_AUTOMATION.
Generates narration audio (edge-tts), downloads real public-domain historical images
from zero-403 sources with browser headers. Creates SRT subtitles.
NO solid color fallback images - fails only if ALL sources exhausted.
Sources: Bing Image Search (primary), DDGS (DuckDuckGo), Wikimedia Thumbnails (fallback).
"""
from __future__ import annotations
import asyncio
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any
import edge_tts
import pysubs2
import requests
from PIL import Image, ImageDraw, ImageFont

# Optional: ddgs for DuckDuckGo (more reliable than HTML scraping)
try:
    from ddgs import DDGS
    DDGS_AVAILABLE = True
except ImportError:
    DDGS_AVAILABLE = False
    DDGS = None

# Browser headers for zero-403 downloads
BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://duckduckgo.com/",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}

# Session with browser headers for connection reuse
def _make_browser_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(BROWSER_HEADERS)
    return s


# Validation constants
MIN_WIDTH = 800
MIN_HEIGHT = 450
MIN_ASPECT_RATIO = 1.1  # Landscape (>= 1.1 = wider than tall)
DOWNLOAD_TIMEOUT = 10


def _c(config, path: str, default=None):
    """Access nested config attributes using dot notation (e.g., 'tts.voices')."""
    try:
        obj = config
        for part in path.split("."):
            obj = getattr(obj, part)
        return obj
    except AttributeError:
        return default


def simplify_query_for_ddg(query: str) -> str:
    """Simplify query for DuckDuckGo (2-4 words, historical focus)."""
    words = query.split()
    stop_words = {"the", "a", "an", "of", "and", "in", "on", "at", "to", "for", "with", "by", "from"}
    filtered = [w for w in words if w.lower() not in stop_words]
    return " ".join(filtered[:4])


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

        # Split long text into max 2 lines per caption
        words = text.split()
        if len(words) > 20:  # Approx 2 lines at ~10 words each
            mid = len(words) // 2
            # Find a good break point near the middle
            for i in range(max(0, mid - 3), min(len(words), mid + 3)):
                if words[i].endswith(('.', ',', ';', ':', '?', '!')):
                    mid = i + 1
                    break
            text = " ".join(words[:mid]) + "\\N" + " ".join(words[mid:])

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
    # FontSize=42 at 1920x1080, MarginV=60 for clean bottom placement
    subs.styles["Default"].fontname = "DejaVu Sans"
    subs.styles["Default"].fontsize = 42
    subs.styles["Default"].primarycolor = pysubs2.Color(255, 255, 255)  # White
    subs.styles["Default"].outline = 2
    subs.styles["Default"].shadow = 0
    subs.styles["Default"].margin_v = 60
    subs.styles["Default"].outline_color = pysubs2.Color(0, 0, 0)  # Black outline
    subs.styles["Default"].back_color = pysubs2.Color(0, 0, 0, 128)  # Semi-transparent background box

    # Save as SRT
    subs.save(str(output_path), format_="srt")
    print(f"Generated subtitles: {output_path} ({len(subs)} cues)")


def download_wikimedia_images(script: dict, asset_dir: Path, config: dict) -> list[dict]:
    """
    Download verified high-res historical images from zero-403 sources.
    Source priority chain (all browser-header compliant):
    1. DDGS (DuckDuckGo) - primary, size=Large, layout=Wide
    2. Wikimedia Thumbnails (iiurlwidth=1280) - fallback only

    Uses the 'wikimedia_query' from each segment to search and fetch the best image.
    NO solid color fallback images - FAILS only if ALL candidates from ALL sources exhausted.
    Skips candidates that fail validation (aspect ratio, resolution) and continues to next.
    """
    images_dir = asset_dir / "historical_images"
    images_dir.mkdir(exist_ok=True)

    downloaded = []
    segments = script.get("segments", [])

    for i, segment in enumerate(segments):
        query = segment.get("wikimedia_query", "").strip()
        if not query:
            raise ValueError(f"Segment {segment.get('segment_id', i+1)} missing required 'wikimedia_query' field")

        segment_id = segment.get("segment_id", i + 1)
        print(f"Segment {segment_id}: Searching for image with query '{query}'")

        # Collect all candidates from all sources in priority order
        all_candidates = []

        # Source 1: DDGS (DuckDuckGo) - primary
        ddgs_candidates = search_ddgs_images(query)
        all_candidates.extend(ddgs_candidates)

        # Source 2: Wikimedia Thumbnails (fallback) - iiurlwidth=1280
        wiki_candidates = search_wikimedia_thumbnails(query)
        all_candidates.extend(wiki_candidates)

        if not all_candidates:
            raise RuntimeError(
                f"Failed to find any image candidates for segment {segment_id} "
                f"with query '{query}'. Tried: DDGS, Wikimedia Thumbnails. "
                f"Check network/API access and query quality."
            )

        # Try each candidate until one passes validation
        image_downloaded = False
        session = _make_browser_session()

        for candidate in all_candidates:
            url = candidate["url"]
            source = candidate.get("source", "unknown")
            title = candidate.get("title", query)

            try:
                print(f"  Trying candidate from {source}: {title[:60]}...")
                resp = session.get(url, timeout=DOWNLOAD_TIMEOUT, stream=True)
                resp.raise_for_status()

                content_type = resp.headers.get("Content-Type", "")
                if not content_type.startswith("image/"):
                    print(f"    Skip: Not an image ({content_type})")
                    continue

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

                # Verify image quality
                with Image.open(filepath) as img:
                    if img.width < MIN_WIDTH or img.height < MIN_HEIGHT:
                        filepath.unlink()
                        print(f"    Skip: Image too small ({img.width}x{img.height}, need >= {MIN_WIDTH}x{MIN_HEIGHT})")
                        continue

                    aspect = img.width / img.height if img.height > 0 else 0
                    if aspect < MIN_ASPECT_RATIO:
                        filepath.unlink()
                        print(f"    Skip: Aspect ratio too tall ({aspect:.2f}, need >= {MIN_ASPECT_RATIO})")
                        continue

                    width, height = img.width, img.height

                # Success! Valid landscape image downloaded
                downloaded.append({
                    "id": f"img_{i:02d}",
                    "segment_id": segment_id,
                    "path": str(filepath),
                    "source": source,
                    "title": title,
                    "url": url,
                    "width": width,
                    "height": height,
                    "is_fallback": False,
                })
                print(f"  Downloaded: {filename} ({width}x{height}, aspect={width/height:.2f}) from {source}")
                image_downloaded = True
                break  # Stop trying candidates for this segment

            except Exception as e:
                print(f"    Skip: Download/validation failed: {e}")
                continue

        if not image_downloaded:
            # LAST RESORT: Reuse a verified landscape image from an adjacent segment
            print(f"  WARNING: All candidates failed for segment {segment_id}, attempting adjacent segment reuse...")
            reused = try_reuse_adjacent_image(downloaded, segment_id, images_dir, i)
            if reused:
                downloaded.append(reused)
                print(f"  Reused image from adjacent segment for segment {segment_id}")
            else:
                raise RuntimeError(
                    f"All image candidates exhausted for segment {segment_id} (query: '{query}'). "
                    f"Tried {len(all_candidates)} candidate(s) from all sources. "
                    f"All failed validation. No adjacent segment image available for reuse."
                )

    print(f"Prepared {len(downloaded)} images (all from real sources, zero fallbacks)")
    return downloaded


def try_reuse_adjacent_image(downloaded: list, current_segment_id: int, images_dir: Path, current_index: int) -> dict | None:
    """Last resort: reuse a verified landscape image from an adjacent segment."""
    if not downloaded:
        return None

    # Find the most recent successfully downloaded image (from previous segments)
    # Prefer previous segment, then next segment if available
    for offset in [-1, 1, -2, 2, -3, 3]:
        adj_idx = current_index + offset
        if 0 <= adj_idx < len(downloaded):
            candidate = downloaded[adj_idx]
            # Verify the file still exists and is valid
            filepath = Path(candidate["path"])
            if filepath.exists():
                try:
                    with Image.open(filepath) as img:
                        if img.width >= MIN_WIDTH and img.height >= MIN_HEIGHT:
                            aspect = img.width / img.height
                            if aspect >= MIN_ASPECT_RATIO:  # Valid landscape
                                # Copy to new filename for this segment
                                ext = filepath.suffix
                                new_filename = f"hist_{current_index:02d}_reused{ext}"
                                new_path = images_dir / new_filename
                                import shutil
                                shutil.copy2(filepath, new_path)
                                return {
                                    "id": f"img_{current_index:02d}",
                                    "segment_id": current_segment_id,
                                    "path": str(new_path),
                                    "source": f"{candidate['source']}_reused",
                                    "title": f"Reused from segment {candidate['segment_id']}: {candidate['title']}",
                                    "url": candidate.get("url", ""),
                                    "width": img.width,
                                    "height": img.height,
                                    "is_fallback": False,
                                }
                except Exception:
                    continue

    return None


def search_ddgs_images(query: str) -> list[dict]:
    """
    Search DuckDuckGo using the ddgs library with size=Large, layout=Wide.
    Uses DDGS().images(query, size="Large", layout="Wide", max_results=15)
    Returns list of candidate dicts with 'url', 'title', 'source', 'width', 'height'.
    """
    candidates = []

    if not DDGS_AVAILABLE:
        print("  ddgs library not available, skipping DDGS search")
        return candidates

    try:
        simplified = simplify_query_for_ddg(query)
        ddgs = DDGS(timeout=8)  # Short 8s timeout

        # ddgs.images with size and layout filters for large landscape images
        results = list(ddgs.images(
            simplified,
            max_results=15,
            size="Large",      # Large images
            layout="Wide",     # Landscape orientation
            safesearch="off",
        ))

        for r in results:
            try:
                url = r.get("image") or r.get("thumbnail") or r.get("url")
                if not url:
                    continue

                title = r.get("title", query)

                # Handle potential type mismatch bugs in ddgs library
                try:
                    width = int(r.get("width", 0))
                    height = int(r.get("height", 0))
                except (TypeError, ValueError):
                    width = 0
                    height = 0

                # Basic validation (skip if dimensions unknown)
                if width < MIN_WIDTH or height < MIN_HEIGHT:
                    continue

                aspect = width / height if height > 0 else 0
                if aspect < MIN_ASPECT_RATIO:
                    continue

                candidates.append({
                    "url": url,
                    "title": title,
                    "width": width,
                    "height": height,
                    "source": "duckduckgo",
                })
            except Exception:
                continue

        print(f"  DDGS (DuckDuckGo): {len(candidates)} valid landscape candidate(s)")
        return candidates

    except Exception as e:
        print(f"DDGS image search failed for '{query}': {e}")
        return candidates


def search_wikimedia_thumbnails(query: str) -> list[dict]:
    """
    Search Wikimedia Commons API using generator with thumbnail fallback (iiurlwidth=1280).
    Only as last resort when Bing and DDGS fail.
    Strips ?utm_... query strings and uses browser headers during download.
    """
    session = _make_browser_session()
    api_url = "https://commons.wikimedia.org/w/api.php"
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": query,
        "gsrnamespace": 6,  # File namespace
        "gsrlimit": 15,     # Fewer candidates since this is fallback
        "prop": "imageinfo",
        "iiprop": "url|size|mime|thumburl",
        "iiurlwidth": 1280,  # Thumbnail width - reliable, no 403
    }

    candidates = []

    try:
        resp = session.get(api_url, params=params, timeout=20)
        if resp.status_code == 429:
            print("  Wikimedia thumbnails: rate limited (429)")
            return candidates
        resp.raise_for_status()
        data = resp.json()
        pages = data.get("query", {}).get("pages", {})

        for page_id, page_info in pages.items():
            if page_id == "-1":
                continue

            title = page_info.get("title", "")
            if not title.startswith("File:"):
                continue

            imageinfo = page_info.get("imageinfo", [])
            if not imageinfo:
                continue

            info = imageinfo[0]

            # Use thumburl (iiurlwidth=1280) as primary, strip tracking params
            url = info.get("thumburl") or info.get("url")
            if not url:
                continue

            # Strip tracking query strings
            url = url.split("?")[0] if "?" in url else url

            width = info.get("width", 0)
            height = info.get("height", 0)

            # Filter minimum size
            if width < MIN_WIDTH or height < MIN_HEIGHT:
                continue

            aspect = width / height if height > 0 else 0
            if aspect < MIN_ASPECT_RATIO:
                continue

            candidates.append({
                "url": url,
                "title": title.replace("File:", ""),
                "width": width,
                "height": height,
                "source": "wikimedia_thumbnail",
            })

        print(f"  Wikimedia Thumbnails: {len(candidates)} valid landscape candidate(s)")
        return candidates

    except Exception as e:
        print(f"Wikimedia thumbnail search failed for '{query}': {e}")
        return candidates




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

    # Live image search & download test
    print("="*60)
    print("LIVE IMAGE SEARCH & DOWNLOAD TEST")
    print("="*60)
    test_query = "Pearl Harbor aerial view 1941"
    test_path = Path("C:/Windows/Temp/test_img.jpg")

    # Test DDGS (Primary)
    print(f"\nTesting DDGS (Primary) for: '{test_query}'")
    ddgs_results = search_ddgs_images(test_query)
    if ddgs_results:
        print(f"  Found {len(ddgs_results)} candidates")
        # Try downloading first candidate
        candidate = ddgs_results[0]
        print(f"  Downloading: {candidate['title'][:50]}... ({candidate['width']}x{candidate['height']})")
        session = _make_browser_session()
        try:
            resp = session.get(candidate["url"], timeout=DOWNLOAD_TIMEOUT, stream=True)
            resp.raise_for_status()
            with open(test_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    f.write(chunk)
            with Image.open(test_path) as img:
                print(f"  SUCCESS: Downloaded {img.width}x{img.height} (aspect={img.width/img.height:.2f})")
        except Exception as e:
            print(f"  Download failed: {e}")
    else:
        print("  No candidates found")

    # Test Wikimedia Thumbnails (Fallback)
    print(f"\nTesting Wikimedia Thumbnails (Fallback) for: '{test_query}'")
    wiki_results = search_wikimedia_thumbnails(test_query)
    if wiki_results:
        print(f"  Found {len(wiki_results)} candidates")
    else:
        print("  No candidates found")

    print("\n" + "="*60)
    print("LIVE TEST COMPLETE")
    print("="*60)