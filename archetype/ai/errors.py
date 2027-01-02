"""Exceptions raised by Archetype's optional AI-assisted features."""

from __future__ import annotations


class AIError(Exception):
    """Base class for all AI integration errors."""


class AIConfigError(AIError):
    """Raised when AI configuration is missing or invalid."""


class AIRequestError(AIError):
    """Raised when the configured model endpoint cannot be reached or errors."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class AIResponseError(AIError):
    """Raised when the model returns a response that cannot be parsed."""
