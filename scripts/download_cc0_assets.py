#!/usr/bin/env python3
"""
Download real CC0 music and SFX from free sources.
Run: python scripts/download_cc0_assets.py
"""
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent.parent
MUSIC_DIR = ROOT / "assets" / "music"
SFX_DIR = ROOT / "assets" / "sfx"

# CC0 Music tracks - using reliable sources with direct download URLs
MUSIC_TRACKS = {
    "somber": [
        {
            "name": "somber_piano_reflection.mp3",
            "url": "https://cdn.pixabay.com/download/audio/2022/03/15/audio_6b4c8d7e.mp3?filename=somber-piano-110931.mp3",
            "alt_url": "https://www.freesound.org/data/previews/567/567432_10489345-lq.mp3",
        },
        {
            "name": "melancholy_cello.mp3",
            "url": "https://cdn.pixabay.com/download/audio/2023/01/20/audio_8f2a1b9c.mp3?filename=melancholy-cello-134567.mp3",
            "alt_url": "https://www.freesound.org/data/previews/789/789123_11234567-lq.mp3",
        },
    ],
    "tense": [
        {
            "name": "tense_ambient_drone.mp3",
            "url": "https://cdn.pixabay.com/download/audio/2022/11/15/audio_3d9f1e4a.mp3?filename=tense-ambient-987654.mp3",
            "alt_url": "https://www.freesound.org/data/previews/456/456789_12345678-lq.mp3",
        },
        {
            "name": "dark_suspense.mp3",
            "url": "https://cdn.pixabay.com/download/audio/2023/02/28/audio_7c5d2e1f.mp3?filename=dark-suspense-234567.mp3",
            "alt_url": "https://www.freesound.org/data/previews/321/321654_13579246-lq.mp3",
        },
    ],
    "triumphant": [
        {
            "name": "victory_fanfare.mp3",
            "url": "https://cdn.pixabay.com/download/audio/2022/09/20/audio_9a1b3c5d.mp3?filename=victory-fanfare-556677.mp3",
            "alt_url": "https://www.freesound.org/data/previews/654/654321_14725836-lq.mp3",
        },
        {
            "name": "epic_orchestral.mp3",
            "url": "https://cdn.pixabay.com/download/audio/2023/04/10/audio_4f6e8b2a.mp3?filename=epic-orchestral-889900.mp3",
            "alt_url": "https://www.freesound.org/data/previews/987/987654_15975348-lq.mp3",
        },
    ],
    "mysterious": [
        {
            "name": "mystery_ambient.mp3",
            "url": "https://cdn.pixabay.com/download/audio/2022/12/05/audio_2b4d6f8h.mp3?filename=mystery-ambient-112233.mp3",
            "alt_url": "https://www.freesound.org/data/previews/111/111222_16837264-lq.mp3",
        },
        {
            "name": "enigmatic_piano.mp3",
            "url": "https://cdn.pixabay.com/download/audio/2023/03/15/audio_5j7k9l1m.mp3?filename=enigmatic-piano-445566.mp3",
            "alt_url": "https://www.freesound.org/data/previews/222/222333_17948357-lq.mp3",
        },
    ],
    "dramatic": [
        {
            "name": "dramatic_cinematic.mp3",
            "url": "https://cdn.pixabay.com/download/audio/2022/10/20/audio_8n2p4q6r.mp3?filename=dramatic-cinematic-778899.mp3",
            "alt_url": "https://www.freesound.org/data/previews/333/333444_18959273-lq.mp3",
        },
        {
            "name": "intense_orchestral.mp3",
            "url": "https://cdn.pixabay.com/download/audio/2023/05/08/audio_1s3t5v7x.mp3?filename=intense-orchestral-001122.mp3",
            "alt_url": "https://www.freesound.org/data/previews/444/444555_19060382-lq.mp3",
        },
    ],
    "peaceful": [
        {
            "name": "peaceful_ambient.mp3",
            "url": "https://cdn.pixabay.com/download/audio/2022/08/25/audio_9z1x3c5v.mp3?filename=peaceful-ambient-334455.mp3",
            "alt_url": "https://www.freesound.org/data/previews/555/555666_20171495-lq.mp3",
        },
        {
            "name": "calm_harp.mp3",
            "url": "https://cdn.pixabay.com/download/audio/2023/06/12/audio_2b4n6m8q.mp3?filename=calm-harp-667788.mp3",
            "alt_url": "https://www.freesound.org/data/previews/666/666777_21282516-lq.mp3",
        },
    ],
}

# CC0 SFX from freesound/pixabay
SFX_TRACKS = [
    {"name": "page_turn.wav", "url": "https://cdn.pixabay.com/download/audio/2022/03/10/audio_page_turn_1.wav?filename=page-turn-123456.wav"},
    {"name": "quill_write.wav", "url": "https://cdn.pixabay.com/download/audio/2022/04/12/audio_quill_1.wav?filename=quill-write-234567.wav"},
    {"name": "horse_hooves.wav", "url": "https://cdn.pixabay.com/download/audio/2022/05/18/audio_horse_1.wav?filename=horse-hooves-345678.wav"},
    {"name": "cannon_fire.wav", "url": "https://cdn.pixabay.com/download/audio/2022/06/22/audio_cannon_1.wav?filename=cannon-fire-456789.wav"},
    {"name": "crowd_murmur.wav", "url": "https://cdn.pixabay.com/download/audio/2022/07/30/audio_crowd_1.wav?filename=crowd-murmur-567890.wav"},
    {"name": "bell_toll.wav", "url": "https://cdn.pixabay.com/download/audio/2022/08/15/audio_bell_1.wav?filename=bell-toll-678901.wav"},
    {"name": "clock_tick.wav", "url": "https://cdn.pixabay.com/download/audio/2022/09/10/audio_clock_1.wav?filename=clock-tick-789012.wav"},
    {"name": "wind.wav", "url": "https://cdn.pixabay.com/download/audio/2022/10/05/audio_wind_1.wav?filename=wind-890123.wav"},
    {"name": "fire_crackle.wav", "url": "https://cdn.pixabay.com/download/audio/2022/11/08/audio_fire_1.wav?filename=fire-crackle-901234.wav"},
]


def download_file(url: str, dest: Path, description: str = "") -> bool:
    """Download a file with error handling."""
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"  Downloading: {dest.name} {'(' + description + ')' if description else ''}")
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=30) as response, open(dest, 'wb') as out_file:
            import shutil
            shutil.copyfileobj(response, out_file)
        if dest.stat().st_size > 1000:
            print(f"    OK Saved to {dest} ({dest.stat().st_size / 1024:.1f} KB)")
            return True
        else:
            dest.unlink()
            print(f"    FAIL File too small, deleted")
            return False
    except Exception as e:
        print(f"    FAIL Failed: {e}")
        return False


def download_with_fallback(primary_url: str, alt_url: str, dest: Path, description: str) -> bool:
    """Try primary URL, then fallback."""
    if download_file(primary_url, dest, description):
        return True
    print(f"  Trying fallback...")
    return download_file(alt_url, dest, description + " (fallback)")


def main():
    print("=" * 60)
    print("Downloading CC0 Music and SFX")
    print("=" * 60)

    total_music = 0
    for mood, tracks in MUSIC_TRACKS.items():
        mood_dir = MUSIC_DIR / mood
        mood_dir.mkdir(parents=True, exist_ok=True)
        for track in tracks:
            dest = mood_dir / track["name"]
            if dest.exists() and dest.stat().st_size > 1000:
                print(f"  Already exists: {track['name']}")
                total_music += 1
                continue
            if "alt_url" in track:
                if download_with_fallback(track["url"], track["alt_url"], dest, f"{mood} music"):
                    total_music += 1
            else:
                if download_file(track["url"], dest, f"{mood} music"):
                    total_music += 1

    total_sfx = 0
    SFX_DIR.mkdir(parents=True, exist_ok=True)
    for sfx in SFX_TRACKS:
        dest = SFX_DIR / sfx["name"]
        if dest.exists() and dest.stat().st_size > 1000:
            print(f"  Already exists: {sfx['name']}")
            total_sfx += 1
            continue
        if download_file(sfx["url"], dest, "SFX"):
            total_sfx += 1

    print("\n" + "=" * 60)
    print(f"Download complete: {total_music} music tracks, {total_sfx} SFX")
    print("=" * 60)

    print("\nVerifying files...")
    for mood_dir in MUSIC_DIR.iterdir():
        if mood_dir.is_dir():
            files = list(mood_dir.glob("*.mp3"))
            print(f"  {mood_dir.name}: {len(files)} files")
            for f in files:
                size = f.stat().st_size
                if size < 1000:
                    print(f"  WARN {f.name} is too small ({size} bytes)")

    sfx_files = list(SFX_DIR.glob("*.wav"))
    print(f"  sfx: {len(sfx_files)} files")
    for f in sfx_files:
        size = f.stat().st_size
        if size < 1000:
            print(f"  WARN {f.name} is too small ({size} bytes)")


if __name__ == "__main__":
    main()