import pytest

from cloudcampus_mcp.config import Settings, load_env_file
from cloudcampus_mcp.errors import CloudcampusAuthError


def test_load_env_file_parses_quotes_and_comments(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        '# comment\nACCOUNT="alice"\nexport PASSWORD=\'s3cr3t\'\nEMPTY=\n',
        encoding="utf-8",
    )
    parsed = load_env_file(env_file)
    assert parsed == {"ACCOUNT": "alice", "PASSWORD": "s3cr3t", "EMPTY": ""}


def test_env_vars_override_env_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("ACCOUNT=file_user\nPASSWORD=file_pass\n", encoding="utf-8")
    monkeypatch.setenv("CLOUDCAMPUS_ACCOUNT", "env_user")
    monkeypatch.delenv("CLOUDCAMPUS_PASSWORD", raising=False)
    monkeypatch.delenv("PASSWORD", raising=False)

    s = Settings(env_path=env_file)
    assert s.has_credentials() is True
    assert s.resolve_credentials() == ("env_user", "file_pass")


def test_missing_credentials_raises_auth_error(tmp_path, monkeypatch):
    for key in ("CLOUDCAMPUS_ACCOUNT", "ACCOUNT", "CLOUDCAMPUS_PASSWORD", "PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    s = Settings(env_path=tmp_path / "missing.env")
    assert s.has_credentials() is False
    with pytest.raises(CloudcampusAuthError):
        s.resolve_credentials()


def test_settings_validation():
    with pytest.raises(ValueError):
        Settings(max_bytes=0)
    with pytest.raises(ValueError):
        Settings(request_delay_ms=-1)
    s = Settings(base_url="https://example.edu.cn/")
    assert s.base_url == "https://example.edu.cn"
    assert s.allowed_domains == ("example.edu.cn",)
