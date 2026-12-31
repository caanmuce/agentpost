from __future__ import annotations

from agentpost.adapters.base import PlatformAdapter
from agentpost.adapters.tiktok_api import TikTokApiAdapter
from agentpost.adapters.tiktok_pw import TikTokStudioPlaywrightAdapter
from agentpost.adapters.youtube_api import YouTubeApiAdapter
from agentpost.adapters.youtube_pw import YouTubeStudioPlaywrightAdapter
from agentpost.config import Settings
from agentpost.core.errors import NotFoundError


class AdapterRegistry:
    """Resolves the appropriate PlatformAdapter for a given (platform, adapter_mode)."""

    def __init__(self) -> None:
        self._adapters: dict[tuple[str, str], PlatformAdapter] = {}

    def register(self, platform: str, adapter_mode: str, adapter: PlatformAdapter) -> None:
        self._adapters[(platform, adapter_mode)] = adapter

    def get(self, platform: str, adapter_mode: str) -> PlatformAdapter:
        key = (platform, adapter_mode)
        if key not in self._adapters:
            raise NotFoundError(
                f"No adapter registered for platform={platform!r}, adapter_mode={adapter_mode!r}"
            )
        return self._adapters[key]


def build_default_adapter_registry(settings: Settings) -> AdapterRegistry:
    """Create an AdapterRegistry populated with API and Playwright adapters."""
    registry = AdapterRegistry()
    registry.register("youtube", "api", YouTubeApiAdapter(settings))
    registry.register("tiktok", "api", TikTokApiAdapter(settings))
    registry.register("youtube", "playwright", YouTubeStudioPlaywrightAdapter(settings))
    registry.register("tiktok", "playwright", TikTokStudioPlaywrightAdapter(settings))
    return registry
