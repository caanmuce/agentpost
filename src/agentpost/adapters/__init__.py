"""Platform adapters (official APIs and optional Playwright Studio automation)."""

from agentpost.adapters.base import PlatformAdapter, PublishResult, StepCallback
from agentpost.adapters.registry import AdapterRegistry, build_default_adapter_registry
from agentpost.adapters.tiktok_api import TikTokApiAdapter
from agentpost.adapters.youtube_api import YouTubeApiAdapter

__all__ = [
    "AdapterRegistry",
    "PlatformAdapter",
    "PublishResult",
    "StepCallback",
    "TikTokApiAdapter",
    "YouTubeApiAdapter",
    "build_default_adapter_registry",
]
