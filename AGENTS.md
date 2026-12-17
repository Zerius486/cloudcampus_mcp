# `cloudcampus_mcp` 工程规范

## 目录分工
- `src/cloudcampus_mcp/`：只读 Cloudcampus (Moodle) MCP 服务（`server.py`）与 CLI（`cli.py`）。
- `tests/`：`test_client.py`、`test_config.py`、`test_h5p.py`、`test_parsers.py`、`test_protocol.py`。

## 核心约束
- **严格只读安全边界**：仅允许白名单内的只读 Moodle AJAX 方法；严禁引入编辑、提交、发帖、删除等写接口。
- **域名与下载防护**：严格校验 HTTPS 与域名白名单，下载前检查路径边界与体积上限，采用 `.part` 原子写入。
- **凭证脱敏**：真实凭据留在本地 `.env`（已 gitignore），工具输出与日志严禁泄露密码或 `sesskey`。

## 验证与提交
- 运行测试与检查：`.venv/bin/python -m pytest`（或 `uv run pytest`）。
- 提交信息遵循中文 Conventional Commits；推送 `origin`（GitHub）后同步推送 `forgejo` 镜像。
