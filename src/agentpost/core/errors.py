from __future__ import annotations


class AgentPostError(Exception):
    """Base exception for AgentPost domain errors."""


class ValidationError(AgentPostError):
    """Raised when metadata, timezone, datetime, or asset validation fails."""

    def __init__(self, message: str, *, details: list[str] | None = None) -> None:
        super().__init__(message)
        self.details = details or [message]


class ConflictError(AgentPostError):
    """Raised when a state transition or mutation is not allowed."""


class NotFoundError(AgentPostError):
    """Raised when a requested channel or publication does not exist."""


class QuotaExceededError(AgentPostError):
    """Raised when a channel's daily API quota budget is exhausted."""


class AmbiguousUploadError(AgentPostError):
    """Raised when a video upload POST times out or fails ambiguously before returning a remote ID.

    The worker must transition the publication to ``needs_review`` rather than blindly retrying,
    to prevent duplicate uploads.
    """


class PermanentPlatformError(AgentPostError):
    """Raised on non-retryable 4xx platform API errors."""
