"""
Render module for LONG_VIDEO_AUTOMATION.
"""
from .render_on_github_actions import render_video_github_actions as render_on_github_actions
from .validate_video import validate_video

__all__ = ["render_on_github_actions", "validate_video"]