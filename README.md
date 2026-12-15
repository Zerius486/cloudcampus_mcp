# Cloudcampus (Moodle) 全功能只读 MCP

让支持 MCP 的 AI 客户端（如 Antigravity、Codex、Claude Desktop 等）通过 **stdio** 只读访问 [Cloudcampus](https://www.cloudcampus.com.cn)（Moodle 4.x）课程体系：涵盖课程目录、周次结构、课件查找与批量下载、作业详情与反馈、H5P 互动测验与题库提取、电子书阅读、论坛讨论、成绩单、待办截止日期、日历、通知、站内消息与课程成员列表。

## 核心特性

- **29 个只读 MCP 工具**：覆盖学习、复习、查成绩、追 DDL、下载资料全场景。
- **Moodle AJAX + HTML 双引擎**：利用 `core_courseformat_get_state`、`core_course_get_enrolled_courses_by_timeline_classification` 等官方内部只读接口，避免旧版正则遗漏折叠周次或非首页课程；完整支持 OneTopic 分页标签课程层级与标签内嵌图片/Rubric 提取。
- **H5P 与标准测验深度解析**：自动抓取 `.h5p` ZIP 包并内存解析其中的 `Column`、`MultiChoice`、`Blanks`、`TrueFalse`、`DragText`、`SingleChoiceSet`、`Dialogcards`、`Accordion`、`Essay`、`CoursePresentation`、`InteractiveVideo`、`DragQuestion`、`Crossword`、`Flashcards`、`SortParagraphs` 等内容与题库，并支持标准 `mod/quiz` 概览与答卷复盘页（`review.php`）提取。
- **严格只读安全边界**：
  - 仅允许白名单内的只读 Moodle AJAX 方法。
  - 严格校验域名与 HTTPS，拦截登录退出、编辑、提交、发帖、删除等路径。
  - 下载前校验路径边界、体积上限（默认 512 MB），原子 `.part` 写入并返回 SHA256。
  - 工具与日志绝不返回密码、`sesskey` 或本地敏感凭据。

## 1. 安装

要求 **Python >= 3.11** 与 `uv`（或 `pip`）。

```bash
cd /path/to/cloudcampus_mcp
uv sync --extra dev
```

或使用 `pip`：

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -e ".[dev]"
```

## 2. 配置凭据

复制 `.env.example` 为 `.env` 并设置权限（仅自己可读）：

```bash
cp .env.example .env
chmod 600 .env
```

填入你的 Cloudcampus 账号和密码：

```env
CLOUDCAMPUS_ACCOUNT=your_account
CLOUDCAMPUS_PASSWORD=your_password
CLOUDCAMPUS_BASE_URL=https://www.cloudcampus.com.cn
CLOUDCAMPUS_DOWNLOAD_DIR=./downloads
CLOUDCAMPUS_MAX_FILE_MB=512
CLOUDCAMPUS_REQUEST_DELAY_MS=100
```

> 兼容旧版 `.env` 中的 `ACCOUNT` 与 `PASSWORD` 变量名；进程环境变量优先级高于 `.env` 文件。

## 3. 接入 MCP 客户端

参考 [mcp-config.example.json](mcp-config.example.json)：

```json
{
  "mcpServers": {
    "cloudcampus": {
      "command": "/abs/path/to/cloudcampus_mcp/.venv/bin/python",
      "args": ["-m", "cloudcampus_mcp.server"],
      "env": {
        "CLOUDCAMPUS_ENV_PATH": "/abs/path/to/cloudcampus_mcp/.env"
      }
    }
  }
}
```

## 4. 工具一览（共 29 个）

### 基础与课程导航
| 工具名 | 说明 |
| --- | --- |
| `health_check` | 检查本地配置、下载目录与凭据就绪状态（不联网、不泄露凭据） |
| `get_profile` | 获取当前用户个人资料与选课链接 |
| `list_courses` | 列出已选修课程（支持 `all`/`inprogress`/`past`/`future`/`favourites`/`hidden`） |
| `get_recent_courses` | 获取最近访问课程 |
| `search_courses` | 按关键词搜索全站课程目录 |
| `get_course_structure` | 获取课程完整周次/章节结构（含标签层级 `section_path`）、活动列表、完成状态与 Label 说明 |
| `get_course_section` | 读取单个章节/标签页的完整正文、内嵌图片/Rubric 截图、子标签页与活动列表 |

### 课件查找与下载
| 工具名 | 说明 |
| --- | --- |
| `list_course_files` | 列出课程内指定类型/章节/关键词的模块（可选解析直链） |
| `find_course_materials` | 递归展开文件夹、资源、作业附件、页面（可选 H5P 与标签内嵌媒体），按章节/关键词与扩展名索引文件 |
| `download_file` | 下载单个文件（`mod/resource` 或 `pluginfile.php`），返回路径、大小与 SHA256 |
| `download_files` | 批量下载最多 50 个指定直链文件，逐项隔离错误并汇总结果 |
| `download_course_files` | 按课程、章节、模块或关键词批量下载文件，保留文件夹层级 |
| `get_module_content` | 通用读取页面正文、`pluginfile` 附件、外部链接与 iframe |

### 教学活动与互动内容
| 工具名 | 说明 |
| --- | --- |
| `list_assignments` | 列出课程全部作业（可选拉取提交状态与截止日期） |
| `get_assignment_detail` | 查看作业要求、附件、提交状态、已交文件与教师评分反馈 |
| `get_h5p_content` | 解析 H5P 互动课件/测验题目、媒体文件及个人作答记录 |
| `get_quiz_info` | 获取标准 Moodle 测验（`mod/quiz`）规则、时间与历次作答记录 |
| `get_quiz_review` | 只读解析已完成测验的复盘页（题干、选项、个人作答、反馈与正确答案） |
| `get_book_content` | 读取 Moodle 电子书（`mod/book`）目录与单章/全书正文 |
| `list_forum_discussions` | 列出讨论区/公告板主题列表 |
| `get_forum_discussion` | 读取单个讨论主题帖全部楼层正文与附件 |

### 成绩、日程、通知与成员
| 工具名 | 说明 |
| --- | --- |
| `get_grades_overview` | 获取全部课程总成绩概览 |
| `get_course_grades` | 获取单门课程详细成绩单（权重、得分、百分比、反馈） |
| `get_upcoming_deadlines` | 获取近期待办截止时间与逾期任务 |
| `get_calendar_events` | 获取近期或按年月的日历事件 |
| `get_notifications` | 获取系统弹窗通知及未读数 |
| `list_messages` | 获取站内私信/群聊会话列表 |
| `get_conversation_messages` | 读取指定会话内的消息历史 |
| `list_course_participants` | 列出课程教师、助教与学生（支持角色筛选） |

## 5. CLI 使用示例

```bash
uv run cloudcampus-cli health
uv run cloudcampus-cli courses --json
uv run cloudcampus-cli structure 10001
uv run cloudcampus-cli section 10001 65 --subtabs
uv run cloudcampus-cli find 10001 --ext pdf --ext pptx
uv run cloudcampus-cli download 10001 --keyword "Workshop 1" --limit 5
uv run cloudcampus-cli deadlines
uv run cloudcampus-cli grades
```

## 6. 开发与测试

```bash
uv run ruff check .
uv run pytest -v
```

## 许可证

MIT License — 见 [LICENSE](LICENSE)。
