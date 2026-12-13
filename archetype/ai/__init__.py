"""Optional AI-assisted architecture rule authoring.

Everything here is opt-in: importing this package never performs network I/O.
"""

from archetype.ai.config import AIConfig, load_ai_config, save_user_ai_config
from archetype.ai.errors import AIConfigError, AIError, AIRequestError, AIResponseError

__all__ = [
    "AIConfig",
    "AIConfigError",
    "AIError",
    "AIRequestError",
    "AIResponseError",
    "load_ai_config",
    "save_user_ai_config",
]
