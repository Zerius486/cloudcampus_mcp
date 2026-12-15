"""Shared exceptions for Cloudcampus MCP."""


class CloudcampusError(ValueError):
    """Base error for Cloudcampus client and parser failures."""


class CloudcampusAuthError(CloudcampusError):
    """Raised when credentials are missing, login fails, or session expires."""
