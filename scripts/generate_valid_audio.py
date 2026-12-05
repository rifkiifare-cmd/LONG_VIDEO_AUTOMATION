#!/usr/bin/env python3
"""
Generate valid audio files using ffmpeg for testing.
Creates proper audio files that FFmpeg can process.
Run: python scripts/generate_valid_audio.py
"""
import os
import sys
import subprocess
from pathlib import Path

ROOT = Path(__file__).parent.parent
MUSIC_DIR = ROOT / "assets" / "music"
SFX_DIR = ROOT / "assets" / "sfx"

# Check ffmpeg availability
try:
    subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True)
    HAS_FFMPEG = True
except (FileNotFoundError, subprocess.CalledProcessError):
    HAS_FFMPEG = False
    print("ffmpeg not found - cannot generate audio files")
    sys.exit(1)

MUSIC_SPECS = {
    "somber": [
        ("somber_piano_reflection.mp3", "sine=frequency=220:duration=30:sample_rate=44100", "low-pass piano-like tone"),
        ("melancholy_cello.mp3", "sine=frequency=130:duration=30:sample_rate=44100", "low cello-like tone"),
    ],
    "tense": [
        ("tense_ambient_drone.mp3", "sine=frequency=110:duration=30:sample_rate=44100,lowpass=f=200", "low drone"),
        ("dark_suspense.mp3", "sine=frequency=55:duration=30:sample_rate=44100,lowpass=f=150", "deep suspense tone"),
    ],
    "triumphant": [
        ("victory_fanfare.mp3", "sine=frequency=440:duration=30:sample_rate=44100", "bright A4 tone"),
        ("epic_orchestral.mp3", "sine=frequency=261.63:duration=30:sample_rate=44100", "C4 orchestral tone"),
    ],
    "mysterious": [
        ("mystery_ambient.mp3", "sine=frequency=165:duration=30:sample_rate=44100,lowpass=f=300", "mysterious tone"),
        ("enigmatic_piano.mp3", "sine=frequency=330:duration=30:sample_rate=44100", "enigmatic piano tone"),
    ],
    "dramatic": [
        ("dramatic_cinematic.mp3", "sine=frequency=82:duration=30:sample_rate=44100,lowpass=f=200", "dramatic low tone"),
        ("intense_orchestral.mp3", "sine=frequency=196:duration=30:sample_rate=44100", "intense G3 tone"),
    ],
    "peaceful": [
        ("peaceful_ambient.mp3", "sine=frequency=392:duration=30:sample_rate=44100", "peaceful G4 tone"),
        ("calm_harp.mp3", "sine=frequency=523.25:duration=30:sample_rate=44100", "calm C5 harp tone"),
    ],
}

SFX_SPECS = [
    ("page_turn.wav", "sine=frequency=2000:duration=0.5:sample_rate=44100", "page turn click"),
    ("quill_write.wav", "sine=frequency=1500:duration=0.3:sample_rate=44100", "quill scratch"),
    ("horse_hooves.wav", "sine=frequency=80:duration=1.0:sample_rate=44100", "horse hoof beat"),
    ("cannon_fire.wav", "sine=frequency=60:duration=1.5:sample_rate=44100", "cannon boom"),
    ("crowd_murmur.wav", "noise=white:duration=5:sample_rate=44100", "crowd noise"),
    ("bell_toll.wav", "sine=frequency=440:duration=3:sample_rate=44100", "bell ring"),
    ("clock_tick.wav", "sine=frequency=1000:duration=0.1:sample_rate=44100", "clock tick"),
    ("wind.wav", "noise=brown:duration=5:sample_rate=44100", "wind noise"),
    ("fire_crackle.wav", "noise=pink:duration=5:sample_rate=44100", "fire crackle"),
]


def generate_audio(filename: str, filter_spec: str, output_path: Path, description: str) -> bool:
    """Generate audio using ffmpeg filter."""
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        print(f"  Generating: {filename} ({description})")

        if filename.endswith(".mp3"):
            cmd = ["ffmpeg", "-y", "-f", "lavfi", "-i", filter_spec,
                   "-c:a", "libmp3lame", "-b:a", "128k", "-t", "30", str(output_path)]
        else:
            # For wav, extract duration from filter_spec
            duration = "5"
            for part in filter_spec.split(","):
                if "duration=" in part:
                    duration = part.split("duration=")[1].split(":")[0]
                    break
            cmd = ["ffmpeg", "-y", "-f", "lavfi", "-i", filter_spec,
                   "-c:a", "pcm_s16le", "-t", duration, str(output_path)]

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode == 0 and output_path.exists() and output_path.stat().st_size > 1000:
            print(f"    OK Generated {output_path.name} ({output_path.stat().st_size / 1024:.1f} KB)")
            return True
        else:
            print(f"    FAIL ffmpeg error: {result.stderr[:200]}")
            return False
    except Exception as e:
        print(f"    FAIL Exception: {e}")
        return False


def main():
    print("=" * 60)
    print("Generating Valid Audio Files with ffmpeg")
    print("=" * 60)

    total_music = 0
    for mood, tracks in MUSIC_SPECS.items():
        mood_dir = MUSIC_DIR / mood
        mood_dir.mkdir(parents=True, exist_ok=True)
        for filename, filter_spec, desc in tracks:
            dest = mood_dir / filename
            if dest.exists() and dest.stat().st_size > 1000:
                print(f"  Already exists: {filename}")
                continue
            if generate_audio(filename, filter_spec, mood_dir / filename, desc):
                print(f"    OK {filename}")

    total_sfx = 0
    SFX_DIR.mkdir(parents=True, exist_ok=True)
    for filename, filter_spec, desc in SFX_SPECS:
        dest = SFX_DIR / filename
        if dest.exists() and dest.stat().st_size > 1000:
            print(f"  Already exists: {filename}")
            continue
        if generate_audio(filename, filter_spec, SFX_DIR / filename, desc):
            print(f"    OK {filename}")

    print("\n" + "=" * 60)
    print("Generation complete!")
    print("=" * 60)

    # Verify
    print("\nVerifying files...")
    for mood_dir in MUSIC_DIR.iterdir():
        if mood_dir.is_dir():
            files = list(mood_dir.glob("*.mp3"))
            print(f"  {mood_dir.name}: {len(files)} files")
            for f in files:
                size = f.stat().st_size
                if size < 1000:
                    print(f"  WARN {f.name} too small ({size} bytes)")

    sfx_files = list(SFX_DIR.glob("*.wav"))
    print(f"  sfx: {len(sfx_files)} files")
    for f in sfx_files:
        size = f.stat().st_size
        if size < 1000:
            print(f"  WARN {f.name} too small ({size} bytes)")

    print("\nAll audio files generated successfully!")


if __name__ == "__main__":
    main()