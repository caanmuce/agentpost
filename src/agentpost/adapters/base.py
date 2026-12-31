from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

from agentpost.sources.base import ResolvedAssets

StepCallback = Callable[[str, str | None, str | None], None]


@dataclass(frozen=True)
class PublishResult:
    status: Literal["published", "scheduled_remote"]
    remote_video_id: str
    remote_url: str
    steps_completed: list[str] = field(default_factory=list)
    quota_cost: int = 0
    warnings: list[str] = field(default_factory=list)


@runtime_checkable
class PlatformAdapter(Protocol):
    """Contract implemented by all YouTube and TikTok publishing adapters."""

    name: str
    supports_native_schedule: bool
    max_schedule_ahead_days: int | None

    def validate_publication(self, pub: Any) -> list[str]: ...

    def estimate_quota_cost(self, pub: Any) -> int: ...

    def publish(
        self,
        pub: Any,
        assets: ResolvedAssets,
        *,
        dry_run: bool = False,
        on_step_complete: StepCallback | None = None,
    ) -> PublishResult: ...
