#!/usr/bin/env python3
"""
Queue Manager for LONG_VIDEO_AUTOMATION.
Adds discovered topics to production queue, manages priorities.
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

# Add parent to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from orchestrator.state import StateManager, VideoState


def main():
    parser = argparse.ArgumentParser(description="Manage production queue")
    parser.add_argument("--state-path", required=True, help="Path to production queue state file")
    parser.add_argument("--discovered-file", help="JSON file with discovered topics")
    parser.add_argument("--action", choices=["replenish", "list", "clear-failed"], default="replenish")
    parser.add_argument("--max-add", type=int, default=5, help="Max topics to add per run")
    args = parser.parse_args()

    state_manager = StateManager(args.state_path)
    queue = state_manager.load()

    if args.action == "list":
        print(f"Total videos: {len(queue.videos)}")
        for v in queue.videos:
            print(f"  {v.video_id}: {v.topic} [{v.state}] priority={v.priority}")
        print(f"Backlog: {state_manager.get_backlog_count()}")
        print(f"Quota today: {queue.quota_used_today}/{queue.quota_date}")
        return

    if args.action == "clear-failed":
        failed = [v for v in queue.videos if v.state == VideoState.FAILED]
        for v in failed:
            v.state = VideoState.DISCOVERED
            v.error = None
            v.retry_count = 0
        state_manager.save()
        print(f"Reset {len(failed)} failed videos to DISCOVERED")
        return

    if args.action == "replenish":
        if not args.discovered_file:
            print("Error: --discovered-file required for replenish action")
            sys.exit(1)

        with open(args.discovered_file, "r", encoding="utf-8") as f:
            discovered = json.load(f)

        topics = discovered.get("topics", [])
        if not topics:
            print("No topics to add")
            return

        # Load config for backlog target
        import yaml
        config_path = Path(__file__).parent.parent / "config" / "settings.yaml"
        backlog_target = 3
        if config_path.exists():
            with open(config_path) as f:
                cfg = yaml.safe_load(f)
                backlog_target = cfg.get("publishing", {}).get("backlog_target", 3)

        current_backlog = state_manager.get_backlog_count()
        needed = max(0, backlog_target - current_backlog)
        to_add = min(needed, args.max_add, len(topics))

        print(f"Backlog: {current_backlog}/{backlog_target}, adding {to_add} topics")

        for i, topic_data in enumerate(topics[:to_add]):
            topic = topic_data.get("topic", "")
            title = topic  # Will be replaced by script generation
            priority = int((1.0 - topic_data.get("score", 0.5)) * 100) + (to_add - i)
            video = state_manager.create_video(topic=topic, title=title, priority=priority)
            # Store research data for later phases
            state_manager.update_video(video.video_id, research_package=topic_data)
            print(f"  Added: {video.video_id} - {topic} (priority: {priority})")

        print("Queue replenished successfully")


if __name__ == "__main__":
    main()