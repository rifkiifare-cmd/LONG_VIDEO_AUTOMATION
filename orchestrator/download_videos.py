#!/usr/bin/env python3
"""
Download rendered videos from Modal Volume to local GitHub Actions runner.
"""
from __future__ import annotations
import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from orchestrator.state import StateManager


def main():
    parser = argparse.ArgumentParser(description="Download videos from Modal volume")
    parser.add_argument("--state-path", required=True, help="Path to production queue state file")
    parser.add_argument("--video-ids", required=True, help="Comma-separated video IDs")
    args = parser.parse_args()

    state_manager = StateManager(args.state_path)
    video_ids = args.video_ids.split(",")

    # Create local temp directory
    local_dir = Path("/tmp/long-video-downloads")
    local_dir.mkdir(parents=True, exist_ok=True)

    for video_id in video_ids:
        video = state_manager.get_video(video_id)
        if not video:
            print(f"Video {video_id} not found in state")
            continue

        render_output = video.render_output or {}
        volume_video_path = render_output.get("volume_video_path", f"/videos/{video_id}.mp4")
        volume_thumbnail_path = render_output.get("volume_thumbnail_path", f"/videos/{video_id}.jpg")

        # Local paths
        local_video_path = local_dir / f"{video_id}.mp4"
        local_thumbnail_path = local_dir / f"{video_id}.jpg"

        print(f"Downloading {video_id} from Modal volume...")

        # Download video using modal volume get
        try:
            result = subprocess.run([
                "modal", "volume", "get", "long-video-videos",
                f"{video_id}.mp4", str(local_video_path)
            ], capture_output=True, text=True, timeout=300)

            if result.returncode != 0:
                print(f"Warning: modal volume get failed for video: {result.stderr}")
                # Try alternative: modal run with a download function
                result = subprocess.run([
                    "modal", "run", "-m", "modal.render", "download_video",
                    f"--video-id={video_id}", f"--output={local_video_path}"
                ], capture_output=True, text=True, timeout=300)

            if local_video_path.exists():
                print(f"Downloaded video: {local_video_path} ({local_video_path.stat().st_size / 1024 / 1024:.1f} MB)")
                state_manager.update_video(video_id, render_output={
                    **render_output,
                    "local_path": str(local_video_path)
                })
            else:
                print(f"Failed to download video for {video_id}")
                continue

        except subprocess.TimeoutExpired:
            print(f"Download timeout for {video_id}")
            continue
        except Exception as e:
            print(f"Download error for {video_id}: {e}")
            continue

        # Download thumbnail
        try:
            result = subprocess.run([
                "modal", "volume", "get", "long-video-videos",
                f"{video_id}.jpg", str(local_thumbnail_path)
            ], capture_output=True, text=True, timeout=60)

            if local_thumbnail_path.exists():
                print(f"Downloaded thumbnail: {local_thumbnail_path}")
                state_manager.update_video(video_id, render_output={
                    **render_output,
                    "thumbnail_path": str(local_thumbnail_path)
                })
        except Exception as e:
            print(f"Thumbnail download error for {video_id}: {e}")

    print("Download complete")


if __name__ == "__main__":
    main()