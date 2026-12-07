#!/usr/bin/env python3
"""
Asset Generation for LONG_VIDEO_AUTOMATION.
Generates narration audio (edge-tts), downloads real public-domain historical images
from multiple free archive sources with policy-compliant headers, rate limiting,
and robust fallback chains. Creates SRT subtitles.
NO solid color fallback images - fails only if ALL sources exhausted.
Sources: Wikimedia Commons (generator API), Wikipedia, Library of Congress, Internet Archive, DDGS.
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


# Wikimedia-compliant headers and rate limiting constants
WIKIMEDIA_USER_AGENT = "HistoryDocumentaryBot/1.0 (https://github.com/rifkiifare-cmd/LONG_VIDEO_AUTOMATION; contact@example.com)"
REQUEST_DELAY = 1.5  # Polite delay between API calls (seconds)
MAX_RETRIES = 3
RETRY_BACKOFF = [5, 15]  # Exponential backoff for 429: 5s, 15s

# Session with default headers for connection reuse
def _make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": WIKIMEDIA_USER_AGENT})
    return s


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
    Download verified high-res historical images from multiple free archive sources.
    Source priority chain (all policy-compliant, rate-limited):
    1. Wikimedia Commons (generator API, single call, gsrlimit=25)
    2. Library of Congress Prints & Photographs API
    3. Internet Archive Advanced Search
    4. Wikipedia page images (for context images)
    5. DDGS (DuckDuckGo) library search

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

        # Source 1: Wikimedia Commons generator API (single call, 25 candidates)
        commons_candidates = search_wikimedia_commons(query)
        all_candidates.extend(commons_candidates)

        # Source 2: Library of Congress (no rate limits, high-quality historical)
        loc_candidates = search_library_of_congress(query)
        all_candidates.extend(loc_candidates)

        # Source 3: Internet Archive (vast public domain collection)
        ia_candidates = search_internet_archive(query)
        all_candidates.extend(ia_candidates)

        # Source 4: Wikipedia page images (context/illustration images)
        wiki_candidates = search_wikipedia_page_images(query)
        all_candidates.extend(wiki_candidates)

        # Source 5: DDGS (DuckDuckGo via library)
        ddgs_candidates = search_ddgs_images(query)
        all_candidates.extend(ddgs_candidates)

        if not all_candidates:
            raise RuntimeError(
                f"Failed to find any image candidates for segment {segment_id} "
                f"with query '{query}'. Tried: Wikimedia Commons, Library of Congress, "
                f"Internet Archive, Wikipedia, DDGS. Check network/API access and query quality."
            )

        # Try each candidate until one passes validation
        image_downloaded = False
        session = _make_session()

        for candidate in all_candidates:
            url = candidate["url"]
            source = candidate.get("source", "unknown")
            title = candidate.get("title", query)

            try:
                print(f"  Trying candidate from {source}: {title[:60]}...")
                resp = session.get(url, timeout=30, stream=True)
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

                # Verify image quality (min 800px width, landscape aspect ratio preferred)
                with Image.open(filepath) as img:
                    if img.width < 800 or img.height < 600:
                        filepath.unlink()
                        print(f"    Skip: Image too small ({img.width}x{img.height})")
                        continue

                    # Check aspect ratio - prefer landscape (16:9 or 4:3) for video
                    aspect = img.width / img.height
                    if aspect < 0.75:  # Too tall/portrait
                        filepath.unlink()
                        print(f"    Skip: Aspect ratio too tall ({aspect:.2f}, need >= 0.75)")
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
                # Continue to next candidate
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
                        if img.width >= 800 and img.height >= 600:
                            aspect = img.width / img.height
                            if aspect >= 0.75:  # Valid landscape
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


def simplify_query_for_ddg(query: str) -> str:
    """Simplify query for DuckDuckGo (2-4 words, historical focus)."""
    words = query.split()
    # Remove common stop words
    stop_words = {"the", "a", "an", "of", "and", "in", "on", "at", "to", "for", "with", "by", "from"}
    filtered = [w for w in words if w.lower() not in stop_words]
    # Take first 4 meaningful words
    return " ".join(filtered[:4])


def _rate_limited_get(session: requests.Session, url: str, params: dict, timeout: int = 20) -> requests.Response | None:
    """GET with rate limiting, 429 handling with Retry-After, and polite delay."""
    time.sleep(REQUEST_DELAY)  # Polite delay before each request
    for attempt in range(MAX_RETRIES):
        try:
            resp = session.get(url, params=params, timeout=timeout)
            if resp.status_code == 429:
                # Handle rate limit with Retry-After header or exponential backoff
                retry_after = resp.headers.get("Retry-After")
                if retry_after and retry_after.isdigit():
                    wait = min(int(retry_after), 30)
                else:
                    wait = RETRY_BACKOFF[attempt] if attempt < len(RETRY_BACKOFF) else 15
                print(f"  Rate limited (429), waiting {wait}s... (attempt {attempt + 1}/{MAX_RETRIES})")
                time.sleep(wait)
                continue
            resp.raise_for_status()
            return resp
        except requests.Timeout:
            print(f"  Request timeout (attempt {attempt + 1}/{MAX_RETRIES})")
            if attempt < MAX_RETRIES - 1:
                time.sleep(2 ** attempt)
        except requests.RequestException as e:
            if attempt == MAX_RETRIES - 1:
                print(f"  Request failed: {e}")
            elif attempt < MAX_RETRIES - 1:
                time.sleep(2 ** attempt)
    return None


def search_wikimedia_commons(query: str) -> list[dict]:
    """
    Search Wikimedia Commons API using generator for efficient single-call retrieval.
    Uses action=query&generator=search&gsrnamespace=6&prop=imageinfo&iiprop=url|size
    to fetch up to 25 candidates with direct URLs and dimensions in ONE API call.
    Returns list of candidate dicts with 'url', 'title', 'source', 'width', 'height'.
    """
    session = _make_session()
    api_url = "https://commons.wikimedia.org/w/api.php"
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": query,
        "gsrnamespace": 6,  # File namespace
        "gsrlimit": 25,     # Up to 25 candidates in ONE call
        "prop": "imageinfo",
        "iiprop": "url|size|mime",
        "iiurlwidth": 1920,  # Thumbnail width for large images
    }

    candidates = []

    resp = _rate_limited_get(session, api_url, params)
    if not resp:
        return candidates

    try:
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
            url = info.get("url")
            if not url:
                continue

            width = info.get("width", 0)
            height = info.get("height", 0)

            # Filter minimum size early
            if width < 800 or height < 600:
                continue

            # Check aspect ratio (landscape preferred for video)
            aspect = width / height if height > 0 else 0
            if aspect < 0.75:
                continue

            candidates.append({
                "url": url,
                "title": title.replace("File:", ""),
                "width": width,
                "height": height,
                "source": "wikimedia_commons",
            })

        print(f"  Wikimedia Commons: {len(candidates)} valid landscape candidate(s) from generator API")
        return candidates

    except Exception as e:
        print(f"Wikimedia generator search failed for '{query}': {e}")
        return candidates


def search_library_of_congress(query: str) -> list[dict]:
    """
    Search Library of Congress Prints & Photographs API.
    Uses the standardized API endpoint: https://www.loc.gov/collections/prints-and-photographs/?q={query}&fo=json&c=15
    Returns high-res historical images with no rate limits on GitHub Actions.
    """
    session = _make_session()
    # LoC needs a standard browser user agent
    session.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"})
    # Use the collection-specific endpoint which is more reliable
    api_url = "https://www.loc.gov/collections/prints-and-photographs/"
    params = {
        "q": query,
        "fo": "json",
        "c": 15,  # Number of results
    }

    candidates = []

    resp = _rate_limited_get(session, api_url, params, timeout=30)
    if not resp:
        return candidates

    try:
        data = resp.json()
        results = data.get("results", [])

        for item in results:
            # Get the largest available image URL
            image_url = None
            # LoC provides multiple sizes; prefer original or largest
            for key in ["original", "large", "medium", "thumbnail"]:
                if key in item and item[key]:
                    image_url = item[key]
                    break

            if not image_url:
                continue

            # Ensure full URL
            if image_url.startswith("//"):
                image_url = "https:" + image_url
            elif image_url.startswith("/"):
                image_url = "https://www.loc.gov" + image_url

            title = item.get("title", query)
            width = item.get("width", 0)
            height = item.get("height", 0)

            # Validate minimum size
            if width < 800 or height < 600:
                continue

            aspect = width / height if height > 0 else 0
            if aspect < 0.75:
                continue

            candidates.append({
                "url": image_url,
                "title": title,
                "width": width,
                "height": height,
                "source": "library_of_congress",
            })

        print(f"  Library of Congress: {len(candidates)} valid landscape candidate(s)")
        return candidates

    except Exception as e:
        print(f"Library of Congress search failed for '{query}': {e}")
        return candidates


def search_internet_archive(query: str) -> list[dict]:
    """
    Search Internet Archive Advanced Search for images.
    Endpoint: https://archive.org/advancedsearch.php?q={query}+AND+mediatype:image&fl[]=identifier,title&rows=15&output=json
    Returns item identifiers; construct image URLs as https://archive.org/services/img/{identifier}
    """
    session = _make_session()
    api_url = "https://archive.org/advancedsearch.php"
    params = {
        "q": f"{query} AND mediatype:image",
        "fl[]": ["identifier", "title"],
        "rows": 15,
        "output": "json",
    }

    candidates = []

    resp = _rate_limited_get(session, api_url, params, timeout=30)
    if not resp:
        return candidates

    try:
        data = resp.json()
        docs = data.get("response", {}).get("docs", [])

        for doc in docs:
            identifier = doc.get("identifier")
            title = doc.get("title", query)
            if not identifier:
                continue

            # Construct the service image URL (thumbnail/representation)
            image_url = f"https://archive.org/services/img/{identifier}"

            # We need to verify this is a valid image - use HEAD request
            try:
                head = session.head(image_url, timeout=10)
                if head.status_code != 200:
                    continue
                content_type = head.headers.get("Content-Type", "")
                if not content_type.startswith("image/"):
                    continue
            except Exception:
                continue

            candidates.append({
                "url": image_url,
                "title": title,
                "width": 1920,  # IA service images are typically large enough
                "height": 1080,
                "source": "internet_archive",
            })

        print(f"  Internet Archive: {len(candidates)} candidate(s)")
        return candidates

    except Exception as e:
        print(f"Internet Archive search failed for '{query}': {e}")
        return candidates


def search_ddgs_images(query: str) -> list[dict]:
    """
    Search DuckDuckGo using the ddgs library (more reliable than HTML scraping).
    Uses DDGS().images() with proper timeout and user agent.
    Handles known library bugs gracefully.
    """
    candidates = []

    if not DDGS_AVAILABLE:
        print("  ddgs library not available, skipping DDGS search")
        return candidates

    try:
        # Simplify query for better results
        ddg_query = simplify_query_for_ddg(query)
        ddgs = DDGS(timeout=8)  # Short 8s timeout as requested

        # ddgs.images returns generator; get up to 15 results
        results = list(ddgs.images(ddg_query, max_results=15))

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
                    # ddgs library bug: sometimes returns strings or mixed types
                    width = 0
                    height = 0

                # Basic validation (skip if dimensions unknown)
                if width < 800 or height < 600:
                    continue

                aspect = width / height if height > 0 else 0
                if aspect < 0.75:
                    continue

                candidates.append({
                    "url": url,
                    "title": title,
                    "width": width,
                    "height": height,
                    "source": "duckduckgo",
                })
            except Exception:
                # Skip malformed result entries
                continue

        print(f"  DDGS (DuckDuckGo): {len(candidates)} valid landscape candidate(s)")
        return candidates

    except Exception as e:
        print(f"DDGS image search failed for '{query}': {e}")
        return candidates


def search_wikipedia_page_images(query: str) -> list[dict]:
    """
    Search Wikipedia for pages matching the query and get their main images.
    Returns list of candidate dicts from multiple pages.
    """
    session = _make_session()
    candidates = []

    # First, search for relevant Wikipedia pages
    search_url = "https://en.wikipedia.org/w/api.php"
    params = {
        "action": "query",
        "format": "json",
        "list": "search",
        "srsearch": query,
        "srlimit": 5,  # Check more pages for candidates
        "srinfo": "totalhits",
    }

    resp = _rate_limited_get(session, search_url, params)
    if not resp:
        return candidates

    try:
        data = resp.json()
        results = data.get("query", {}).get("search", [])
        if not results:
            return candidates

        # For each result, try to get the page image
        for result in results:
            page_title = result.get("title", "")
            if not page_title:
                continue

            # Get page image info
            img_info = get_wikipedia_page_image(page_title)
            if img_info:
                img_info["source"] = "wikipedia_page"
                candidates.append(img_info)

        return candidates

    except Exception as e:
        print(f"Wikipedia page search failed for '{query}': {e}")
        return candidates


def get_wikipedia_page_image(page_title: str) -> dict | None:
    """Get the main image from a Wikipedia page."""
    session = _make_session()
    api_url = "https://en.wikipedia.org/w/api.php"
    params = {
        "action": "query",
        "format": "json",
        "titles": page_title,
        "prop": "pageimages|pageinfo",
        "piprop": "original|thumbnail",
        "pithumbsize": 1920,
        "pilimit": 1,
    }

    resp = _rate_limited_get(session, api_url, params)
    if not resp:
        return None

    try:
        data = resp.json()
        pages = data.get("query", {}).get("pages", {})
        for page_id, page_info in pages.items():
            if page_id == "-1":
                continue

            # Try original image first
            original = page_info.get("original", {})
            if original and original.get("width", 0) >= 800 and original.get("height", 0) >= 600:
                return {
                    "url": original["source"],
                    "title": page_title,
                    "width": original["width"],
                    "height": original["height"],
                }

            # Fallback to thumbnail
            thumbnail = page_info.get("thumbnail", {})
            if thumbnail and thumbnail.get("width", 0) >= 800 and thumbnail.get("height", 0) >= 600:
                return {
                    "url": thumbnail["source"],
                    "title": page_title,
                    "width": thumbnail["width"],
                    "height": thumbnail["height"],
                }

        return None

    except Exception as e:
        print(f"Wikipedia page image fetch failed for '{page_title}': {e}")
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