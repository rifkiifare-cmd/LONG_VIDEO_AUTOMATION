"""
State management for LONG_VIDEO_AUTOMATION.
Handles production queue, video state machine, and persistence.
"""
from __future__ import annotations
import json
import uuid
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any
import portalocker


class VideoState(str, Enum):
    DISCOVERED = "discovered"
    RESEARCHING = "researching"
    RESEARCH_COMPLETE = "research_complete"
    SCRIPTING = "scripting"
    SCRIPT_COMPLETE = "script_complete"
    GENERATING_ASSETS = "generating_assets"
    ASSETS_COMPLETE = "assets_complete"
    RENDERING = "rendering"
    RENDER_COMPLETE = "render_complete"
    VALIDATING = "validating"
    VALIDATION_PASSED = "validation_passed"
    VALIDATION_FAILED = "validation_failed"
    UPLOADING = "uploading"
    UPLOAD_COMPLETE = "upload_complete"
    SCHEDULED = "scheduled"
    PUBLISHED = "published"
    FAILED = "failed"


@dataclass
class VideoMetadata:
    video_id: str
    topic: str
    title: str
    description: str
    tags: list[str]
    state: VideoState
    created_at: str  # ISO 8601
    updated_at: str
    scheduled_publish_at: str | None = None
    youtube_video_id: str | None = None
    research_package: dict | None = None
    script: dict | None = None
    assets: dict | None = None
    render_output: dict | None = None
    validation_result: dict | None = None
    upload_result: dict | None = None
    error: str | None = None
    retry_count: int = 0
    priority: int = 0  # Higher = more urgent


@dataclass
class ProductionQueue:
    videos: list[VideoMetadata] = field(default_factory=list)
    topic_registry: set[str] = field(default_factory=set)  # Normalized topic hashes
    last_topic_check: str | None = None
    quota_used_today: int = 0
    quota_date: str | None = None  # YYYY-MM-DD


class StateManager:
    """Manages persistent production state with file locking."""

    def __init__(self, state_path: str | Path):
        self.state_path = Path(state_path)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.state_path.with_suffix(".lock")
        self._queue: ProductionQueue | None = None

    def load(self) -> ProductionQueue:
        if self._queue is not None:
            return self._queue

        if self.state_path.exists():
            with open(self.state_path, "r", encoding="utf-8") as f:
                portalocker.lock(f, portalocker.LOCK_SH)
                try:
                    data = json.load(f)
                finally:
                    portalocker.unlock(f)

            queue = ProductionQueue(
                videos=[VideoMetadata(**v) for v in data.get("videos", [])],
                topic_registry=set(data.get("topic_registry", [])),
                last_topic_check=data.get("last_topic_check"),
                quota_used_today=data.get("quota_used_today", 0),
                quota_date=data.get("quota_date"),
            )
        else:
            queue = ProductionQueue()

        self._queue = queue
        return queue

    def save(self) -> None:
        if self._queue is None:
            return

        # Reset daily quota if date changed
        today = datetime.now(timezone.utc).date().isoformat()
        if self._queue.quota_date != today:
            self._queue.quota_used_today = 0
            self._queue.quota_date = today

        data = {
            "videos": [asdict(v) for v in self._queue.videos],
            "topic_registry": list(self._queue.topic_registry),
            "last_topic_check": self._queue.last_topic_check,
            "quota_used_today": self._queue.quota_used_today,
            "quota_date": self._queue.quota_date,
        }

        # Atomic write with lock
        with open(self.state_path, "w", encoding="utf-8") as f:
            portalocker.lock(f, portalocker.LOCK_EX)
            try:
                json.dump(data, f, indent=2, ensure_ascii=False)
            finally:
                portalocker.unlock(f)

    def add_video(self, video: VideoMetadata) -> None:
        queue = self.load()
        queue.videos.append(video)
        # Add topic to registry
        topic_hash = self._normalize_topic(video.topic)
        queue.topic_registry.add(topic_hash)
        self.save()

    def update_video(self, video_id: str, **updates) -> VideoMetadata | None:
        queue = self.load()
        for video in queue.videos:
            if video.video_id == video_id:
                for key, value in updates.items():
                    if hasattr(video, key):
                        setattr(video, key, value)
                video.updated_at = datetime.now(timezone.utc).isoformat()
                self.save()
                return video
        return None

    def get_video(self, video_id: str) -> VideoMetadata | None:
        queue = self.load()
        for video in queue.videos:
            if video.video_id == video_id:
                return video
        return None

    def get_videos_by_state(self, state: VideoState) -> list[VideoMetadata]:
        queue = self.load()
        return [v for v in queue.videos if v.state == state]

    def get_ready_for_next_phase(self, max_count: int = 1) -> list[VideoMetadata]:
        """Get videos ready to advance, ordered by priority."""
        queue = self.load()
        # State transitions that can proceed automatically
        ready_states = {
            VideoState.DISCOVERED: VideoState.RESEARCHING,
            VideoState.RESEARCH_COMPLETE: VideoState.SCRIPTING,
            VideoState.SCRIPT_COMPLETE: VideoState.GENERATING_ASSETS,
            VideoState.ASSETS_COMPLETE: VideoState.RENDERING,
            VideoState.RENDER_COMPLETE: VideoState.VALIDATING,
            VideoState.VALIDATION_PASSED: VideoState.UPLOADING,
        }
        candidates = []
        for video in queue.videos:
            if video.state in ready_states and video.retry_count < 3:
                candidates.append(video)
        # Sort by priority (desc), then created_at (asc)
        candidates.sort(key=lambda v: (-v.priority, v.created_at))
        return candidates[:max_count]

    def get_backlog_count(self) -> int:
        """Count videos in SCHEDULED or later states."""
        queue = self.load()
        ready_states = {VideoState.SCHEDULED, VideoState.PUBLISHED}
        return sum(1 for v in queue.videos if v.state in ready_states)

    def needs_replenishment(self, target: int = 3) -> bool:
        return self.get_backlog_count() < target

    def can_upload_today(self, quota_per_video: int, daily_limit: int) -> bool:
        queue = self.load()
        return (queue.quota_used_today + quota_per_video) <= daily_limit

    def record_quota_usage(self, units: int) -> None:
        queue = self.load()
        queue.quota_used_today += units
        self.save()

    def is_duplicate_topic(self, topic: str) -> bool:
        queue = self.load()
        topic_hash = self._normalize_topic(topic)
        return topic_hash in queue.topic_registry

    def register_topic(self, topic: str) -> None:
        queue = self.load()
        topic_hash = self._normalize_topic(topic)
        queue.topic_registry.add(topic_hash)
        self.save()

    @staticmethod
    def _normalize_topic(topic: str) -> str:
        """Create a normalized hash for duplicate detection."""
        import hashlib
        normalized = topic.lower().strip()
        # Remove common words
        for word in ["the", "a", "an", "of", "and", "in", "on", "at", "to", "for"]:
            normalized = normalized.replace(f" {word} ", " ")
        return hashlib.sha256(normalized.encode()).hexdigest()[:16]

    def create_video(self, topic: str, title: str, priority: int = 0) -> VideoMetadata:
        """Create a new video entry in DISCOVERED state."""
        now = datetime.now(timezone.utc).isoformat()
        video = VideoMetadata(
            video_id=str(uuid.uuid4())[:8],
            topic=topic,
            title=title,
            description="",
            tags=[],
            state=VideoState.DISCOVERED,
            created_at=now,
            updated_at=now,
            priority=priority,
        )
        self.add_video(video)
        return video

    def get_dashboard_data(self) -> dict:
        """Return data for monitoring dashboard."""
        queue = self.load()
        state_counts = {}
        for state in VideoState:
            state_counts[state.value] = sum(1 for v in queue.videos if v.state == state)

        upcoming = sorted(
            [v for v in queue.videos if v.scheduled_publish_at],
            key=lambda v: v.scheduled_publish_at or "",
        )[:5]

        return {
            "total_videos": len(queue.videos),
            "state_counts": state_counts,
            "backlog_count": self.get_backlog_count(),
            "quota_used_today": queue.quota_used_today,
            "quota_date": queue.quota_date,
            "upcoming_publishes": [
                {
                    "video_id": v.video_id,
                    "title": v.title,
                    "scheduled_at": v.scheduled_publish_at,
                }
                for v in upcoming
            ],
            "recent_failures": [
                {"video_id": v.video_id, "title": v.title, "error": v.error}
                for v in queue.videos
                if v.state == VideoState.FAILED
            ][-5:],
        }