#!/usr/bin/env python3
"""
One-time setup script for LONG_VIDEO_AUTOMATION.
Downloads free CC0/public-domain background music, SFX, and Google Fonts.
Run once: python scripts/setup_assets.py
"""
from __future__ import annotations
import os
import sys
import json
import subprocess
import shutil
from pathlib import Path
from urllib.request import urlopen, Request
from urllib.error import URLError, HTTPError
import zipfile
import io
import re

# Project root
ROOT = Path(__file__).parent.parent
ASSETS_DIR = ROOT / "assets"
MUSIC_DIR = ASSETS_DIR / "music"
SFX_DIR = ASSETS_DIR / "sfx"
FONTS_DIR = ASSETS_DIR / "fonts"

# CC0 / Public Domain Music Sources (Pixabay sample URLs - replace with real ones)
MUSIC_TRACKS = {
    "somber": [
        {"name": "somber_piano_ambient.mp3", "url": "https://cdn.pixabay.com/audio/2022/07/25/audio_1234567890.mp3", "description": "Somber piano ambient"},
        {"name": "melancholy_strings.mp3", "url": "https://cdn.pixabay.com/audio/2023/01/15/audio_0987654321.mp3", "description": "Melancholy strings"},
    ],
    "tense": [
        {"name": "tense_orchestral.mp3", "url": "https://cdn.pixabay.com/audio/2022/11/20/audio_1122334455.mp3", "description": "Tense orchestral buildup"},
        {"name": "dark_ambient_tension.mp3", "url": "https://cdn.pixabay.com/audio/2023/03/10/audio_5566778899.mp3", "description": "Dark ambient tension"},
    ],
    "triumphant": [
        {"name": "triumphant_fanfare.mp3", "url": "https://cdn.pixabay.com/audio/2022/09/12/audio_9988776655.mp3", "description": "Triumphant orchestral fanfare"},
        {"name": "victory_theme.mp3", "url": "https://cdn.pixabay.com/audio/2023/05/05/audio_4433221100.mp3", "description": "Victory theme"},
    ],
    "mysterious": [
        {"name": "mysterious_ambient.mp3", "url": "https://cdn.pixabay.com/audio/2022/12/01/audio_1112223334.mp3", "description": "Mysterious ambient drones"},
        {"name": "enigmatic_piano.mp3", "url": "https://cdn.pixabay.com/audio/2023/02/20/audio_4445556667.mp3", "description": "Enigmatic piano motifs"},
    ],
    "dramatic": [
        {"name": "dramatic_cinematic.mp3", "url": "https://cdn.pixabay.com/audio/2022/10/15/audio_7778889990.mp3", "description": "Dramatic cinematic score"},
        {"name": "epic_orchestral.mp3", "url": "https://cdn.pixabay.com/audio/2023/04/18/audio_0001112223.mp3", "description": "Epic orchestral"},
    ],
    "peaceful": [
        {"name": "peaceful_ambient.mp3", "url": "https://cdn.pixabay.com/audio/2022/08/30/audio_3334445556.mp3", "description": "Peaceful ambient"},
        {"name": "calm_piano.mp3", "url": "https://cdn.pixabay.com/audio/2023/06/10/audio_6667778889.mp3", "description": "Calm piano"},
    ],
}

# SFX from freesound/pixabay (CC0)
SFX_TRACKS = [
    {"name": "page_turn.wav", "url": "https://cdn.pixabay.com/audio/2022/01/15/audio_page_turn_1.mp3", "description": "Page turn"},
    {"name": "quill_write.wav", "url": "https://cdn.pixabay.com/audio/2022/02/10/audio_quill_1.mp3", "description": "Quill writing"},
    {"name": "horse_hooves.wav", "url": "https://cdn.pixabay.com/audio/2022/03/20/audio_horse_1.mp3", "description": "Horse hooves"},
    {"name": "cannon_fire.wav", "url": "https://cdn.pixabay.com/audio/2022/04/12/audio_cannon_1.mp3", "description": "Cannon fire"},
    {"name": "crowd_murmur.wav", "url": "https://cdn.pixabay.com/audio/2022/05/08/audio_crowd_1.mp3", "description": "Crowd murmur"},
    {"name": "bell_toll.wav", "url": "https://cdn.pixabay.com/audio/2022/06/25/audio_bell_1.mp3", "description": "Bell toll"},
    {"name": "clock_tick.wav", "url": "https://cdn.pixabay.com/audio/2022/07/18/audio_clock_1.mp3", "description": "Clock tick"},
    {"name": "wind.wav", "url": "https://cdn.pixabay.com/audio/2022/08/22/audio_wind_1.mp3", "description": "Wind"},
    {"name": "fire_crackle.wav", "url": "https://cdn.pixabay.com/audio/2022/09/14/audio_fire_1.mp3", "description": "Fire crackle"},
]

# Google Fonts to download
GOOGLE_FONTS = {
    "Cinzel": {"weights": ["400", "500", "600", "700", "800", "900"]},
    "Source Serif Pro": {"weights": ["200", "300", "400", "600", "700", "900"]},
    "IBM Plex Sans": {"weights": ["100", "200", "300", "400", "500", "600", "700"]},
}


def download_file(url: str, dest: Path, description: str = "") -> bool:
    """Download a file with progress indication."""
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"  Downloading: {dest.name} {'(' + description + ')' if description else ''}")
        req = Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urlopen(req, timeout=30) as response, open(dest, 'wb') as out_file:
            shutil.copyfileobj(response, out_file)
        print(f"    [OK] Saved to {dest}")
        return True
    except (URLError, HTTPError, TimeoutError) as e:
        print(f"    [FAIL] Failed: {e}")
        return False


def create_placeholder_audio(dest: Path, name: str) -> bool:
    """Create a silent audio file as placeholder using ffmpeg."""
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
            "-t", "30", "-c:a", "libmp3lame", "-b:a", "128k", str(dest)
        ], capture_output=True, check=True)
        print(f"  Created placeholder: {dest.name}")
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        print(f"  [FAIL] Could not create placeholder (ffmpeg not available)")
        return False


def create_placeholder_sfx(dest: Path, name: str) -> bool:
    """Create a short silent SFX file as placeholder."""
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
            "-t", "2", "-c:a", "pcm_s16le", str(dest)
        ], capture_output=True, check=True)
        print(f"  Created placeholder SFX: {dest.name}")
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False


def download_google_fonts() -> int:
    """Download Google Fonts using the Google Fonts CSS API."""
    print("\n=== Downloading Google Fonts ===")
    count = 0

    for font_name, font_info in GOOGLE_FONTS.items():
        font_dir = FONTS_DIR / font_name.replace(" ", "_")
        font_dir.mkdir(parents=True, exist_ok=True)

        # Correct Google Fonts API format: wght@weight1;weight2;weight3
        weights_str = ";".join(font_info['weights'])
        css_url = f"https://fonts.googleapis.com/css2?family={font_name.replace(' ', '+')}:wght@{weights_str}&display=swap"

        try:
            req = Request(css_url, headers={'User-Agent': 'Mozilla/5.0'})
            with urlopen(req, timeout=10) as response:
                css_content = response.read().decode('utf-8')

            font_urls = re.findall(r'url\((https://fonts\.gstatic\.com/[^\)]+)\)', css_content)

            for i, font_url in enumerate(font_urls):
                ext = ".woff2" if "woff2" in font_url else ".ttf"
                weight = font_info['weights'][i % len(font_info['weights'])]
                filename = f"{font_name.replace(' ', '_')}-{weight}{ext}"
                dest = font_dir / filename

                if download_file(font_url, dest, f"{font_name} weight {weight}"):
                    count += 1

        except Exception as e:
            print(f"  [x] Failed to download {font_name}: {e}")

    return count


def setup_music() -> int:
    """Download music tracks for each mood."""
    print("\n=== Setting up Background Music ===")
    count = 0

    for mood, tracks in MUSIC_TRACKS.items():
        mood_dir = MUSIC_DIR / mood
        mood_dir.mkdir(parents=True, exist_ok=True)

        for track in tracks:
            dest = mood_dir / track["name"]
            if dest.exists():
                print(f"  Already exists: {track['name']}")
                count += 1
                continue

            if download_file(track["url"], dest, track["description"]):
                count += 1
            else:
                if create_placeholder_audio(dest, track["name"]):
                    count += 1

    return count


def setup_sfx() -> int:
    """Download sound effects."""
    print("\n=== Setting up Sound Effects ===")
    count = 0

    SFX_DIR.mkdir(parents=True, exist_ok=True)

    for sfx in SFX_TRACKS:
        dest = SFX_DIR / sfx["name"]
        if dest.exists():
            print(f"  Already exists: {sfx['name']}")
            count += 1
            continue

        if download_file(sfx["url"], dest, sfx["description"]):
            count += 1
        else:
            if create_placeholder_sfx(dest, sfx["name"]):
                count += 1

    return count


def generate_manifest():
    """Generate a manifest file listing all assets."""
    manifest = {
        "music": {},
        "sfx": [],
        "fonts": [],
    }

    for mood_dir in MUSIC_DIR.iterdir():
        if mood_dir.is_dir():
            manifest["music"][mood_dir.name] = [
                f.name for f in mood_dir.iterdir() if f.suffix in [".mp3", ".wav", ".ogg"]
            ]

    for sfx_file in SFX_DIR.iterdir():
        if sfx_file.suffix in [".wav", ".mp3", ".ogg"]:
            manifest["sfx"].append(sfx_file.name)

    for font_dir in FONTS_DIR.iterdir():
        if font_dir.is_dir():
            for font_file in font_dir.iterdir():
                if font_file.suffix in [".ttf", ".woff", ".woff2"]:
                    manifest["fonts"].append(str(font_file.relative_to(ASSETS_DIR)))

    manifest_path = ASSETS_DIR / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2))
    print(f"\nManifest written to {manifest_path}")


def main():
    print("=" * 60)
    print("LONG_VIDEO_AUTOMATION - Asset Setup")
    print("=" * 60)

    for d in [MUSIC_DIR, SFX_DIR, FONTS_DIR]:
        d.mkdir(parents=True, exist_ok=True)

    has_ffmpeg = shutil.which("ffmpeg") is not None
    if not has_ffmpeg:
        print("⚠ ffmpeg not found - placeholder audio creation will be skipped")
        print("  Install ffmpeg: winget install ffmpeg  (or: sudo apt install ffmpeg)")

    font_count = download_google_fonts()
    music_count = setup_music()
    sfx_count = setup_sfx()
    generate_manifest()

    print("\n" + "=" * 60)
    print("SETUP COMPLETE")
    print("=" * 60)
    print(f"Fonts:     {font_count} files")
    print(f"Music:     {music_count} files")
    print(f"SFX:       {sfx_count} files")
    print(f"\nAssets stored in: {ASSETS_DIR}")
    print("\nNote: Pixabay URLs are samples. Replace with real CC0 tracks from:")
    print("  - https://pixabay.com/music/")
    print("  - https://freesound.org/")
    print("  - YouTube Audio Library (manual download)")
    print("\nNext: Commit assets/ or use Modal volume for larger files.")


if __name__ == "__main__":
    main()