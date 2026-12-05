"""
Configuration loader for LONG_VIDEO_AUTOMATION.
Loads settings.yaml and provides typed access to all configuration.
"""
from __future__ import annotations
import os
import re
from pathlib import Path
from typing import Any
import yaml
from dataclasses import dataclass


@dataclass
class VideoConfig:
    target_duration_seconds: int
    target_word_count: int
    target_scenes: int
    resolution: str
    fps: int
    codec: str
    crf: int
    preset: str
    audio_codec: str
    audio_bitrate: str
    pixel_format: str

    @property
    def width(self) -> int:
        return int(self.resolution.split("x")[0])

    @property
    def height(self) -> int:
        return int(self.resolution.split("x")[1])


@dataclass
class PublishingConfig:
    schedule: list[dict]
    backlog_target: int
    upload_advance_hours: int


@dataclass
class TopicSelectionConfig:
    min_years_ago: int
    min_visual_assets: int
    max_topic_age_days: int
    duplicate_threshold: float
    sources: list[str]


@dataclass
class LLMConfig:
    provider: str
    model: str
    temperature: float
    max_tokens: int
    system_prompt_file: str


@dataclass
class TTSConfig:
    primary: str
    voices: list[str]
    fallback: str
    coqui_model: str
    speaking_rate: float
    pause_between_sentences: float
    pause_between_paragraphs: float


@dataclass
class AssetsConfig:
    stable_diffusion: dict
    manim: dict
    music: dict
    sfx: dict


@dataclass
class YouTubeConfig:
    api_version: str
    quota_per_video: int
    daily_quota_limit: int
    max_uploads_per_day: int
    privacy_status: str
    category_id: str
    tags_max: int
    title_max: int
    description_max: int
    oauth: dict


@dataclass
class ModalConfig:
    gpu_type: str
    max_containers: int
    timeout_seconds: int
    volumes: list[dict]
    secrets: list[str]


@dataclass
class GitHubActionsConfig:
    runner: str
    job_timeout_hours: int
    artifact_retention_days: int
    cache_retention_days: int


@dataclass
class MonitoringConfig:
    dashboard_enabled: bool
    alert_webhook: str
    log_retention_days: int
    health_check_cron: str


@dataclass
class StorageConfig:
    provider: str
    bucket: str
    backup_paths: list[str]
    retention_days: int


@dataclass
class VisualStyleConfig:
    colors: dict
    fonts: dict
    motion: dict


@dataclass
class Settings:
    project: dict
    video: VideoConfig
    publishing: PublishingConfig
    topic_selection: TopicSelectionConfig
    llm: LLMConfig
    tts: TTSConfig
    assets: AssetsConfig
    youtube: YouTubeConfig
    modal: ModalConfig
    github_actions: GitHubActionsConfig
    monitoring: MonitoringConfig
    storage: StorageConfig
    visual_style: VisualStyleConfig


class ConfigLoader:
    _instance: Settings | None = None
    _config_path: Path | None = None

    @classmethod
    def load(cls, config_path: str | Path | None = None) -> Settings:
        if cls._instance is not None and config_path is None:
            return cls._instance

        if config_path is None:
            base = Path(__file__).parent.parent
            config_path = base / "config" / "settings.yaml"

        config_path = Path(config_path)
        if not config_path.exists():
            raise FileNotFoundError(f"Configuration file not found: {config_path}")

        with open(config_path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)

        raw = cls._resolve_env_vars(raw)

        cls._instance = Settings(
            project=raw["project"],
            video=VideoConfig(**raw["video"]),
            publishing=PublishingConfig(**raw["publishing"]),
            topic_selection=TopicSelectionConfig(**raw["topic_selection"]),
            llm=LLMConfig(**raw["llm"]),
            tts=TTSConfig(**raw["tts"]),
            assets=AssetsConfig(**raw["assets"]),
            youtube=YouTubeConfig(**raw["youtube"]),
            modal=ModalConfig(**raw["modal"]),
            github_actions=GitHubActionsConfig(**raw["github_actions"]),
            monitoring=MonitoringConfig(**raw["monitoring"]),
            storage=StorageConfig(**raw["storage"]),
            visual_style=VisualStyleConfig(**raw["visual_style"]),
        )
        cls._config_path = config_path
        return cls._instance

    @classmethod
    def _resolve_env_vars(cls, obj: Any) -> Any:
        """Recursively resolve ${ENV_VAR} placeholders. Leave ${{ secrets.NAME }} for GitHub Actions."""
        if isinstance(obj, str):
            def replace_env(match):
                var_name = match.group(1)
                return os.environ.get(var_name, match.group(0))
            obj = re.sub(r"\$\{([^}]+)\}", replace_env, obj)
        elif isinstance(obj, dict):
            return {k: cls._resolve_env_vars(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [cls._resolve_env_vars(item) for item in obj]
        return obj

    @classmethod
    def get(cls) -> Settings:
        if cls._instance is None:
            return cls.load()
        return cls._instance

    @classmethod
    def reload(cls) -> Settings:
        cls._instance = None
        return cls.load()


def get_config() -> Settings:
    return ConfigLoader.get()