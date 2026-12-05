#!/usr/bin/env python3
"""
Dashboard Generator for LONG_VIDEO_AUTOMATION.
Creates static HTML dashboard for GitHub Pages.
"""
from __future__ import annotations
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from orchestrator.state import StateManager


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>LONG_VIDEO_AUTOMATION - Production Dashboard</title>
    <style>
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #f5f0e8; color: #3d3d3d; line-height: 1.6; }
        .container { max-width: 1200px; margin: 0 auto; padding: 2rem; }
        header { text-align: center; margin-bottom: 2rem; padding-bottom: 1rem; border-bottom: 2px solid #c9a84c; }
        h1 { color: #1b2a4a; font-family: 'Cinzel', serif; margin-bottom: 0.5rem; }
        .subtitle { color: #666; font-size: 1.1rem; }
        .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 1.5rem; margin-bottom: 2rem; }
        .card { background: white; border-radius: 8px; padding: 1.5rem; box-shadow: 0 2px 8px rgba(0,0,0,0.08); border-left: 4px solid #c9a84c; }
        .card h3 { color: #1b2a4a; margin-bottom: 1rem; font-size: 1.1rem; }
        .stat { font-size: 2.5rem; font-weight: bold; color: #1b2a4a; }
        .stat-label { color: #666; font-size: 0.9rem; margin-top: 0.25rem; }
        .state-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 0.75rem; }
        .state-item { padding: 0.75rem; background: #faf8f3; border-radius: 6px; text-align: center; }
        .state-name { font-size: 0.8rem; color: #666; text-transform: uppercase; letter-spacing: 0.5px; }
        .state-count { font-size: 1.5rem; font-weight: bold; color: #1b2a4a; }
        .video-list { background: white; border-radius: 8px; overflow: hidden; box-shadow: 0 2px 8px rgba(0,0,0,0.08); }
        .video-list h3 { padding: 1rem 1.5rem; border-bottom: 1px solid #eee; color: #1b2a4a; }
        .video-item { display: flex; justify-content: space-between; align-items: center; padding: 1rem 1.5rem; border-bottom: 1px solid #f0f0f0; }
        .video-item:last-child { border-bottom: none; }
        .video-info { flex: 1; }
        .video-title { font-weight: 600; color: #1b2a4a; margin-bottom: 0.25rem; }
        .video-meta { font-size: 0.85rem; color: #666; }
        .video-state { padding: 0.25rem 0.75rem; border-radius: 20px; font-size: 0.75rem; font-weight: 600; text-transform: uppercase; }
        .state-discovered { background: #e8f0fe; color: #1a73e8; }
        .state-researching { background: #fff3e0; color: #e65100; }
        .state-research_complete { background: #e8f5e9; color: #2e7d32; }
        .state-scripting { background: #fff3e0; color: #e65100; }
        .state-script_complete { background: #e8f5e9; color: #2e7d32; }
        .state-generating_assets { background: #fff3e0; color: #e65100; }
        .state-assets_complete { background: #e8f5e9; color: #2e7d32; }
        .state-rendering { background: #fce4ec; color: #c2185b; }
        .state-render_complete { background: #e8f5e9; color: #2e7d32; }
        .state-validating { background: #fff3e0; color: #e65100; }
        .state-validation_passed { background: #e8f5e9; color: #2e7d32; }
        .state-validation_failed { background: #ffebee; color: #c62828; }
        .state-uploading { background: #fce4ec; color: #c2185b; }
        .state-upload_complete { background: #e8f5e9; color: #2e7d32; }
        .state-scheduled { background: #e3f2fd; color: #1565c0; }
        .state-published { background: #e8f5e9; color: #2e7d32; }
        .state-failed { background: #ffebee; color: #c62828; }
        .footer { text-align: center; margin-top: 2rem; padding-top: 1rem; border-top: 1px solid #ddd; color: #888; font-size: 0.9rem; }
        .updated { font-family: monospace; }
    </style>
</head>
<body>
    <div class="container">
        <header>
            <h1>LONG_VIDEO_AUTOMATION</h1>
            <p class="subtitle">Automated Historical Documentary Production</p>
            <p class="updated">Last updated: {{ updated }}</p>
        </header>

        <div class="grid">
            <div class="card">
                <h3>Production Backlog</h3>
                <div class="stat">{{ backlog_count }}</div>
                <div class="stat-label">/ 3 target videos ready</div>
            </div>
            <div class="card">
                <h3>Total Videos</h3>
                <div class="stat">{{ total_videos }}</div>
                <div class="stat-label">in pipeline</div>
            </div>
            <div class="card">
                <h3>YouTube Quota Today</h3>
                <div class="stat">{{ quota_used }}</div>
                <div class="stat-label">/ 10,000 units</div>
            </div>
            <div class="card">
                <h3>Success Rate</h3>
                <div class="stat">{{ success_rate }}%</div>
                <div class="stat-label">completed without failure</div>
            </div>
        </div>

        <div class="card" style="margin-bottom: 2rem;">
            <h3>State Distribution</h3>
            <div class="state-grid">
                {% for state, count in state_counts.items() %}
                {% if count > 0 %}
                <div class="state-item">
                    <div class="state-name">{{ state.replace('_', ' ').title() }}</div>
                    <div class="state-count">{{ count }}</div>
                </div>
                {% endif %}
                {% endfor %}
            </div>
        </div>

        <div class="video-list">
            <h3>Upcoming Publications</h3>
            {% if upcoming %}
            {% for video in upcoming %}
            <div class="video-item">
                <div class="video-info">
                    <div class="video-title">{{ video.title }}</div>
                    <div class="video-meta">ID: {{ video.video_id }} • Scheduled: {{ video.scheduled_at }}</div>
                </div>
                <span class="video-state state-scheduled">Scheduled</span>
            </div>
            {% endfor %}
            {% else %}
            <div class="video-item">
                <div class="video-info">
                    <div class="video-title">No videos scheduled</div>
                    <div class="video-meta">Run topic discovery to replenish queue</div>
                </div>
            </div>
            {% endif %}
        </div>

        <div class="video-list" style="margin-top: 1.5rem;">
            <h3>Recent Pipeline Activity</h3>
            {% if recent %}
            {% for video in recent %}
            <div class="video-item">
                <div class="video-info">
                    <div class="video-title">{{ video.title }}</div>
                    <div class="video-meta">ID: {{ video.video_id }} • Updated: {{ video.updated_at }}</div>
                </div>
                <span class="video-state state-{{ video.state }}">{{ video.state.replace('_', ' ').title() }}</span>
            </div>
            {% endfor %}
            {% else %}
            <div class="video-item">
                <div class="video-info">
                    <div class="video-title">No recent activity</div>
                </div>
            </div>
            {% endif %}
        </div>

        <div class="footer">
            <p>LONG_VIDEO_AUTOMATION — Automated YouTube Documentary Production</p>
            <p>Running on GitHub Actions + Modal GPU + Cloudflare R2</p>
        </div>
    </div>
</body>
</html>
"""


def main():
    parser = argparse.ArgumentParser(description="Generate dashboard HTML")
    parser.add_argument("--state-path", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    state_manager = StateManager(args.state_path)
    data = state_manager.get_dashboard_data()

    # Calculate success rate
    completed = data['state_counts'].get('published', 0) + data['state_counts'].get('scheduled', 0)
    failed = data['state_counts'].get('failed', 0)
    total_done = completed + failed
    success_rate = round((completed / total_done * 100) if total_done > 0 else 100, 1)

    # Get recent videos (last 10 updated)
    queue = state_manager.load()
    recent_videos = sorted(queue.videos, key=lambda v: v.updated_at, reverse=True)[:10]

    template_data = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "total_videos": data['total_videos'],
        "backlog_count": data['backlog_count'],
        "quota_used": data['quota_used_today'],
        "success_rate": success_rate,
        "state_counts": data['state_counts'],
        "upcoming": data['upcoming_publishes'],
        "recent": [
            {
                "video_id": v.video_id,
                "title": v.title,
                "state": v.state,
                "updated_at": v.updated_at[:19].replace("T", " "),
            }
            for v in recent_videos
        ],
    }

    from jinja2 import Template
    template = Template(HTML_TEMPLATE)
    html = template.render(**template_data)

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")

    print(f"Dashboard generated: {output_path}")


if __name__ == "__main__":
    main()