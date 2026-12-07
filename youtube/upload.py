#!/usr/bin/env python3
"""
YouTube Upload for LONG_VIDEO_AUTOMATION.
Handles OAuth, resumable upload, scheduling, and quota tracking.
"""
from __future__ import annotations
import os
import sys
import json
import time
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Any
import google.auth
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError


def _c(config, path: str, default=None):
    """Access nested config attributes using dot notation (e.g., 'tts.voices')."""
    try:
        obj = config
        for part in path.split("."):
            obj = getattr(obj, part)
        return obj
    except AttributeError:
        return default


class YouTubeUploader:
    """YouTube Data API v3 upload with scheduling support."""

    # Quota costs (verified)
    QUOTA_COSTS = {
        "videos.insert": 1600,
        "videos.update": 50,
        "thumbnails.set": 50,
        "videos.list": 1,
    }

    def __init__(self, config: dict):
        self.config = config
        self.youtube = None
        self.quota_used_today = 0
        self.quota_limit = _c(config, "youtube.daily_quota_limit", 10000)
        self.quota_per_video = _c(config, "youtube.quota_per_video", 1600)

    def authenticate(self) -> bool:
        """Authenticate using OAuth 2.0 with refresh token."""
        creds = None

        # Load credentials from environment
        client_id = os.environ.get("YOUTUBE_CLIENT_ID")
        client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET")
        refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN")

        if not all([client_id, client_secret, refresh_token]):
            print("ERROR: Missing YouTube OAuth credentials in environment", file=sys.stderr)
            return False

        creds = Credentials(
            token=None,  # Will be refreshed
            refresh_token=refresh_token,
            client_id=client_id,
            client_secret=client_secret,
            token_uri="https://oauth2.googleapis.com/token",
            scopes=["https://www.googleapis.com/auth/youtube.upload",
                    "https://www.googleapis.com/auth/youtube",
                    "https://www.googleapis.com/auth/youtubepartner"],
        )

        # Refresh to get access token
        try:
            creds.refresh(Request())
        except Exception as e:
            print(f"ERROR: Failed to refresh OAuth token: {e}", file=sys.stderr)
            return False

        self.youtube = build("youtube", "v3", credentials=creds)
        print("YouTube API authenticated successfully")
        return True

    def check_quota(self, required: int = None) -> bool:
        """Check if sufficient quota remains."""
        required = required or self.quota_per_video
        return (self.quota_used_today + required) <= self.quota_limit

    def upload_video(
        self,
        video_path: Path,
        metadata: dict,
        thumbnail_path: Path | None = None,
        publish_at: datetime | None = None,
    ) -> dict:
        """
        Upload video to YouTube with optional scheduling.
        If publish_at is None, uploads as unlisted immediately.
        Returns dict with success status and video ID or error.
        """
        if not self.youtube:
            if not self.authenticate():
                return {"success": False, "error": "Authentication failed"}

        if not self.check_quota():
            return {"success": False, "error": f"Daily quota exceeded ({self.quota_used_today}/{self.quota_limit})"}

        # Prepare video metadata
        body = {
            "snippet": {
                "title": metadata.get("title", "Untitled")[:_c(self.config, "youtube.title_max", 100)],
                "description": metadata.get("description", "")[:_c(self.config, "youtube.description_max", 5000)],
                "tags": metadata.get("tags", [])[:_c(self.config, "youtube.tags_max", 20)],
                "categoryId": metadata.get("category_id", _c(self.config, "youtube.category_id", "27")),
                "defaultLanguage": "en",
                "defaultAudioLanguage": "en",
            },
            "status": {
                "selfDeclaredMadeForKids": False,
            },
            "recordingDetails": {
                "locationDescription": "Historical documentary"
            }
        }

        # Handle scheduling vs unlisted upload
        if publish_at:
            # Scheduled upload - must be private initially
            if publish_at.tzinfo is None:
                publish_at = publish_at.replace(tzinfo=timezone.utc)
            elif publish_at.tzinfo != timezone.utc:
                publish_at = publish_at.astimezone(timezone.utc)

            body["status"]["publishAt"] = publish_at.isoformat().replace("+00:00", "Z")
            body["status"]["privacyStatus"] = "private"  # Required for scheduled videos
            print(f"Scheduling video for: {publish_at.isoformat()} UTC")
        else:
            # Immediate unlisted upload for verification
            body["status"]["privacyStatus"] = "unlisted"
            print("Uploading as unlisted for verification")

        # Unverified app warning
        if _c(self.config, "youtube.oauth.handle_unverified_warning", True):
            if publish_at:
                print("WARNING: Unverified OAuth app - video will remain private. "
                      "Schedule via publishAt may not make video public automatically. "
                      "Manual review in YouTube Studio may be required.")
            else:
                print("NOTE: Unverified OAuth app - video uploaded as unlisted. "
                      "May need manual review in YouTube Studio to go public.")

        # Resumable upload
        media = MediaFileUpload(
            str(video_path),
            mimetype="video/*",
            resumable=True,
            chunksize=1024 * 1024 * 8,  # 8MB chunks
        )

        request = self.youtube.videos().insert(
            part="snippet,status,recordingDetails",
            body=body,
            media_body=media,
        )

        print(f"Starting upload: {video_path.name}")
        response = None
        retry = 0
        max_retries = 3

        while response is None and retry < max_retries:
            try:
                status, response = request.next_chunk()
                if status:
                    progress = int(status.progress() * 100)
                    print(f"  Upload progress: {progress}%")
            except HttpError as e:
                if e.resp.status in (500, 502, 503, 504):
                    retry += 1
                    wait = 2 ** retry * 10  # Exponential backoff: 20s, 40s, 80s
                    print(f"  Server error {e.resp.status}, retrying in {wait}s... (attempt {retry}/{max_retries})")
                    time.sleep(wait)
                else:
                    raise
            except Exception as e:
                retry += 1
                wait = 2 ** retry * 10
                print(f"  Upload error: {e}, retrying in {wait}s... (attempt {retry}/{max_retries})")
                time.sleep(wait)

        if response is None:
            return {"success": False, "error": "Upload failed after retries"}

        video_id = response.get("id")
        print(f"Upload complete! Video ID: {video_id}")

        # Update quota tracking
        self.quota_used_today += self.QUOTA_COSTS["videos.insert"]

        # Upload thumbnail if provided
        if thumbnail_path and thumbnail_path.exists():
            self.upload_thumbnail(video_id, thumbnail_path)

        # Verify scheduling
        if publish_at:
            verified = self.verify_scheduling(video_id, publish_at)
            if not verified:
                print("WARNING: Could not verify scheduled publish time")

        return {
            "success": True,
            "video_id": video_id,
            "quota_used": self.QUOTA_COSTS["videos.insert"],
            "scheduled_at": body["status"].get("publishAt"),
        }

    def upload_thumbnail(self, video_id: str, thumbnail_path: Path) -> bool:
        """Upload custom thumbnail."""
        if not self.check_quota(self.QUOTA_COSTS["thumbnails.set"]):
            print("WARNING: Insufficient quota for thumbnail")
            return False

        try:
            media = MediaFileUpload(str(thumbnail_path), mimetype="image/jpeg")
            self.youtube.thumbnails().set(
                videoId=video_id,
                media_body=media,
            ).execute()
            self.quota_used_today += self.QUOTA_COSTS["thumbnails.set"]
            print(f"Thumbnail uploaded for {video_id}")
            return True
        except HttpError as e:
            print(f"Thumbnail upload failed: {e}")
            return False

    def verify_scheduling(self, video_id: str, expected_publish_at: datetime) -> bool:
        """Verify video is correctly scheduled."""
        try:
            response = self.youtube.videos().list(
                part="status",
                id=video_id,
            ).execute()
            self.quota_used_today += self.QUOTA_COSTS["videos.list"]

            items = response.get("items", [])
            if not items:
                return False

            status = items[0].get("status", {})
            actual_publish_at = status.get("publishAt")
            privacy = status.get("privacyStatus")

            if actual_publish_at:
                # Parse and compare
                actual = datetime.fromisoformat(actual_publish_at.replace("Z", "+00:00"))
                expected = expected_publish_at.replace(tzinfo=timezone.utc) if expected_publish_at.tzinfo is None else expected_publish_at
                diff = abs((actual - expected).total_seconds())
                if diff < 60:  # Within 1 minute
                    print(f"Scheduling verified: {actual_publish_at} (privacy: {privacy})")
                    return True
                else:
                    print(f"Scheduling mismatch: expected {expected.isoformat()}, got {actual_publish_at}")
            return False
        except Exception as e:
            print(f"Scheduling verification failed: {e}")
            return False

    def update_video_metadata(self, video_id: str, metadata: dict) -> bool:
        """Update video metadata after upload."""
        if not self.check_quota(self.QUOTA_COSTS["videos.update"]):
            return False

        try:
            self.youtube.videos().update(
                part="snippet,status",
                body={
                    "id": video_id,
                    "snippet": {
                        "title": metadata.get("title", "")[:100],
                        "description": metadata.get("description", "")[:5000],
                        "tags": metadata.get("tags", [])[:20],
                        "categoryId": metadata.get("category_id", "27"),
                    },
                    "status": {
                        "privacyStatus": metadata.get("privacy_status", "private"),
                    },
                },
            ).execute()
            self.quota_used_today += self.QUOTA_COSTS["videos.update"]
            return True
        except HttpError as e:
            print(f"Metadata update failed: {e}")
            return False


def upload_video(video, config, state_manager):
    """Pipeline handler for upload phase.
    Uploads video as unlisted for verification, then can be scheduled manually.
    """
    video_id = video.video_id
    script = video.script or {}
    render_output = video.render_output or {}

    # Video files should be in local paths
    video_path = Path(render_output.get("local_path", f".render/{video_id}/{video_id}.mp4"))
    thumbnail_path = Path(render_output.get("thumbnail_path", f".render/{video_id}.jpg"))

    if not video_path.exists():
        return {"success": False, "error": f"Video file not found: {video_path}"}

    # Prepare metadata
    metadata = {
        "title": script.get("title", video.topic),
        "description": script.get("description", ""),
        "tags": script.get("tags", []),
        "category_id": _c(config, "youtube.category_id", "27"),
    }

    # Upload as unlisted for verification (not scheduled)
    uploader = YouTubeUploader(config)
    result = uploader.upload_video(
        video_path=video_path,
        metadata=metadata,
        thumbnail_path=thumbnail_path if thumbnail_path.exists() else None,
        publish_at=None,  # Upload as unlisted immediately
    )

    if result.get("success"):
        updates = {
            "youtube_video_id": result["video_id"],
            "scheduled_publish_at": None,  # Not scheduled, uploaded as unlisted
            "upload_result": result,
        }
        return {"success": True, "updates": updates}
    else:
        return {"success": False, "error": result.get("error", "Unknown upload error")}


if __name__ == "__main__":
    # Test authentication
    import yaml
    config_path = Path(__file__).parent.parent / "config" / "settings.yaml"
    with open(config_path) as f:
        config = yaml.safe_load(f)

    uploader = YouTubeUploader(config)
    if uploader.authenticate():
        print("Authentication test passed!")
    else:
        print("Authentication test failed!")
        sys.exit(1)
