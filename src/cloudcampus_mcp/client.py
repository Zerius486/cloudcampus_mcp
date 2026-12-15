"""Strictly read-only HTTP and Moodle AJAX client for Cloudcampus."""

from __future__ import annotations

import hashlib
import html
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

import httpx

from .config import Settings
from .errors import CloudcampusAuthError, CloudcampusError
from .h5p import parse_h5p_package
from .parsers import (
    clean_html_text,
    parse_assign_page,
    parse_book_page,
    parse_course_grades,
    parse_course_page_enrichment,
    parse_course_section_page,
    parse_course_tabs,
    parse_folder_page,
    parse_forum_discussion,
    parse_forum_page,
    parse_grades_overview,
    parse_h5p_page,
    parse_h5p_report,
    parse_home_courses,
    parse_login_error,
    parse_login_token,
    parse_module_content,
    parse_moodle_cfg,
    parse_participants,
    parse_profile,
    parse_quiz_review_page,
    parse_quiz_view_page,
    safe_filename,
)

DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

ALLOWED_AJAX_METHODS: frozenset[str] = frozenset(
    {
        "core_course_get_enrolled_courses_by_timeline_classification",
        "core_course_get_recent_courses",
        "core_course_search_courses",
        "core_courseformat_get_state",
        "core_calendar_get_action_events_by_timesort",
        "core_calendar_get_action_events_by_course",
        "core_calendar_get_calendar_upcoming_view",
        "core_calendar_get_calendar_monthly_view",
        "core_calendar_get_calendar_event_by_id",
        "message_popup_get_popup_notifications",
        "message_popup_get_unread_popup_notification_count",
        "core_message_get_conversations",
        "core_message_get_unread_conversations_count",
        "core_message_get_conversation_messages",
    }
)

VALID_COURSE_CLASSIFICATIONS = frozenset(
    {"all", "inprogress", "past", "future", "favourites", "hidden"}
)

MUTATING_PATH_RE = re.compile(
    r"/(?:logout|delete|remove|editsubmission|modedit|edit|post|processattempt|startattempt)\.php$",
    re.I,
)


def _format_ts(ts: int | float | None) -> str:
    if not ts:
        return ""
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()
    except (ValueError, OSError, OverflowError):
        return ""


def _unescape_text(val: Any) -> str:
    if val is None:
        return ""
    return re.sub(r"\s+", " ", html.unescape(str(val))).strip()


def _validate_numeric_id(value: str, label: str = "ID") -> str:
    cleaned = str(value).strip()
    if not cleaned or not cleaned.isdigit():
        raise CloudcampusError(f"无效的 {label}：{value!r}（必须是纯数字）。")
    return cleaned


class CloudcampusClient:
    """Stateful, strictly read-only Moodle client for Cloudcampus."""

    def __init__(self, settings: Settings | None = None, transport: Any = None) -> None:
        self.settings = settings or Settings()
        self.http = httpx.Client(
            transport=transport,
            timeout=self.settings.timeout_seconds,
            follow_redirects=False,
            headers={
                "User-Agent": DEFAULT_UA,
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            },
        )
        self._logged_in = False
        self._sesskey = ""
        self._user_id: int | None = None
        self._home_html: str | None = None
        self._courses_cache: list[dict[str, Any]] | None = None
        self._course_tabs_cache: dict[str, list[dict[str, Any]]] = {}
        self._last_request_at = 0.0

    def close(self) -> None:
        self.http.close()

    def _pace(self) -> None:
        delay = self.settings.request_delay_ms / 1000.0
        if delay <= 0:
            return
        now = time.monotonic()
        elapsed = now - self._last_request_at
        if self._last_request_at > 0 and elapsed < delay:
            time.sleep(delay - elapsed)
        self._last_request_at = time.monotonic()

    def validate_url(self, url: str) -> str:
        """Validate that URL points to an allowed Cloudcampus domain and read-only path."""
        full = urljoin(self.settings.base_url + "/", url.strip())
        parsed = urlsplit(full)
        host = (parsed.hostname or "").lower()
        base_parsed = urlsplit(self.settings.base_url)

        allow_http_local = (
            base_parsed.scheme == "http"
            and (base_parsed.hostname or "").lower() in ("localhost", "127.0.0.1")
            and host == (base_parsed.hostname or "").lower()
        )
        if parsed.scheme != "https" and not allow_http_local:
            raise CloudcampusError("只允许 HTTPS Cloudcampus 资源地址。")
        if parsed.username or parsed.password:
            raise CloudcampusError("不允许在 URL 中嵌入账号密码。")
        if parsed.port not in (None, 443) and not allow_http_local:
            raise CloudcampusError("不允许非标准端口 URL。")

        if not any(
            host == d or host.endswith("." + d) for d in self.settings.allowed_domains
        ):
            raise CloudcampusError(
                f"域名 {host!r} 不在允许列表中；如需扩展请配置 CLOUDCAMPUS_EXTRA_DOMAINS。"
            )

        if MUTATING_PATH_RE.search(parsed.path):
            raise CloudcampusError("只读服务禁止访问修改、提交、删除或退出接口。")

        return full

    def _update_cfg_from_html(self, html_str: str) -> None:
        cfg = parse_moodle_cfg(html_str)
        if cfg.get("sesskey"):
            self._sesskey = str(cfg["sesskey"])
        uid = cfg.get("userId")
        if uid is not None and str(uid).isdigit() and int(uid) > 0:
            self._user_id = int(uid)

    def _is_login_redirect(self, resp: httpx.Response) -> bool:
        if "/login/" in str(resp.url):
            return True
        if resp.is_redirect:
            loc = resp.headers.get("Location", "")
            if "/login/" in loc:
                return True
        return False

    def login(self) -> str:
        """Authenticate against Moodle login form and cache sesskey and userId."""
        account, password = self.settings.resolve_credentials()
        login_url = f"{self.settings.base_url}/login/index.php"

        self._pace()
        resp = self.http.get(login_url, follow_redirects=True)
        resp.raise_for_status()

        token = parse_login_token(resp.text)
        if not token:
            raise CloudcampusAuthError("登录页未找到 logintoken，站点结构可能已变化。")

        self._pace()
        post_resp = self.http.post(
            login_url,
            data={
                "anchor": "",
                "logintoken": token,
                "username": account,
                "password": password,
            },
            follow_redirects=True,
        )
        post_resp.raise_for_status()

        if "/login/" in str(post_resp.url):
            err_msg = parse_login_error(post_resp.text) or "未知登录错误"
            raise CloudcampusAuthError(f"Cloudcampus 登录失败：{err_msg}")

        self._logged_in = True
        self._home_html = post_resp.text
        self._update_cfg_from_html(post_resp.text)
        return post_resp.text

    def ensure_logged_in(self) -> None:
        if not self._logged_in:
            self.login()

    def _get(
        self,
        url: str,
        *,
        follow_redirects: bool = True,
    ) -> httpx.Response:
        full_url = self.validate_url(url)
        self.ensure_logged_in()

        self._pace()
        resp = self.http.get(full_url, follow_redirects=follow_redirects)

        if self._is_login_redirect(resp) or resp.status_code in (401, 403):
            self.login()
            self._pace()
            resp = self.http.get(full_url, follow_redirects=follow_redirects)
            if self._is_login_redirect(resp):
                raise CloudcampusAuthError("会话已失效且重新登录失败。")

        if resp.is_redirect and follow_redirects:
            # Handle any manual redirect loop safety
            loc = resp.headers.get("Location", "")
            if loc:
                self.validate_url(urljoin(full_url, loc))

        if not resp.is_redirect:
            resp.raise_for_status()
            if "text/html" in resp.headers.get("Content-Type", ""):
                self._update_cfg_from_html(resp.text)
        return resp

    def _ensure_sesskey(self) -> tuple[str, int]:
        self.ensure_logged_in()
        if not self._sesskey or self._user_id is None:
            resp = self._get(f"{self.settings.base_url}/my/")
            self._update_cfg_from_html(resp.text)
        if not self._sesskey:
            raise CloudcampusAuthError("未能获取有效的 Moodle sesskey。")
        return self._sesskey, int(self._user_id or 0)

    def call_ajax(self, methodname: str, args: dict[str, Any] | None = None) -> Any:
        """Invoke an allowlisted read-only Moodle AJAX service method."""
        if methodname not in ALLOWED_AJAX_METHODS:
            raise CloudcampusError(f"禁止调用未列入只读白名单的 AJAX 接口：{methodname!r}")

        payload_args = args or {}
        for attempt in range(2):
            sesskey, _ = self._ensure_sesskey()
            endpoint = f"{self.settings.base_url}/lib/ajax/service.php?sesskey={sesskey}&info={methodname}"
            self.validate_url(endpoint)
            self._pace()
            resp = self.http.post(
                endpoint,
                json=[{"index": 0, "methodname": methodname, "args": payload_args}],
            )
            if resp.status_code in (401, 403) and attempt == 0:
                self.login()
                continue
            resp.raise_for_status()
            raw = resp.json()
            item = raw[0] if isinstance(raw, list) and raw else raw
            if isinstance(item, dict) and item.get("error"):
                exc = item.get("exception") or {}
                code = str(exc.get("errorcode", ""))
                msg = str(exc.get("message", "AJAX 调用失败"))
                if code in ("servicerequireslogin", "invalidsesskey") and attempt == 0:
                    self.login()
                    continue
                raise CloudcampusError(f"Moodle AJAX 错误 ({code or 'unknown'}): {msg}")
            return item.get("data") if isinstance(item, dict) else item

        raise CloudcampusAuthError("Moodle AJAX 会话重试后仍失败。")

    def _resolve_module_url(self, url: str = "", cmid: str = "", module_type: str = "") -> str:
        if url.strip():
            return self.validate_url(url.strip())
        cid = _validate_numeric_id(cmid, "cmid")
        mtype = (module_type or "").strip().lower()
        if not mtype or not re.fullmatch(r"[a-z0-9_]+", mtype):
            raise CloudcampusError("提供 cmid 时必须同时提供有效的 module_type（如 assign/h5pactivity/book/forum/page/folder/resource）。")
        return self.validate_url(f"{self.settings.base_url}/mod/{mtype}/view.php?id={cid}")

    # ------------------------------------------------------------------
    # Tool implementations
    # ------------------------------------------------------------------

    def health_check(self) -> dict[str, Any]:
        """Return local configuration readiness without network I/O or exposing secrets."""
        return {
            "service": "cloudcampus_mcp",
            "base_url": self.settings.base_url,
            "env_path": str(self.settings.env_path.resolve()),
            "env_file_exists": self.settings.env_path.is_file(),
            "credentials_configured": self.settings.has_credentials(),
            "download_dir": str(self.settings.download_dir.resolve()),
            "max_file_bytes": self.settings.max_bytes,
            "request_delay_ms": self.settings.request_delay_ms,
            "allowed_domains": list(self.settings.allowed_domains),
        }

    def get_profile(self) -> dict[str, Any]:
        """Fetch current user profile details and course links."""
        resp = self._get(f"{self.settings.base_url}/user/profile.php")
        data = parse_profile(resp.text, self.settings.base_url)
        data["user_id"] = str(self._user_id or "")
        return data

    def list_courses(
        self,
        classification: str = "all",
        sort: str = "fullname",
        refresh: bool = False,
    ) -> list[dict[str, Any]]:
        """List enrolled courses via Moodle AJAX with HTML fallback."""
        cls_norm = (classification or "all").strip().lower()
        if cls_norm not in VALID_COURSE_CLASSIFICATIONS:
            raise CloudcampusError(
                f"无效的 classification={classification!r}，可选：{sorted(VALID_COURSE_CLASSIFICATIONS)}"
            )

        if cls_norm == "all" and not refresh and self._courses_cache is not None:
            return list(self._courses_cache)

        try:
            data = self.call_ajax(
                "core_course_get_enrolled_courses_by_timeline_classification",
                {
                    "classification": cls_norm,
                    "limit": 0,
                    "offset": 0,
                    "sort": sort or "fullname",
                },
            )
            raw_courses = (data or {}).get("courses", []) if isinstance(data, dict) else []
            courses = [
                {
                    "course_id": str(c.get("id", "")),
                    "title": _unescape_text(c.get("fullname")),
                    "shortname": _unescape_text(c.get("shortname")),
                    "category": _unescape_text(c.get("coursecategory")),
                    "progress": c.get("progress"),
                    "startdate": _format_ts(c.get("startdate")),
                    "enddate": _format_ts(c.get("enddate")),
                    "is_favourite": bool(c.get("isfavourite", False)),
                    "hidden": bool(c.get("hidden", False)),
                    "summary": clean_html_text(str(c.get("summary") or ""), max_chars=500),
                    "url": str(
                        c.get("viewurl")
                        or f"{self.settings.base_url}/course/view.php?id={c.get('id')}"
                    ),
                }
                for c in raw_courses
            ]
            if cls_norm == "all":
                self._courses_cache = list(courses)
            return courses
        except CloudcampusAuthError:
            raise
        except CloudcampusError:
            # Fallback to HTML home page parsing if AJAX is unavailable
            home_html = (
                self.login()
                if (refresh or not self._logged_in or not self._home_html)
                else self._get(f"{self.settings.base_url}/").text
            )
            self._home_html = home_html
            return parse_home_courses(home_html, self.settings.base_url)

    def get_recent_courses(self, limit: int = 10) -> list[dict[str, Any]]:
        """Get recently accessed courses."""
        _, uid = self._ensure_sesskey()
        lim = max(1, min(int(limit), 50))
        data = self.call_ajax(
            "core_course_get_recent_courses",
            {"userid": uid, "limit": lim},
        )
        items = data if isinstance(data, list) else []
        return [
            {
                "course_id": str(c.get("id", "")),
                "title": _unescape_text(c.get("fullname")),
                "shortname": _unescape_text(c.get("shortname")),
                "category": _unescape_text(c.get("coursecategory")),
                "progress": c.get("progress"),
                "url": str(
                    c.get("viewurl")
                    or f"{self.settings.base_url}/course/view.php?id={c.get('id')}"
                ),
            }
            for c in items
        ]

    def search_courses(self, query: str, page: int = 0, per_page: int = 20) -> dict[str, Any]:
        """Search Cloudcampus course catalog by keyword."""
        q = query.strip()
        if not q:
            raise CloudcampusError("搜索关键词 query 不能为空。")
        data = self.call_ajax(
            "core_course_search_courses",
            {
                "criterianame": "search",
                "criteriavalue": q,
                "page": max(0, int(page)),
                "perpage": max(1, min(int(per_page), 50)),
            },
        )
        raw_courses = (data or {}).get("courses", []) if isinstance(data, dict) else []
        return {
            "total": int((data or {}).get("total", len(raw_courses))),
            "page": max(0, int(page)),
            "courses": [
                {
                    "course_id": str(c.get("id", "")),
                    "title": _unescape_text(c.get("fullname")),
                    "shortname": _unescape_text(c.get("shortname")),
                    "category": _unescape_text(c.get("categoryname")),
                    "summary": clean_html_text(str(c.get("summary") or ""), max_chars=500),
                    "url": f"{self.settings.base_url}/course/view.php?id={c.get('id')}",
                }
                for c in raw_courses
            ],
        }

    def _course_title_lookup(self, course_id: str, fallback: str = "") -> str:
        try:
            for c in self.list_courses():
                if str(c.get("course_id")) == str(course_id):
                    return str(c.get("title") or fallback)
        except CloudcampusError:
            pass
        return fallback or f"course_{course_id}"

    def get_course_structure(
        self,
        course_id: str,
        include_labels: bool = True,
        include_completion: bool = True,
    ) -> dict[str, Any]:
        """Get full section -> module hierarchy for a course."""
        cid = _validate_numeric_id(course_id, "course_id")

        state_raw = self.call_ajax("core_courseformat_get_state", {"courseid": int(cid)})
        if isinstance(state_raw, str):
            state = json.loads(state_raw)
        elif isinstance(state_raw, dict):
            state = state_raw
        else:
            raise CloudcampusError("无法解析课程结构状态 JSON。")

        enrichment: dict[str, Any] = {"course_title": "", "sections": {}, "cms": {}}
        tabs: list[dict[str, Any]] = self._course_tabs_cache.get(cid, [])
        if include_labels or include_completion:
            resp = self._get(f"{self.settings.base_url}/course/view.php?id={cid}")
            enrichment = parse_course_page_enrichment(resp.text, self.settings.base_url)
            tabs = parse_course_tabs(resp.text, self.settings.base_url)
            self._course_tabs_cache[cid] = tabs
        elif cid not in self._course_tabs_cache:
            try:
                resp = self._get(f"{self.settings.base_url}/course/view.php?id={cid}")
                tabs = parse_course_tabs(resp.text, self.settings.base_url)
                self._course_tabs_cache[cid] = tabs
            except CloudcampusAuthError:
                raise
            except CloudcampusError:
                tabs = []

        cm_by_id: dict[str, dict[str, Any]] = {}
        for cm in state.get("cm", []):
            cmid = str(cm.get("id", ""))
            if not cmid:
                continue
            mod_type = str(cm.get("module") or "")
            if not include_labels and mod_type == "label":
                continue
            extra = enrichment.get("cms", {}).get(cmid, {})
            entry: dict[str, Any] = {
                "cmid": cmid,
                "module": mod_type,
                "name": _unescape_text(cm.get("name")),
                "visible": bool(cm.get("visible", True)),
                "user_visible": bool(cm.get("uservisible", True)),
                "url": str(cm.get("url") or "").replace("&amp;", "&"),
            }
            if "completion" in extra:
                entry["completion"] = extra["completion"]
            if "completion_detail" in extra:
                entry["completion_detail"] = extra["completion_detail"]
            if "availability" in extra:
                entry["availability"] = extra["availability"]
            if "label_text" in extra:
                entry["label_text"] = extra["label_text"]
            if extra.get("file_links"):
                entry["file_links"] = extra["file_links"]
            cm_by_id[cmid] = entry

        top_tab_by_num = {t["section_number"]: t["title"] for t in tabs}
        current_parent = ""
        sections_out: list[dict[str, Any]] = []
        for sec in state.get("section", []):
            sec_id = str(sec.get("id", ""))
            sec_num = sec.get("number", sec.get("section"))
            sec_num_int = int(sec_num) if str(sec_num).isdigit() else None
            sec_title = _unescape_text(sec.get("title") or sec.get("rawtitle"))
            if top_tab_by_num and sec_num_int in top_tab_by_num:
                current_parent = (
                    top_tab_by_num[sec_num_int]
                    if sec_num_int is not None and sec_num_int > 0
                    else ""
                )
                parent_section = ""
                section_path = sec_title
            elif top_tab_by_num:
                parent_section = current_parent
                section_path = (
                    f"{current_parent} / {sec_title}"
                    if current_parent and sec_title
                    else (current_parent or sec_title)
                )
            else:
                parent_section = ""
                section_path = sec_title

            sec_extra = enrichment.get("sections", {}).get(sec_id, {})
            modules = [
                cm_by_id[str(cmid)]
                for cmid in (sec.get("cmlist") or [])
                if str(cmid) in cm_by_id
            ]
            sections_out.append(
                {
                    "section_id": sec_id,
                    "number": sec_num,
                    "title": sec_title,
                    "parent_section": parent_section,
                    "section_path": section_path,
                    "section_url": str(
                        sec.get("sectionurl")
                        or f"{self.settings.base_url}/course/view.php?id={cid}&section={sec_num}"
                    ),
                    "visible": bool(sec.get("visible", True)),
                    "summary": sec_extra.get("summary", ""),
                    "modules": modules,
                }
            )

        course_title = self._course_title_lookup(
            cid, fallback=enrichment.get("course_title") or f"course_{cid}"
        )
        return {
            "course_id": cid,
            "course_title": course_title,
            "is_tabbed_course": bool(tabs),
            "tabs": tabs,
            "section_count": len(sections_out),
            "module_count": sum(len(s["modules"]) for s in sections_out),
            "sections": sections_out,
        }

    def get_course_section(
        self,
        course_id: str,
        section_number: int,
        include_subtabs: bool = False,
    ) -> dict[str, Any]:
        """Fetch rendered HTML content (labels, images, summaries, subtabs, modules) for a specific course tab/section."""
        cid = _validate_numeric_id(course_id, "course_id")
        sec_num = int(section_number)
        if sec_num < 0:
            raise CloudcampusError(f"无效的 section_number={section_number!r}（不能为负数）。")

        resp = self._get(f"{self.settings.base_url}/course/view.php?id={cid}&section={sec_num}")
        parsed = parse_course_section_page(
            resp.text, str(resp.url), self.settings.base_url, sec_num
        )
        parsed["course_id"] = cid

        if include_subtabs:
            subtab_contents: list[dict[str, Any]] = []
            all_links = list(parsed["file_links"])
            child_tabs = [
                t
                for t in parsed.get("subtabs", [])
                if t["section_number"] != sec_num and t["title"].lower() != "index"
            ]
            for tab in child_tabs[:10]:
                sub_resp = self._get(tab["url"])
                sub_parsed = parse_course_section_page(
                    sub_resp.text,
                    str(sub_resp.url),
                    self.settings.base_url,
                    tab["section_number"],
                )
                subtab_contents.append(sub_parsed)
                all_links.extend(sub_parsed["file_links"])
            parsed["subtab_contents"] = subtab_contents
            parsed["all_file_links"] = list(dict.fromkeys(all_links))

        return parsed

    def list_course_files(
        self,
        course_id: str,
        include_all_types: bool = False,
        module_types: list[str] | None = None,
        section: str = "",
        keyword: str = "",
        resolve_urls: bool = False,
    ) -> dict[str, Any]:
        """List modules/files in a course with optional filtering and direct URL resolution."""
        struct = self.get_course_structure(
            course_id, include_labels=False, include_completion=False
        )
        if module_types:
            allowed_types = {t.strip().lower() for t in module_types if t.strip()}
        elif include_all_types:
            allowed_types = {
                "resource",
                "folder",
                "page",
                "url",
                "assign",
                "book",
                "h5pactivity",
                "quiz",
                "forum",
                "questionnaire",
            }
        else:
            allowed_types = {"resource", "folder"}

        sec_filter = section.strip().lower()
        kw_filter = keyword.strip().lower()
        items: list[dict[str, Any]] = []

        for sec in struct["sections"]:
            sec_title = str(sec.get("title") or "")
            sec_path = str(sec.get("section_path") or sec_title)
            sec_num = str(sec.get("number", ""))
            if (
                sec_filter
                and sec_filter not in sec_title.lower()
                and sec_filter not in sec_path.lower()
                and sec_filter != sec_num
            ):
                continue
            for mod in sec["modules"]:
                mtype = mod["module"].lower()
                if mtype not in allowed_types:
                    continue
                if (
                    kw_filter
                    and kw_filter not in mod["name"].lower()
                    and kw_filter not in sec_title.lower()
                    and kw_filter not in sec_path.lower()
                ):
                    continue
                entry: dict[str, Any] = {
                    "cmid": mod["cmid"],
                    "module_type": mtype,
                    "name": mod["name"],
                    "section": sec_title,
                    "section_path": sec_path,
                    "section_number": sec.get("number"),
                    "url": mod["url"],
                    "user_visible": mod.get("user_visible", True),
                }
                if resolve_urls and mod["url"] and mtype in ("resource", "folder", "h5pactivity"):
                    entry["download_urls"] = [
                        f["url"] for f in self.resolve_module_files(mtype, mod["url"])
                    ]
                items.append(entry)

        return {
            "course_id": struct["course_id"],
            "course_title": struct["course_title"],
            "count": len(items),
            "items": items,
        }

    def resolve_module_files(
        self, module_type: str, module_url: str
    ) -> list[dict[str, str]]:
        """Resolve a module page into downloadable pluginfile.php entries."""
        full_url = self.validate_url(module_url)
        mtype = module_type.lower()

        if mtype == "resource":
            resp = self._get(full_url, follow_redirects=False)
            if resp.is_redirect:
                loc = resp.headers.get("Location", "")
                if loc:
                    resolved = self.validate_url(urljoin(full_url, loc))
                    name = unquote(urlsplit(resolved).path).rsplit("/", 1)[-1]
                    return [{"name": name, "folder_path": "", "url": resolved}]
            parsed = parse_module_content(resp.text, str(resp.url), self.settings.base_url)
            return [
                {
                    "name": unquote(urlsplit(u).path).rsplit("/", 1)[-1],
                    "folder_path": "",
                    "url": u,
                }
                for u in parsed["file_links"]
            ]

        if mtype == "folder":
            resp = self._get(full_url)
            parsed = parse_folder_page(resp.text, self.settings.base_url)
            return parsed["files"]

        if mtype == "h5pactivity":
            resp = self._get(full_url)
            parsed = parse_h5p_page(resp.text, str(resp.url), self.settings.base_url)
            if parsed.get("package_url"):
                u = parsed["package_url"]
                name = unquote(urlsplit(u).path).rsplit("/", 1)[-1]
                return [{"name": name, "folder_path": "", "url": u}]
            return []

        if mtype == "assign":
            resp = self._get(full_url)
            parsed = parse_assign_page(resp.text, str(resp.url), self.settings.base_url)
            files = []
            for item in [*parsed["intro_attachments"], *parsed["submitted_files"]]:
                files.append(
                    {"name": item["name"], "folder_path": "", "url": item["url"]}
                )
            return files

        if mtype in ("page", "book"):
            resp = self._get(full_url)
            parsed = parse_module_content(resp.text, str(resp.url), self.settings.base_url)
            return [
                {
                    "name": unquote(urlsplit(u).path).rsplit("/", 1)[-1],
                    "folder_path": "",
                    "url": u,
                }
                for u in parsed["file_links"]
            ]

        return []

    def find_course_materials(
        self,
        course_id: str,
        keyword: str = "",
        extensions: list[str] | None = None,
        section: str = "",
        include_h5p: bool = False,
        include_section_media: bool = False,
        max_modules: int = 200,
    ) -> dict[str, Any]:
        """Recursively expand folders/resources/assignments/pages (and optional section media) to index files."""
        target_types = ["resource", "folder", "assign", "page"]
        if include_h5p:
            target_types.append("h5pactivity")

        listed = self.list_course_files(
            course_id=course_id,
            module_types=target_types,
            section=section,
        )
        items = listed["items"]
        cap = max(1, min(int(max_modules), 500))
        complete = len(items) <= cap
        scanned = 0

        kw = keyword.strip().lower()
        exts = {
            e.strip().lower().lstrip(".")
            for e in (extensions or [])
            if e.strip()
        }

        files_out: list[dict[str, Any]] = []
        seen_urls: set[str] = set()

        def _append_file(
            *,
            fname: str,
            module_type: str,
            module_name: str,
            cmid: str,
            sec_title: str,
            sec_path: str,
            fpath: str,
            url: str,
        ) -> None:
            if not url or url in seen_urls:
                return
            ext = fname.rsplit(".", 1)[-1].lower() if "." in fname else ""
            if exts and ext not in exts:
                return
            haystack = f"{fname} {fpath} {sec_path} {module_name}".lower()
            if kw and kw not in haystack:
                return
            seen_urls.add(url)
            files_out.append(
                {
                    "name": fname,
                    "extension": ext,
                    "module_type": module_type,
                    "module_name": module_name,
                    "cmid": cmid,
                    "section": sec_title,
                    "section_path": sec_path,
                    "folder_path": fpath,
                    "url": url,
                }
            )

        for mod in items[:cap]:
            if not mod["url"] or not mod.get("user_visible", True):
                continue
            scanned += 1
            try:
                resolved = self.resolve_module_files(mod["module_type"], mod["url"])
            except CloudcampusError:
                complete = False
                continue

            for f in resolved:
                fname = f["name"]
                fpath = (
                    f"{mod['name']}/{f['folder_path']}"
                    if f.get("folder_path") and mod["module_type"] == "folder"
                    else (mod["name"] if mod["module_type"] == "folder" else "")
                )
                _append_file(
                    fname=fname,
                    module_type=mod["module_type"],
                    module_name=mod["name"],
                    cmid=mod["cmid"],
                    sec_title=mod["section"],
                    sec_path=mod.get("section_path", mod["section"]),
                    fpath=fpath,
                    url=f["url"],
                )

        if include_section_media:
            cid = listed["course_id"]
            struct = self.get_course_structure(
                cid, include_labels=True, include_completion=False
            )
            sec_filter = section.strip().lower()
            matched_sections = [
                sec
                for sec in struct["sections"]
                if not sec_filter
                or sec_filter in str(sec.get("title") or "").lower()
                or sec_filter in str(sec.get("section_path") or "").lower()
                or sec_filter == str(sec.get("number", ""))
            ]
            if struct.get("is_tabbed_course"):
                sec_cap = min(cap, 40)
                if len(matched_sections) > sec_cap:
                    complete = False
                for sec in matched_sections[:sec_cap]:
                    sec_num = sec.get("number")
                    if sec_num is None or not str(sec_num).isdigit():
                        continue
                    try:
                        rendered = self.get_course_section(
                            cid, int(sec_num), include_subtabs=False
                        )
                    except CloudcampusError:
                        complete = False
                        continue
                    for media_url in rendered.get("file_links", []):
                        fname = unquote(urlsplit(media_url).path).rsplit("/", 1)[-1] or "media"
                        _append_file(
                            fname=fname,
                            module_type="section_media",
                            module_name=str(sec.get("title") or ""),
                            cmid="",
                            sec_title=str(sec.get("title") or ""),
                            sec_path=str(sec.get("section_path") or sec.get("title") or ""),
                            fpath="",
                            url=media_url,
                        )
            else:
                for sec in matched_sections:
                    sec_title = str(sec.get("title") or "")
                    sec_path = str(sec.get("section_path") or sec_title)
                    for mod in sec.get("modules", []):
                        if mod.get("module") != "label":
                            continue
                        for media_url in mod.get("file_links", []):
                            fname = unquote(urlsplit(media_url).path).rsplit("/", 1)[-1] or "media"
                            _append_file(
                                fname=fname,
                                module_type="section_media",
                                module_name=sec_title,
                                cmid=str(mod.get("cmid") or ""),
                                sec_title=sec_title,
                                sec_path=sec_path,
                                fpath="",
                                url=media_url,
                            )

        return {
            "course_id": listed["course_id"],
            "course_title": listed["course_title"],
            "complete": complete,
            "scanned_modules": scanned,
            "count": len(files_out),
            "files": files_out,
        }

    @staticmethod
    def _filename_from_headers(headers: httpx.Headers, final_url: str) -> str:
        cd = headers.get("Content-Disposition", "")
        fn_star = re.search(r"filename\*=UTF-8''([^;]+)", cd, re.I)
        if fn_star:
            return safe_filename(unquote(fn_star.group(1)))
        fn_plain = re.search(r'filename="?([^";]+)"?', cd, re.I)
        if fn_plain:
            return safe_filename(unquote(fn_plain.group(1)))
        path_name = Path(unquote(urlsplit(final_url).path)).name
        return safe_filename(path_name or "download.bin")

    def download_file(
        self,
        url: str,
        output_dir: Path | str | None = None,
        filename: str = "",
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """Download a single Moodle resource/pluginfile URL safely to disk."""
        full_url = self.validate_url(url)
        if "/mod/resource/view.php" in full_url:
            resolved = self.resolve_module_files("resource", full_url)
            if not resolved:
                raise CloudcampusError("未能从 resource 页面解析出可下载文件 URL。")
            full_url = resolved[0]["url"]

        dest_dir = (
            Path(output_dir).expanduser().resolve()
            if output_dir
            else self.settings.download_dir.resolve()
        )
        dest_dir.mkdir(parents=True, exist_ok=True)

        if filename:
            if "/" in filename or "\\" in filename or ".." in filename:
                raise CloudcampusError("filename 不能包含目录分隔符或 ..。")
            forced_name = safe_filename(filename)
        else:
            forced_name = ""

        self.ensure_logged_in()
        for attempt in range(2):
            self._pace()
            with self.http.stream("GET", full_url, follow_redirects=True) as resp:
                if self._is_login_redirect(resp) and attempt == 0:
                    self.login()
                    continue
                if self._is_login_redirect(resp):
                    raise CloudcampusAuthError("下载文件时会话过期且重登失败。")
                resp.raise_for_status()

                final_url = str(resp.url)
                self.validate_url(final_url)

                ctype = resp.headers.get("Content-Type", "").lower()
                if "text/html" in ctype and "/pluginfile.php" not in final_url:
                    raise CloudcampusError(
                        "目标地址返回 HTML 页面而非文件二进制流，请使用 get_module_content。"
                    )

                clen = resp.headers.get("Content-Length")
                if clen and clen.isdigit() and int(clen) > self.settings.max_bytes:
                    raise CloudcampusError(
                        f"文件大小（{clen} bytes）超过限制（{self.settings.max_bytes} bytes）。"
                    )

                fname = forced_name or self._filename_from_headers(resp.headers, final_url)
                target = (dest_dir / fname).resolve()
                if target.parent != dest_dir:
                    raise CloudcampusError("目标路径越界，已拒绝写入。")

                if target.exists() and target.stat().st_size > 0 and not overwrite:
                    digest = self._sha256_file(target)
                    return {
                        "path": str(target),
                        "filename": target.name,
                        "size_bytes": target.stat().st_size,
                        "sha256": digest,
                        "source_url": full_url,
                        "skipped": True,
                    }

                tmp = dest_dir / f".{fname}.part"
                total = 0
                hasher = hashlib.sha256()
                try:
                    with tmp.open("wb") as fh:
                        for chunk in resp.iter_bytes(65536):
                            if not chunk:
                                continue
                            total += len(chunk)
                            if total > self.settings.max_bytes:
                                raise CloudcampusError(
                                    f"下载流体积超过限制（{self.settings.max_bytes} bytes）。"
                                )
                            hasher.update(chunk)
                            fh.write(chunk)
                    tmp.replace(target)
                except Exception:
                    tmp.unlink(missing_ok=True)
                    raise

                return {
                    "path": str(target),
                    "filename": target.name,
                    "size_bytes": total,
                    "sha256": hasher.hexdigest(),
                    "source_url": full_url,
                    "skipped": False,
                }

        raise CloudcampusAuthError("下载重试失败。")

    @staticmethod
    def _sha256_file(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    def download_files(
        self,
        urls: list[str],
        output_dir: Path | str | None = None,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """Download up to 50 direct resource/pluginfile URLs sequentially with per-item error isolation."""
        if not urls:
            raise CloudcampusError("urls 不能为空。")
        if len(urls) > 50:
            raise CloudcampusError("单次最多批量下载 50 个文件。")

        unique_urls = list(dict.fromkeys(u.strip() for u in urls if u and u.strip()))
        if not unique_urls:
            raise CloudcampusError("没有有效的可下载 URL。")

        results: list[dict[str, Any]] = []
        downloaded_count = 0
        skipped_count = 0
        error_count = 0

        for u in unique_urls:
            try:
                data = self.download_file(u, output_dir=output_dir, overwrite=overwrite)
                if data.get("skipped"):
                    skipped_count += 1
                else:
                    downloaded_count += 1
                results.append({"url": u, "ok": True, **data})
            except (CloudcampusError, httpx.HTTPError, OSError) as exc:
                error_count += 1
                results.append({"url": u, "ok": False, "error": str(exc)})

        return {
            "total": len(unique_urls),
            "downloaded_count": downloaded_count,
            "skipped_count": skipped_count,
            "error_count": error_count,
            "results": results,
        }

    def download_course_files(
        self,
        course_id: str,
        output_dir: Path | str | None = None,
        module_url: str = "",
        cmid: str = "",
        section: str = "",
        keyword: str = "",
        include_h5p: bool = False,
        limit: int = 0,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """Download files from a course, section, or specific module."""
        cid = _validate_numeric_id(course_id, "course_id")
        root_out = (
            Path(output_dir).expanduser().resolve()
            if output_dir
            else self.settings.download_dir.resolve()
        )

        target_types = ["resource", "folder"]
        if include_h5p:
            target_types.append("h5pactivity")

        listed = self.list_course_files(
            course_id=cid,
            module_types=target_types,
            section=section,
            keyword=keyword if not (module_url or cmid) else "",
        )
        course_title = listed["course_title"]
        modules = listed["items"]

        if module_url or cmid:
            norm_url = self.validate_url(module_url) if module_url else ""
            filtered = [
                m
                for m in modules
                if (norm_url and m["url"] == norm_url) or (cmid and m["cmid"] == str(cmid).strip())
            ]
            if not filtered and norm_url:
                mtype = (
                    "folder"
                    if "/mod/folder/" in norm_url
                    else "h5pactivity"
                    if "/mod/h5pactivity/" in norm_url
                    else "resource"
                )
                filtered = [
                    {
                        "cmid": cmid,
                        "module_type": mtype,
                        "name": "selected_module",
                        "url": norm_url,
                        "user_visible": True,
                    }
                ]
            modules = filtered

        course_dir = root_out / f"{cid}_{safe_filename(course_title, 80)}"
        downloaded: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        count = 0

        for mod in modules:
            if limit and count >= limit:
                break
            if not mod.get("url") or not mod.get("user_visible", True):
                continue
            try:
                file_entries = self.resolve_module_files(mod["module_type"], mod["url"])
            except CloudcampusError as exc:
                errors.append({"module": mod["name"], "error": str(exc)})
                continue

            for f in file_entries:
                if limit and count >= limit:
                    break
                sub_parts = []
                if mod["module_type"] == "folder":
                    sub_parts.append(safe_filename(mod["name"], 80))
                if f.get("folder_path"):
                    for seg in str(f["folder_path"]).split("/"):
                        if seg.strip():
                            sub_parts.append(safe_filename(seg, 60))
                target_dir = course_dir.joinpath(*sub_parts) if sub_parts else course_dir

                try:
                    res = self.download_file(
                        f["url"],
                        output_dir=target_dir,
                        overwrite=overwrite,
                    )
                    if res["skipped"]:
                        skipped.append(res)
                    else:
                        downloaded.append(res)
                    count += 1
                except CloudcampusError as exc:
                    errors.append({"url": f["url"], "error": str(exc)})

        return {
            "course_id": cid,
            "course_title": course_title,
            "output_dir": str(course_dir),
            "downloaded": downloaded,
            "skipped": skipped,
            "errors": errors,
        }

    def get_module_content(
        self,
        url: str = "",
        cmid: str = "",
        module_type: str = "",
        max_chars: int = 20000,
    ) -> dict[str, Any]:
        """Fetch readable text, pluginfile links, external links, and iframes for a module."""
        target = self._resolve_module_url(url=url, cmid=cmid, module_type=module_type)
        resp = self._get(target)
        return parse_module_content(
            resp.text,
            str(resp.url),
            self.settings.base_url,
            max_chars=max(500, min(int(max_chars), 100000)),
        )

    def list_assignments(
        self, course_id: str, include_status: bool = False
    ) -> dict[str, Any]:
        """List all assignments in a course, optionally fetching status/due dates."""
        listed = self.list_course_files(course_id=course_id, module_types=["assign"])
        assignments: list[dict[str, Any]] = []
        for mod in listed["items"]:
            entry: dict[str, Any] = {
                "cmid": mod["cmid"],
                "name": mod["name"],
                "section": mod["section"],
                "url": mod["url"],
                "user_visible": mod.get("user_visible", True),
            }
            if include_status and mod["url"] and mod.get("user_visible", True):
                try:
                    detail = self.get_assignment_detail(url=mod["url"])
                    entry["activity_dates"] = detail["activity_dates"]
                    entry["submission_status"] = detail["submission_status"]
                    entry["feedback"] = detail["feedback"]
                except CloudcampusError as exc:
                    entry["status_error"] = str(exc)
            assignments.append(entry)

        return {
            "course_id": listed["course_id"],
            "course_title": listed["course_title"],
            "count": len(assignments),
            "assignments": assignments,
        }

    def get_assignment_detail(self, url: str = "", cmid: str = "") -> dict[str, Any]:
        """Fetch full assignment prompt, dates, submission status, files, and feedback."""
        target = self._resolve_module_url(url=url, cmid=cmid, module_type="assign")
        resp = self._get(target)
        return parse_assign_page(resp.text, str(resp.url), self.settings.base_url)

    def get_h5p_content(
        self,
        url: str = "",
        cmid: str = "",
        include_attempts: bool = True,
    ) -> dict[str, Any]:
        """Extract H5P interactive content/quiz questions and optional attempt report."""
        target = self._resolve_module_url(url=url, cmid=cmid, module_type="h5pactivity")
        resp = self._get(target)
        page_info = parse_h5p_page(resp.text, str(resp.url), self.settings.base_url)

        package_data: dict[str, Any] = {}
        if page_info.get("package_url"):
            pkg_url = self.validate_url(page_info["package_url"])
            self._pace()
            pkg_resp = self.http.get(pkg_url, follow_redirects=True)
            if self._is_login_redirect(pkg_resp):
                self.login()
                self._pace()
                pkg_resp = self.http.get(pkg_url, follow_redirects=True)
            pkg_resp.raise_for_status()
            if len(pkg_resp.content) > self.settings.max_h5p_parse_bytes:
                raise CloudcampusError("H5P 压缩包过大，已跳过内存解析（可用 download_file 下载）。")
            package_data = parse_h5p_package(
                pkg_resp.content,
                max_uncompressed_bytes=self.settings.max_h5p_parse_bytes,
            )

        attempts: list[dict[str, Any]] = []
        if include_attempts and page_info.get("report_url"):
            try:
                rep_resp = self._get(page_info["report_url"])
                attempts = parse_h5p_report(rep_resp.text)
            except CloudcampusError:
                pass

        return {
            **page_info,
            "package": package_data,
            "attempts": attempts,
        }

    def get_quiz_info(self, url: str = "", cmid: str = "") -> dict[str, Any]:
        """Read standard Moodle quiz overview, dates, rules, and attempt history."""
        target = self._resolve_module_url(url=url, cmid=cmid, module_type="quiz")
        resp = self._get(target)
        return parse_quiz_view_page(resp.text, str(resp.url), self.settings.base_url)

    def get_quiz_review(self, url: str = "", attempt_id: str = "") -> dict[str, Any]:
        """Read-only inspection of a completed Moodle quiz attempt review page."""
        if url.strip():
            target = self.validate_url(url.strip())
        else:
            aid = _validate_numeric_id(attempt_id, "attempt_id")
            target = self.validate_url(
                f"{self.settings.base_url}/mod/quiz/review.php?attempt={aid}"
            )
        resp = self._get(target)
        return parse_quiz_review_page(resp.text, str(resp.url), self.settings.base_url)

    def get_book_content(
        self,
        url: str = "",
        cmid: str = "",
        chapter_id: str = "",
        all_chapters: bool = True,
        max_chapters: int = 50,
    ) -> dict[str, Any]:
        """Read a Moodle Book module's TOC and one or all chapters."""
        target = self._resolve_module_url(url=url, cmid=cmid, module_type="book")
        if chapter_id.strip():
            cid_param = _validate_numeric_id(chapter_id, "chapter_id")
            sep = "&" if "?" in target else "?"
            target = f"{target}{sep}chapterid={cid_param}"

        resp = self._get(target)
        first = parse_book_page(resp.text, str(resp.url), self.settings.base_url)

        if chapter_id.strip() or not all_chapters or not first["toc"]:
            return {
                "title": first["title"],
                "final_url": first["final_url"],
                "toc": first["toc"],
                "chapters": [first["current_chapter"]],
            }

        cap = max(1, min(int(max_chapters), 100))
        chapters: list[dict[str, Any]] = []
        cur = first["current_chapter"]
        seen_urls = {first["final_url"]}
        if cur.get("text") or cur.get("title"):
            chapters.append(cur)

        for entry in first["toc"]:
            if len(chapters) >= cap:
                break
            ch_url = entry.get("url", "")
            if not ch_url or ch_url in seen_urls or entry.get("is_current"):
                continue
            seen_urls.add(ch_url)
            ch_resp = self._get(ch_url)
            parsed = parse_book_page(ch_resp.text, str(ch_resp.url), self.settings.base_url)
            chapters.append(parsed["current_chapter"])

        return {
            "title": first["title"],
            "final_url": first["final_url"],
            "toc": first["toc"],
            "chapters": chapters,
        }

    def list_forum_discussions(self, url: str = "", cmid: str = "") -> dict[str, Any]:
        """List discussion threads inside a Moodle forum."""
        target = self._resolve_module_url(url=url, cmid=cmid, module_type="forum")
        resp = self._get(target)
        return parse_forum_page(resp.text, self.settings.base_url)

    def get_forum_discussion(
        self, url: str = "", discussion_id: str = ""
    ) -> dict[str, Any]:
        """Read all posts inside a Moodle forum discussion thread."""
        if url.strip():
            target = self.validate_url(url.strip())
        else:
            did = _validate_numeric_id(discussion_id, "discussion_id")
            target = self.validate_url(f"{self.settings.base_url}/mod/forum/discuss.php?d={did}")
        resp = self._get(target)
        return parse_forum_discussion(resp.text, str(resp.url), self.settings.base_url)

    def get_grades_overview(self) -> list[dict[str, Any]]:
        """Get course-level grades summary across all courses."""
        resp = self._get(f"{self.settings.base_url}/grade/report/overview/index.php")
        return parse_grades_overview(resp.text, self.settings.base_url)

    def get_course_grades(self, course_id: str) -> dict[str, Any]:
        """Get detailed per-item grades, weights, percentages, and feedback for a course."""
        cid = _validate_numeric_id(course_id, "course_id")
        resp = self._get(f"{self.settings.base_url}/grade/report/user/index.php?id={cid}")
        data = parse_course_grades(resp.text, self.settings.base_url)
        data["course_id"] = cid
        return data

    def get_upcoming_deadlines(
        self,
        course_id: str = "",
        limit: int = 20,
        include_overdue: bool = True,
    ) -> dict[str, Any]:
        """Get timeline action events / upcoming deadlines."""
        lim = max(1, min(int(limit), 50))
        if course_id.strip():
            cid = _validate_numeric_id(course_id, "course_id")
            data = self.call_ajax(
                "core_calendar_get_action_events_by_course",
                {"courseid": int(cid), "limitnum": lim},
            )
        else:
            data = self.call_ajax(
                "core_calendar_get_action_events_by_timesort",
                {"limitnum": lim},
            )

        raw_events = (data or {}).get("events", []) if isinstance(data, dict) else []
        events: list[dict[str, Any]] = []
        for ev in raw_events:
            overdue = bool(ev.get("overdue", False))
            if overdue and not include_overdue:
                continue
            course = ev.get("course") or {}
            action = ev.get("action") or {}
            events.append(
                {
                    "id": str(ev.get("id", "")),
                    "name": _unescape_text(ev.get("name")),
                    "module": str(ev.get("modulename", "")),
                    "event_type": str(ev.get("eventtype", "")),
                    "course_id": str(course.get("id", "")),
                    "course_name": _unescape_text(course.get("fullname")),
                    "timestart": ev.get("timestart"),
                    "due_iso": _format_ts(ev.get("timestart")),
                    "formatted_time": clean_html_text(str(ev.get("formattedtime") or ""), max_chars=200),
                    "overdue": overdue,
                    "url": str(ev.get("url") or ev.get("viewurl") or ""),
                    "action_name": _unescape_text(action.get("name")) if isinstance(action, dict) else "",
                }
            )
        return {"count": len(events), "events": events}

    def get_calendar_events(
        self,
        view: str = "upcoming",
        year: int = 0,
        month: int = 0,
        course_id: str = "",
    ) -> dict[str, Any]:
        """Get Moodle calendar upcoming or monthly view events."""
        mode = (view or "upcoming").strip().lower()
        args: dict[str, Any] = {}
        if course_id.strip():
            args["courseid"] = int(_validate_numeric_id(course_id, "course_id"))

        if mode == "monthly":
            now = datetime.now()
            y = int(year) if year else now.year
            m = int(month) if month else now.month
            args.update({"year": y, "month": m})
            data = self.call_ajax("core_calendar_get_calendar_monthly_view", args)
            events: list[dict[str, Any]] = []
            for week in (data or {}).get("weeks", []) or []:
                for day in week.get("days", []) or []:
                    for ev in day.get("events", []) or []:
                        course = ev.get("course") or {}
                        events.append(
                            {
                                "id": str(ev.get("id", "")),
                                "name": _unescape_text(ev.get("name")),
                                "module": str(ev.get("modulename", "")),
                                "event_type": str(ev.get("eventtype", "")),
                                "course_id": str(course.get("id", "")),
                                "course_name": _unescape_text(course.get("fullname")),
                                "timestart": ev.get("timestart"),
                                "start_iso": _format_ts(ev.get("timestart")),
                                "url": str(ev.get("url") or ev.get("viewurl") or ""),
                            }
                        )
            return {
                "view": "monthly",
                "period": str((data or {}).get("periodname", "")),
                "year": y,
                "month": m,
                "count": len(events),
                "events": events,
            }

        if mode == "upcoming":
            data = self.call_ajax("core_calendar_get_calendar_upcoming_view", args)
            raw_events = (data or {}).get("events", []) if isinstance(data, dict) else []
            events = [
                {
                    "id": str(ev.get("id", "")),
                    "name": _unescape_text(ev.get("name")),
                    "module": str(ev.get("modulename", "")),
                    "event_type": str(ev.get("eventtype", "")),
                    "course_id": str((ev.get("course") or {}).get("id", "")),
                    "course_name": _unescape_text((ev.get("course") or {}).get("fullname")),
                    "timestart": ev.get("timestart"),
                    "start_iso": _format_ts(ev.get("timestart")),
                    "url": str(ev.get("url") or ev.get("viewurl") or ""),
                }
                for ev in raw_events
            ]
            return {"view": "upcoming", "count": len(events), "events": events}

        raise CloudcampusError(f"无效的 calendar view={view!r}，可选 'upcoming' 或 'monthly'。")

    def get_notifications(self, limit: int = 20, offset: int = 0) -> dict[str, Any]:
        """Get Moodle popup notifications and unread count."""
        _, uid = self._ensure_sesskey()
        data = self.call_ajax(
            "message_popup_get_popup_notifications",
            {
                "useridto": uid,
                "newestfirst": True,
                "limit": max(1, min(int(limit), 50)),
                "offset": max(0, int(offset)),
            },
        )
        raw = (data or {}).get("notifications", []) if isinstance(data, dict) else []
        items = [
            {
                "id": str(n.get("id", "")),
                "subject": _unescape_text(n.get("subject")),
                "message": clean_html_text(
                    str(n.get("fullmessage") or n.get("smallmessage") or ""),
                    max_chars=2000,
                ),
                "component": str(n.get("component", "")),
                "event_type": str(n.get("eventtype", "")),
                "read": str(n.get("read", "")).lower() == "true" or n.get("read") is True,
                "time_created": n.get("timecreated"),
                "time_pretty": str(n.get("timecreatedpretty", "")),
                "context_url": str(n.get("contexturl") or ""),
            }
            for n in raw
        ]
        return {
            "unread_count": int((data or {}).get("unreadcount", 0)),
            "count": len(items),
            "notifications": items,
        }

    def list_messages(self, limit: int = 20, offset: int = 0) -> dict[str, Any]:
        """List Moodle messaging conversations."""
        _, uid = self._ensure_sesskey()
        data = self.call_ajax(
            "core_message_get_conversations",
            {
                "userid": uid,
                "limitnum": max(1, min(int(limit), 50)),
                "limitfrom": max(0, int(offset)),
            },
        )
        raw = (data or {}).get("conversations", []) if isinstance(data, dict) else []
        convs = []
        for c in raw:
            members = [
                {
                    "user_id": str(m.get("id", "")),
                    "fullname": _unescape_text(m.get("fullname")),
                }
                for m in (c.get("members") or [])
                if isinstance(m, dict)
            ]
            last_msgs = [
                {
                    "id": str(msg.get("id", "")),
                    "text": clean_html_text(str(msg.get("text") or ""), max_chars=500),
                    "time_created": msg.get("timecreated"),
                    "iso_time": _format_ts(msg.get("timecreated")),
                }
                for msg in (c.get("messages") or [])
                if isinstance(msg, dict)
            ]
            convs.append(
                {
                    "conversation_id": str(c.get("id", "")),
                    "name": _unescape_text(c.get("name") or c.get("subname")),
                    "type": c.get("type"),
                    "is_read": bool(c.get("isread", True)),
                    "unread_count": int(c.get("unreadcount") or 0),
                    "members": members,
                    "recent_messages": last_msgs,
                }
            )
        return {"count": len(convs), "conversations": convs}

    def get_conversation_messages(
        self, conversation_id: str, limit: int = 20, offset: int = 0
    ) -> dict[str, Any]:
        """Read messages inside a specific Moodle conversation."""
        _, uid = self._ensure_sesskey()
        cid = _validate_numeric_id(conversation_id, "conversation_id")
        data = self.call_ajax(
            "core_message_get_conversation_messages",
            {
                "currentuserid": uid,
                "convid": int(cid),
                "limitnum": max(1, min(int(limit), 100)),
                "limitfrom": max(0, int(offset)),
                "newest": True,
            },
        )
        members_map = {
            str(m.get("id", "")): _unescape_text(m.get("fullname"))
            for m in ((data or {}).get("members") or [])
            if isinstance(m, dict)
        }
        msgs = [
            {
                "id": str(msg.get("id", "")),
                "sender_id": str(msg.get("useridfrom", "")),
                "sender_name": members_map.get(str(msg.get("useridfrom", "")), ""),
                "text": clean_html_text(str(msg.get("text") or ""), max_chars=4000),
                "time_created": msg.get("timecreated"),
                "iso_time": _format_ts(msg.get("timecreated")),
            }
            for msg in ((data or {}).get("messages") or [])
            if isinstance(msg, dict)
        ]
        return {
            "conversation_id": cid,
            "members": [{"user_id": k, "fullname": v} for k, v in members_map.items()],
            "count": len(msgs),
            "messages": msgs,
        }

    def list_course_participants(
        self, course_id: str, role_filter: str = ""
    ) -> dict[str, Any]:
        """List teachers, TAs, and students enrolled in a course."""
        cid = _validate_numeric_id(course_id, "course_id")
        resp = self._get(f"{self.settings.base_url}/user/index.php?id={cid}")
        participants = parse_participants(resp.text, self.settings.base_url)
        rf = role_filter.strip().lower()
        if rf:
            participants = [
                p for p in participants if rf in p.get("roles", "").lower()
            ]
        return {
            "course_id": cid,
            "count": len(participants),
            "participants": participants,
        }
