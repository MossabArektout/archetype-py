"""Optional AI-assisted architecture review and rule authoring.

Everything here is opt-in: importing this package never performs network I/O.
"""

from archetype.ai.config import AIConfig, load_ai_config, save_user_ai_config
from archetype.ai.errors import AIConfigError, AIError, AIRequestError, AIResponseError
from archetype.ai.review import (
    Finding,
    ReviewContext,
    ReviewReport,
    build_review_context,
    parse_review_payload,
    run_review,
    should_fail,
)

__all__ = [
    "AIConfig",
    "AIConfigError",
    "AIError",
    "AIRequestError",
    "AIResponseError",
    "Finding",
    "ReviewContext",
    "ReviewReport",
    "build_review_context",
    "load_ai_config",
    "parse_review_payload",
    "run_review",
    "save_user_ai_config",
    "should_fail",
]
