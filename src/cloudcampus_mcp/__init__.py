"""Read-only Cloudcampus (Moodle) MCP package."""

from .client import CloudcampusClient
from .config import Settings
from .errors import CloudcampusAuthError, CloudcampusError

__all__ = [
    "CloudcampusAuthError",
    "CloudcampusClient",
    "CloudcampusError",
    "Settings",
]
