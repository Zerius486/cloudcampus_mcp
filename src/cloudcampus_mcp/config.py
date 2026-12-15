"""Configuration and credential resolution for Cloudcampus MCP."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .errors import CloudcampusAuthError

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASE_URL = "https://www.cloudcampus.com.cn"


def load_env_file(path: Path) -> dict[str, str]:
    """Load key=value pairs from a .env file without external dependencies."""
    if not path.is_file():
        return {}
    env: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            env[key] = val
    return env


def _default_env_path() -> Path:
    raw = os.environ.get("CLOUDCAMPUS_ENV_PATH", "").strip()
    return Path(raw).expanduser() if raw else (ROOT / ".env")


def _default_base_url() -> str:
    raw = os.environ.get("CLOUDCAMPUS_BASE_URL", DEFAULT_BASE_URL).strip()
    return (raw or DEFAULT_BASE_URL).rstrip("/")


def _default_download_dir() -> Path:
    raw = os.environ.get("CLOUDCAMPUS_DOWNLOAD_DIR", "").strip()
    return Path(raw).expanduser() if raw else (ROOT / "downloads")


def _default_max_bytes() -> int:
    raw = os.environ.get("CLOUDCAMPUS_MAX_FILE_MB", "512").strip() or "512"
    return int(raw) * 1024 * 1024


def _default_request_delay_ms() -> int:
    raw = os.environ.get("CLOUDCAMPUS_REQUEST_DELAY_MS", "100").strip() or "100"
    return int(raw)


def _default_timeout_seconds() -> float:
    raw = os.environ.get("CLOUDCAMPUS_TIMEOUT_SECONDS", "30").strip() or "30"
    return float(raw)


@dataclass
class Settings:
    """Runtime settings resolved from environment variables and optional .env."""

    env_path: Path = field(default_factory=_default_env_path)
    base_url: str = field(default_factory=_default_base_url)
    download_dir: Path = field(default_factory=_default_download_dir)
    max_bytes: int = field(default_factory=_default_max_bytes)
    max_h5p_parse_bytes: int = 50 * 1024 * 1024
    request_delay_ms: int = field(default_factory=_default_request_delay_ms)
    timeout_seconds: float = field(default_factory=_default_timeout_seconds)
    allowed_domains: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        self.env_path = Path(self.env_path).expanduser()
        self.base_url = self.base_url.strip().rstrip("/") or DEFAULT_BASE_URL
        self.download_dir = Path(self.download_dir).expanduser()

        if self.max_bytes <= 0:
            raise ValueError("CLOUDCAMPUS_MAX_FILE_MB must be positive")
        if self.max_h5p_parse_bytes <= 0:
            raise ValueError("max_h5p_parse_bytes must be positive")
        if self.request_delay_ms < 0:
            raise ValueError("CLOUDCAMPUS_REQUEST_DELAY_MS must be non-negative")
        if self.timeout_seconds <= 0:
            raise ValueError("CLOUDCAMPUS_TIMEOUT_SECONDS must be positive")

        if not self.allowed_domains:
            base_host = (urlsplit(self.base_url).hostname or "").lower()
            extra = [
                s.strip().lower()
                for s in os.environ.get("CLOUDCAMPUS_EXTRA_DOMAINS", "").split(",")
                if s.strip()
            ]
            domains: list[str] = []
            for host in (base_host, *extra):
                if host and host not in domains:
                    domains.append(host)
            self.allowed_domains = tuple(domains)

    def _read_env_value(self, *keys: str) -> str:
        for key in keys:
            val = os.environ.get(key, "").strip()
            if val:
                return val
        file_env = load_env_file(self.env_path)
        for key in keys:
            val = file_env.get(key, "").strip()
            if val:
                return val
        return ""

    def resolve_credentials(self) -> tuple[str, str]:
        """Resolve (account, password) from env vars or .env file."""
        account = self._read_env_value("CLOUDCAMPUS_ACCOUNT", "ACCOUNT")
        password = self._read_env_value("CLOUDCAMPUS_PASSWORD", "PASSWORD")
        if not account or not password:
            raise CloudcampusAuthError(
                f"缺少账号或密码，请设置 CLOUDCAMPUS_ACCOUNT/CLOUDCAMPUS_PASSWORD 或在 {self.env_path} 中配置 ACCOUNT/PASSWORD。"
            )
        return account, password

    def has_credentials(self) -> bool:
        """Return True if non-empty account and password are available."""
        account = self._read_env_value("CLOUDCAMPUS_ACCOUNT", "ACCOUNT")
        password = self._read_env_value("CLOUDCAMPUS_PASSWORD", "PASSWORD")
        return bool(account and password)
