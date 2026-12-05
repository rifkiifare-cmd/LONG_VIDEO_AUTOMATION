#!/usr/bin/env python3
"""
Status Report Generator for LONG_VIDEO_AUTOMATION.
Creates markdown dashboard for monitoring.
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).parent.parent))
from orchestrator.state import StateManager


def main():
    parser = argparse.ArgumentParser(description="Generate status report")
    parser.add_argument("--state-path", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    state_manager = StateManager(args.state_path)
    data = state_manager.get_dashboard_data()

    md = f"""# LONG_VIDEO_AUTOMATION - Production Status
**Generated:** {datetime.now(timezone.utc).isoformat()} UTC

## Queue Overview
- **Total Videos:** {data['total_videos']}
- **Ready for Publish (Backlog):** {data['backlog_count']} / 3 target
- **Quota Used Today:** {data['quota_used_today']} / 10,000 units
- **Quota Date:** {data['quota_date'] or 'N/A'}

## State Distribution
"""
    for state, count in data['state_counts'].items():
        if count > 0:
            md += f"- **{state}:** {count}\n"

    md += "\n## Upcoming Publications\n"
    if data['upcoming_publishes']:
        for v in data['upcoming_publishes']:
            md += f"- **{v['video_id']}**: {v['title']} — {v['scheduled_at']}\n"
    else:
        md += "- None scheduled\n"

    md += "\n## Recent Failures\n"
    if data['recent_failures']:
        for v in data['recent_failures']:
            md += f"- **{v['video_id']}**: {v['title']} — {v['error'][:100]}...\n"
    else:
        md += "- No recent failures\n"

    with open(args.output, "w", encoding="utf-8") as f:
        f.write(md)

    print(f"Status report written to {args.output}")


if __name__ == "__main__":
    main()