"""Pure HTML and JSON parsers for Cloudcampus (Moodle 4.x) pages."""

from __future__ import annotations

import html
import json
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def safe_filename(name: str, max_len: int = 180) -> str:
    """Convert a raw course, folder, or file name into a safe filesystem name."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if max_len > 0 and len(cleaned) > max_len:
        stem, dot, ext = cleaned.rpartition(".")
        if dot and len(ext) <= 12 and stem:
            keep = max(1, max_len - len(ext) - 1)
            cleaned = f"{stem[:keep].rstrip(' .')}.{ext}"
        else:
            cleaned = cleaned[:max_len].rstrip(" .")
    if not cleaned:
        return "untitled"
    if cleaned.split(".")[0].upper() in WINDOWS_RESERVED:
        return f"file_{cleaned}"
    return cleaned


def clean_html_text(raw_html: str, max_chars: int = 20000) -> str:
    """Convert HTML fragment to readable normalized plain text."""
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for block in soup.find_all(
        ["p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"]
    ):
        block.append("\n")
    text = html.unescape(soup.get_text(" "))
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    joined = "\n".join(line for line in lines if line)
    joined = re.sub(r"\n{3,}", "\n\n", joined).strip()
    if max_chars > 0 and len(joined) > max_chars:
        return joined[:max_chars].rstrip() + "\n...(truncated)"
    return joined


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _abs_url(base_url: str, href: str) -> str:
    # BeautifulSoup already unescapes attribute entities; calling html.unescape()
    # a second time would corrupt query params like &section= into §ion=.
    return urljoin(base_url, href.strip())


def _extract_main(soup: BeautifulSoup) -> Tag:
    return (
        soup.select_one('div[role="main"]')
        or soup.select_one("#region-main")
        or soup.body
        or soup
    )


def _extract_title(soup: BeautifulSoup, fallback: str = "") -> str:
    heading = soup.select_one('.page-header-headings h1, #region-main h2, div[role="main"] h2, h1')
    if heading:
        txt = _norm_ws(heading.get_text(" ", strip=True))
        if txt:
            return txt
    if soup.title:
        txt = _norm_ws(soup.title.get_text(" ", strip=True))
        return re.sub(r"\s*\|\s*Cloudcampus$", "", txt).strip() or fallback
    return fallback


def _extract_pluginfile_links(root: Tag, base_url: str) -> list[str]:
    links: list[str] = []
    selectors = (
        ("a[href*='pluginfile.php']", "href"),
        ("img[src*='pluginfile.php']", "src"),
        ("source[src*='pluginfile.php']", "src"),
        ("audio[src*='pluginfile.php']", "src"),
        ("video[src*='pluginfile.php']", "src"),
        ("object[data*='pluginfile.php']", "data"),
    )
    for selector, attr in selectors:
        for el in root.select(selector):
            raw = el.get(attr) or ""
            if raw:
                links.append(_abs_url(base_url, str(raw)))
    return list(dict.fromkeys(links))


def parse_login_token(html_str: str) -> str | None:
    """Extract Moodle logintoken hidden input value from login page HTML."""
    soup = BeautifulSoup(html_str, "html.parser")
    inp = soup.select_one('input[name="logintoken"]')
    if inp and inp.get("value"):
        return str(inp["value"])
    m = re.search(r'name="logintoken"\s+value="([^"]+)"', html_str)
    return m.group(1) if m else None


def parse_login_error(html_str: str) -> str | None:
    """Extract login error message from Moodle login page HTML."""
    soup = BeautifulSoup(html_str, "html.parser")
    alert = soup.select_one(".alert-danger, #loginerrormessage")
    if alert:
        msg = _norm_ws(alert.get_text(" ", strip=True))
        if msg:
            return msg
    return None


def parse_moodle_cfg(html_str: str) -> dict[str, Any]:
    """Extract M.cfg JSON object embedded in Moodle page HTML."""
    marker = "M.cfg"
    idx = html_str.find(marker)
    if idx == -1:
        return {}
    eq_idx = html_str.find("=", idx)
    brace_start = html_str.find("{", eq_idx) if eq_idx != -1 else -1
    if brace_start == -1:
        return {}
    decoder = json.JSONDecoder()
    try:
        obj, _ = decoder.raw_decode(html_str[brace_start:])
        return obj if isinstance(obj, dict) else {}
    except json.JSONDecodeError:
        return {}


def parse_home_courses(html_str: str, base_url: str) -> list[dict[str, Any]]:
    """Fallback HTML parser for enrolled courses listed on Moodle home or /my/courses.php."""
    soup = BeautifulSoup(html_str, "html.parser")
    seen: set[str] = set()
    courses: list[dict[str, Any]] = []
    for a in soup.select('a[href*="/course/view.php?id="]'):
        href = _abs_url(base_url, str(a.get("href", "")))
        qs = parse_qs(urlsplit(href).query)
        cid = (qs.get("id") or [""])[0]
        if not cid or not cid.isdigit() or cid in seen:
            continue
        title = _norm_ws(a.get_text(" ", strip=True))
        if not title:
            continue
        seen.add(cid)
        courses.append({"course_id": cid, "title": title, "url": href})
    return courses


def _extract_activity_completion_and_avail(act: Tag) -> dict[str, Any]:
    info: dict[str, Any] = {}
    comp_btn = act.select_one(
        '[data-action="toggle-manual-completion"], .completion-info button, .automatic-completion-conditions'
    )
    if comp_btn:
        comp_txt = _norm_ws(comp_btn.get_text(" ", strip=True))
        classes = " ".join(comp_btn.get("class") or [])
        if "btn-success" in classes or "Done" in comp_txt or "已完成" in comp_txt:
            info["completion"] = "done"
        elif "To do" in comp_txt or "待办" in comp_txt or "Mark as done" in comp_txt:
            info["completion"] = "todo"
        if comp_txt:
            info["completion_detail"] = comp_txt

    avail_el = act.select_one(".availabilityinfo")
    if avail_el:
        avail_txt = _norm_ws(avail_el.get_text(" ", strip=True))
        if avail_txt:
            info["availability"] = avail_txt
    return info


def parse_course_page_enrichment(html_str: str, base_url: str) -> dict[str, Any]:
    """Extract section summaries, label text, completion status, and restrictions from /course/view.php."""
    soup = BeautifulSoup(html_str, "html.parser")
    course_title = _extract_title(soup)
    sections: dict[str, dict[str, Any]] = {}
    cms: dict[str, dict[str, Any]] = {}

    for sec in soup.select("li.section[data-id], li[id^='section-']"):
        sec_id = str(sec.get("data-id") or "").strip()
        summary_el = sec.select_one(".summary, .summarytext")
        summary = clean_html_text(str(summary_el), max_chars=4000) if summary_el else ""
        if sec_id:
            sections[sec_id] = {"summary": summary}

    for act in soup.select("li.activity[data-id], li[id^='module-']"):
        cmid = str(act.get("data-id") or "").strip()
        if not cmid:
            m = re.match(r"module-(\d+)", str(act.get("id") or ""))
            cmid = m.group(1) if m else ""
        if not cmid:
            continue

        info = _extract_activity_completion_and_avail(act)
        if "modtype_label" in (act.get("class") or []):
            content_el = act.select_one(".contentwithoutlink, .activity-altcontent, .no-overflow")
            if content_el:
                info["label_text"] = clean_html_text(str(content_el), max_chars=4000)
                info["file_links"] = _extract_pluginfile_links(content_el, base_url)

        if info:
            cms[cmid] = info

    return {
        "course_title": course_title,
        "sections": sections,
        "cms": cms,
    }


def _parse_nav_tab_list(nav: Tag, base_url: str) -> list[dict[str, Any]]:
    tabs: list[dict[str, Any]] = []
    seen_nums: set[int] = set()
    for a in nav.select('a[href*="section="]'):
        href = _abs_url(base_url, str(a.get("href", "")))
        sec_str = (parse_qs(urlsplit(href).query).get("section") or [""])[0]
        if not sec_str.isdigit():
            continue
        sec_num = int(sec_str)
        if sec_num in seen_nums:
            continue
        seen_nums.add(sec_num)
        title = _norm_ws(a.get_text(" ", strip=True))
        classes = " ".join(a.get("class") or [])
        parent_classes = " ".join(a.parent.get("class") or []) if a.parent else ""
        is_active = "active" in classes or "active" in parent_classes
        tabs.append(
            {
                "section_number": sec_num,
                "title": title,
                "url": href.split("#", 1)[0],
                "is_active": is_active,
            }
        )
    return tabs


def _extract_tab_rows(soup: BeautifulSoup, base_url: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    nav_rows: list[list[dict[str, Any]]] = []
    for nav in soup.select("ul.nav-tabs, .tabs-wrapper ul"):
        parsed = _parse_nav_tab_list(nav, base_url)
        if parsed:
            nav_rows.append(parsed)
    if nav_rows:
        top_tabs = nav_rows[0]
        sub_tabs = nav_rows[1] if len(nav_rows) > 1 else []
        return top_tabs, sub_tabs

    # Fallback for themes without ul.nav-tabs wrapper
    fallback: list[dict[str, Any]] = []
    seen: set[int] = set()
    for a in soup.select('a[href*="#tabs-tree-start"]'):
        href = _abs_url(base_url, str(a.get("href", "")))
        sec_str = (parse_qs(urlsplit(href).query).get("section") or [""])[0]
        if not sec_str.isdigit():
            continue
        sec_num = int(sec_str)
        if sec_num in seen:
            continue
        seen.add(sec_num)
        fallback.append(
            {
                "section_number": sec_num,
                "title": _norm_ws(a.get_text(" ", strip=True)),
                "url": href.split("#", 1)[0],
                "is_active": "active" in " ".join(a.get("class") or []),
            }
        )
    return fallback, []


def parse_course_tabs(html_str: str, base_url: str) -> list[dict[str, Any]]:
    """Extract top-level OneTopic tabs from /course/view.php."""
    soup = BeautifulSoup(html_str, "html.parser")
    top_tabs, _ = _extract_tab_rows(soup, base_url)
    return top_tabs


def parse_course_section_page(
    html_str: str,
    final_url: str,
    base_url: str,
    section_number: int,
) -> dict[str, Any]:
    """Parse rendered content, labels, modules, subtabs, and embedded files for a course section page."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    top_tabs, subtabs = _extract_tab_rows(soup, base_url)

    sec_el = main.select_one(f"li#section-{section_number}, li.section[data-sectionid]") or main.select_one(
        "li.section"
    )
    scope = sec_el or main

    sec_heading = scope.select_one(".sectionname, h3.sectionname, h2, h3")
    title = _norm_ws(sec_heading.get_text(" ", strip=True)) if sec_heading else ""
    if not title:
        for tab in [*subtabs, *top_tabs]:
            if tab["section_number"] == section_number and tab["title"]:
                title = tab["title"]
                break
    if not title:
        title = _extract_title(soup, f"Section {section_number}")

    summary_el = scope.select_one(".summary, .summarytext")
    summary = clean_html_text(str(summary_el), max_chars=8000) if summary_el else ""
    summary_file_links = _extract_pluginfile_links(summary_el, base_url) if summary_el else []

    labels: list[dict[str, Any]] = []
    modules: list[dict[str, Any]] = []
    all_file_links: list[str] = list(summary_file_links)

    for act in scope.select("li.activity[data-id], li[id^='module-']"):
        cmid = str(act.get("data-id") or "").strip()
        if not cmid:
            m = re.match(r"module-(\d+)", str(act.get("id") or ""))
            cmid = m.group(1) if m else ""
        classes = act.get("class") or []
        mtype = ""
        for cls in classes:
            if cls.startswith("modtype_"):
                mtype = cls[len("modtype_") :]
                break

        if mtype == "label":
            content_el = act.select_one(".contentwithoutlink, .activity-altcontent, .no-overflow") or act
            lbl_text = clean_html_text(str(content_el), max_chars=8000)
            lbl_links = _extract_pluginfile_links(content_el, base_url)
            all_file_links.extend(lbl_links)
            labels.append({"cmid": cmid, "text": lbl_text, "file_links": lbl_links})
            continue

        link = act.select_one('a.aalink[href*="/mod/"], a[href*="/mod/"]')
        mod_url = _abs_url(base_url, str(link["href"])) if link and link.get("href") else ""
        mod_name = ""
        if link:
            # Clone/strip accesshide labels without mutating the tree permanently
            inst = link.select_one(".instancename")
            if inst:
                clone = BeautifulSoup(str(inst), "html.parser")
                for hidden in clone.select(".accesshide"):
                    hidden.decompose()
                mod_name = _norm_ws(clone.get_text(" ", strip=True))
            if not mod_name:
                mod_name = _norm_ws(link.get_text(" ", strip=True))
        if not mod_name:
            mod_name = _norm_ws(act.get_text(" ", strip=True))[:120]

        extra = _extract_activity_completion_and_avail(act)
        act_links = _extract_pluginfile_links(act, base_url)
        all_file_links.extend(act_links)

        mod_entry: dict[str, Any] = {
            "cmid": cmid,
            "module_type": mtype,
            "name": mod_name,
            "url": mod_url,
        }
        mod_entry.update(extra)
        if act_links:
            mod_entry["file_links"] = act_links
        modules.append(mod_entry)

    # Also capture any pluginfile.php references in scope outside standard activities
    all_file_links.extend(_extract_pluginfile_links(scope, base_url))

    return {
        "section_number": section_number,
        "title": title,
        "final_url": final_url,
        "summary": summary,
        "summary_file_links": summary_file_links,
        "subtabs": subtabs,
        "labels": labels,
        "modules": modules,
        "file_links": list(dict.fromkeys(all_file_links)),
    }


def _walk_folder_ul(ul: Tag, prefix: str, base_url: str, out: list[dict[str, Any]]) -> None:
    for li in ul.find_all("li", recursive=False):
        child_ul = li.find("ul", recursive=False)
        if child_ul is not None:
            # Subfolder node: folder name is in direct span/div before child_ul
            folder_label = ""
            for child in li.children:
                if isinstance(child, Tag) and child.name == "ul":
                    break
                if isinstance(child, Tag):
                    txt = _norm_ws(child.get_text(" ", strip=True))
                    if txt:
                        folder_label = txt
                        break
            sub_prefix = f"{prefix}/{folder_label}" if prefix and folder_label else (folder_label or prefix)
            _walk_folder_ul(child_ul, sub_prefix, base_url, out)
        else:
            for a in li.select("a[href*='pluginfile.php']"):
                url = _abs_url(base_url, str(a["href"]))
                name = _norm_ws(a.get_text(" ", strip=True)) or PathNameFallback(url)
                out.append({"name": name, "folder_path": prefix, "url": url})


def PathNameFallback(url: str) -> str:
    path = unquote(urlsplit(url).path)
    return path.rstrip("/").rsplit("/", 1)[-1] or "file"


def parse_folder_page(html_str: str, base_url: str) -> dict[str, Any]:
    """Parse /mod/folder/view.php into title, intro, and file entries with folder_path."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    title = _extract_title(soup, "Folder")
    intro_el = main.select_one("#intro, .activity-description")
    intro = clean_html_text(str(intro_el), max_chars=4000) if intro_el else ""

    files: list[dict[str, Any]] = []
    tree = main.select_one(".foldertree")
    if tree:
        top_ul = tree.find("ul")
        if top_ul:
            _walk_folder_ul(top_ul, "", base_url, files)

    if not files:
        for a in main.select("a[href*='pluginfile.php']"):
            url = _abs_url(base_url, str(a["href"]))
            name = _norm_ws(a.get_text(" ", strip=True)) or PathNameFallback(url)
            files.append({"name": name, "folder_path": "", "url": url})

    # Deduplicate by URL preserving order
    dedup: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for item in files:
        if item["url"] in seen_urls:
            continue
        seen_urls.add(item["url"])
        dedup.append(item)

    return {"title": title, "intro": intro, "files": dedup}


def parse_module_content(
    html_str: str,
    final_url: str,
    base_url: str,
    max_chars: int = 20000,
) -> dict[str, Any]:
    """Extract readable content, file links, external links, and iframes from a Moodle module page."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    title = _extract_title(soup, final_url)
    text = clean_html_text(str(main), max_chars=max_chars)
    file_links = _extract_pluginfile_links(main, base_url) or _extract_pluginfile_links(
        soup, base_url
    )

    external_links: list[dict[str, str]] = []
    seen_ext: set[str] = set()
    base_host = (urlsplit(base_url).hostname or "").lower()
    for a in main.select("a[href]"):
        href = _abs_url(final_url, str(a["href"]))
        parsed = urlsplit(href)
        if parsed.scheme not in ("http", "https"):
            continue
        host = (parsed.hostname or "").lower()
        is_internal = host == base_host or host.endswith("." + base_host)
        if not is_internal or "/mod/url/" in parsed.path or "/urlworkaround" in str(a.get("class") or ""):
            if href not in seen_ext:
                seen_ext.add(href)
                external_links.append(
                    {"text": _norm_ws(a.get_text(" ", strip=True)), "url": href}
                )
        # Moodle URL modules often wrap external link inside div.urlworkaround
    workaround = main.select_one(".urlworkaround a[href]")
    if workaround:
        href = _abs_url(final_url, str(workaround["href"]))
        if href not in seen_ext:
            external_links.insert(
                0,
                {"text": _norm_ws(workaround.get_text(" ", strip=True)), "url": href},
            )

    iframes = [
        _abs_url(final_url, str(fr["src"]))
        for fr in main.select("iframe[src]")
        if fr.get("src")
    ]
    return {
        "title": title,
        "final_url": final_url,
        "text": text,
        "file_links": file_links,
        "external_links": external_links,
        "iframes": list(dict.fromkeys(iframes)),
    }


def parse_assign_page(html_str: str, final_url: str, base_url: str) -> dict[str, Any]:
    """Parse /mod/assign/view.php into dates, description, submission status, files, and feedback."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    title = _extract_title(soup, "Assignment")

    intro_el = main.select_one("#intro, .activity-description")
    description = clean_html_text(str(intro_el), max_chars=10000) if intro_el else ""
    intro_attachments: list[dict[str, str]] = []
    if intro_el:
        for a in intro_el.select("a[href*='pluginfile.php']"):
            intro_attachments.append(
                {
                    "name": _norm_ws(a.get_text(" ", strip=True)),
                    "url": _abs_url(base_url, str(a["href"])),
                }
            )

    activity_dates: list[str] = []
    for d in main.select(".activity-dates div, [data-region='activity-dates'] div"):
        txt = _norm_ws(d.get_text(" ", strip=True))
        if txt and txt not in activity_dates:
            activity_dates.append(txt)

    submission_status: dict[str, str] = {}
    submitted_files: list[dict[str, str]] = []
    sub_section = main.select_one(".submissionstatustable") or main

    for row in sub_section.select("table tr"):
        th = row.find("th")
        td = row.find("td")
        if not th or not td:
            continue
        key = _norm_ws(th.get_text(" ", strip=True))
        val = _norm_ws(td.get_text(" ", strip=True))
        if key and "___" not in val:
            submission_status[key] = val
        elif key and key not in submission_status:
            # Clean Moodle comment template placeholders if present
            submission_status[key] = re.sub(r"___\w+___", "", val).strip()
        for a in td.select("a[href*='pluginfile.php']"):
            submitted_files.append(
                {
                    "name": _norm_ws(a.get_text(" ", strip=True)),
                    "url": _abs_url(base_url, str(a["href"])),
                }
            )

    feedback: dict[str, Any] = {}
    fb_section = main.select_one(".feedback")
    if fb_section:
        fb_table: dict[str, str] = {}
        fb_files: list[dict[str, str]] = []
        for row in fb_section.select("table tr"):
            th = row.find("th")
            td = row.find("td")
            if th and td:
                key = _norm_ws(th.get_text(" ", strip=True))
                val = _norm_ws(td.get_text(" ", strip=True))
                if key:
                    fb_table[key] = val
                for a in td.select("a[href*='pluginfile.php']"):
                    fb_files.append(
                        {
                            "name": _norm_ws(a.get_text(" ", strip=True)),
                            "url": _abs_url(base_url, str(a["href"])),
                        }
                    )
        feedback = {"details": fb_table, "files": fb_files}

    return {
        "title": title,
        "final_url": final_url,
        "activity_dates": activity_dates,
        "description": description,
        "intro_attachments": intro_attachments,
        "submission_status": submission_status,
        "submitted_files": submitted_files,
        "feedback": feedback,
    }


def parse_book_page(html_str: str, final_url: str, base_url: str) -> dict[str, Any]:
    """Parse /mod/book/view.php into TOC chapters and the active chapter's content."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    title = _extract_title(soup, "Book")

    toc: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    toc_root = soup.select_one(".book_toc") or soup

    current_qs = parse_qs(urlsplit(final_url).query)
    active_cid = (current_qs.get("chapterid") or [""])[0]

    for li in toc_root.select("li"):
        a = li.find("a", href=re.compile(r"chapterid=\d+"))
        if a:
            href = _abs_url(final_url, str(a["href"]))
            cid = (parse_qs(urlsplit(href).query).get("chapterid") or [""])[0]
            if cid and cid not in seen_ids:
                seen_ids.add(cid)
                toc.append(
                    {
                        "chapter_id": cid,
                        "title": _norm_ws(a.get_text(" ", strip=True)),
                        "url": href,
                        "is_current": cid == active_cid,
                    }
                )
        else:
            # Moodle renders the currently viewed chapter in TOC as <strong> without <a>
            strong = li.find("strong")
            if strong:
                ch_title = _norm_ws(strong.get_text(" ", strip=True))
                if ch_title:
                    cid = active_cid or f"current_{len(toc)}"
                    if cid not in seen_ids:
                        seen_ids.add(cid)
                        toc.append(
                            {
                                "chapter_id": cid,
                                "title": ch_title,
                                "url": final_url,
                                "is_current": True,
                            }
                        )

    chapter_box = main.select_one(".book_content, #mod_book-chapter") or main
    ch_heading = chapter_box.select_one("h3, h2")
    ch_title = _norm_ws(ch_heading.get_text(" ", strip=True)) if ch_heading else ""
    ch_text = clean_html_text(str(chapter_box), max_chars=25000)
    ch_files = _extract_pluginfile_links(chapter_box, base_url)

    return {
        "title": title,
        "final_url": final_url,
        "toc": toc,
        "current_chapter": {
            "chapter_id": active_cid,
            "title": ch_title,
            "text": ch_text,
            "file_links": ch_files,
        },
    }


def parse_forum_page(html_str: str, base_url: str) -> dict[str, Any]:
    """Parse /mod/forum/view.php into title, intro, and discussion topics."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    title = _extract_title(soup, "Forum")
    intro_el = main.select_one("#intro, .activity-description")
    intro = clean_html_text(str(intro_el), max_chars=4000) if intro_el else ""

    discussions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in main.select("table.discussion-list tbody tr, tr.discussion"):
        link = row.select_one('a[href*="/mod/forum/discuss.php?d="]')
        if not link:
            continue
        url = _abs_url(base_url, str(link["href"]))
        did = (parse_qs(urlsplit(url).query).get("d") or [""])[0]
        if not did or did in seen:
            continue
        seen.add(did)
        topic = _norm_ws(link.get("title") or link.get_text(" ", strip=True))
        author_el = row.select_one(".author-info, [data-region='author-name']")
        replies_el = row.select_one("td.replies, [data-region='replies-count']")
        last_el = row.select_one("td.lastpost")
        discussions.append(
            {
                "discussion_id": did,
                "title": topic,
                "url": url,
                "author": _norm_ws(author_el.get_text(" ", strip=True)) if author_el else "",
                "replies": _norm_ws(replies_el.get_text(" ", strip=True)) if replies_el else "",
                "last_post": _norm_ws(last_el.get_text(" ", strip=True)) if last_el else "",
                "pinned": bool(row.select_one(".pinned, [data-region='pinned-icon']")),
                "locked": bool(row.select_one(".locked, [title*='Locked']")),
            }
        )

    # Fallback if discussion links appear outside table.discussion-list
    if not discussions:
        for link in main.select('a[href*="/mod/forum/discuss.php?d="]'):
            url = _abs_url(base_url, str(link["href"]))
            did = (parse_qs(urlsplit(url).query).get("d") or [""])[0]
            if did and did not in seen:
                seen.add(did)
                discussions.append(
                    {
                        "discussion_id": did,
                        "title": _norm_ws(link.get_text(" ", strip=True)),
                        "url": url,
                    }
                )

    return {"title": title, "intro": intro, "discussions": discussions}


def parse_forum_discussion(html_str: str, final_url: str, base_url: str) -> dict[str, Any]:
    """Parse /mod/forum/discuss.php into discussion title and posts."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    title = _extract_title(soup, "Discussion")

    posts: list[dict[str, Any]] = []
    for post in main.select("article.forum-post-container, div.forumpost"):
        pid = str(post.get("data-post-id") or post.get("id") or "").strip()
        subj_el = post.select_one("h3, .subject, [data-region-content='forum-post-core-subject']")
        author_el = post.select_one(".author a, header .mb-3 a, .author")
        time_el = post.select_one("time")
        body_el = post.select_one(".post-content-container, .posting, [id^='post-content-']")
        attachments = _extract_pluginfile_links(post, base_url)
        posts.append(
            {
                "post_id": pid,
                "subject": _norm_ws(subj_el.get_text(" ", strip=True)) if subj_el else "",
                "author": _norm_ws(author_el.get_text(" ", strip=True)) if author_el else "",
                "timestamp": _norm_ws(time_el.get_text(" ", strip=True)) if time_el else "",
                "text": clean_html_text(str(body_el), max_chars=10000) if body_el else "",
                "attachments": attachments,
            }
        )

    return {"title": title, "final_url": final_url, "posts": posts}


def parse_grades_overview(html_str: str, base_url: str) -> list[dict[str, Any]]:
    """Parse /grade/report/overview/index.php table into per-course grades."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    results: list[dict[str, Any]] = []
    for row in main.select("table tbody tr"):
        cells = row.find_all(["th", "td"])
        if len(cells) < 2:
            continue
        link = cells[0].find("a")
        course_url = _abs_url(base_url, str(link["href"])) if link and link.get("href") else ""
        course_id = ""
        if course_url:
            qs = parse_qs(urlsplit(course_url).query)
            course_id = (qs.get("id") or [""])[0]
        course_name = _norm_ws(cells[0].get_text(" ", strip=True))
        grade = _norm_ws(cells[1].get_text(" ", strip=True))
        if course_name:
            results.append(
                {
                    "course_id": course_id,
                    "course_name": course_name,
                    "course_url": course_url,
                    "grade": grade,
                }
            )
    return results


def parse_course_grades(html_str: str, base_url: str) -> dict[str, Any]:
    """Parse /grade/report/user/index.php?id=<course_id> grade items table."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    title = _extract_title(soup, "Course Grades")

    table = main.select_one("table.user-grade, table")
    headers: list[str] = []
    items: list[dict[str, Any]] = []
    if table:
        thead = table.find("thead")
        if thead:
            headers = [_norm_ws(th.get_text(" ", strip=True)).lower() for th in thead.find_all("th")]
        tbody = table.find("tbody") or table
        for row in tbody.find_all("tr"):
            if row.find_parent("thead"):
                continue
            cells = row.find_all(["th", "td"], recursive=False)
            if not cells:
                continue
            first = cells[0]
            name = _norm_ws(first.get_text(" ", strip=True))
            if not name:
                continue
            link = first.find("a", href=True)
            item_url = _abs_url(base_url, str(link["href"])) if link else ""
            row_cls = " ".join(row.get("class") or [])
            item_type = (
                "total"
                if "baggt" in row_cls or "coursetotal" in name.lower()
                else "category"
                if len(cells) == 1 or "category" in row_cls
                else "item"
            )
            entry: dict[str, Any] = {
                "name": name,
                "url": item_url,
                "item_type": item_type,
            }
            for idx, cell in enumerate(cells[1:], start=1):
                col_key = headers[idx] if idx < len(headers) else f"col_{idx}"
                val = _norm_ws(cell.get_text(" ", strip=True))
                # Normalize common column headers cleanly
                if "weight" in col_key:
                    entry["weight"] = val
                elif col_key == "grade" or col_key.startswith("grade"):
                    entry["grade"] = re.sub(r"\s*Grade analysis$", "", val).strip()
                elif "range" in col_key:
                    entry["range"] = val
                elif "percentage" in col_key:
                    entry["percentage"] = val
                elif "feedback" in col_key:
                    entry["feedback"] = val
                elif "contribution" in col_key:
                    entry["contribution"] = val
                else:
                    entry[col_key] = val
            items.append(entry)

    return {"course_title": title, "items": items}


def parse_participants(html_str: str, base_url: str) -> list[dict[str, Any]]:
    """Parse /user/index.php?id=<course_id> participants table."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    participants: list[dict[str, Any]] = []
    for row in main.select("table#participants tbody tr, table tbody tr"):
        profile_link = row.select_one('a[href*="/user/view.php"]')
        if not profile_link:
            continue
        profile_url = _abs_url(base_url, str(profile_link["href"]))
        uid = (parse_qs(urlsplit(profile_url).query).get("id") or [""])[0]
        # Strip avatar initials span like "TC " if present inside link
        initials = profile_link.select_one(".userinitials")
        if initials:
            initials.decompose()
        name = _norm_ws(profile_link.get_text(" ", strip=True))
        tds = row.find_all("td")
        roles = _norm_ws(tds[1].get_text(" ", strip=True)) if len(tds) > 1 else ""
        groups = _norm_ws(tds[2].get_text(" ", strip=True)) if len(tds) > 2 else ""
        last_access = _norm_ws(tds[3].get_text(" ", strip=True)) if len(tds) > 3 else ""
        participants.append(
            {
                "user_id": uid,
                "name": name,
                "profile_url": profile_url,
                "roles": roles,
                "groups": groups,
                "last_access": last_access,
            }
        )
    return participants


def parse_profile(html_str: str, base_url: str) -> dict[str, Any]:
    """Parse /user/profile.php into user name, profile details, and course links."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    name = _extract_title(soup, "User")
    name = re.sub(r":\s*Public profile$", "", name).strip()

    details: dict[str, str] = {}
    courses: list[dict[str, str]] = []
    for dl in main.select("dl"):
        for dt, dd in zip(dl.find_all("dt"), dl.find_all("dd")):
            k = _norm_ws(dt.get_text(" ", strip=True))
            if k.lower() == "course profiles":
                for a in dd.select('a[href*="course="]'):
                    href = _abs_url(base_url, str(a["href"]))
                    cid = (parse_qs(urlsplit(href).query).get("course") or [""])[0]
                    if cid:
                        courses.append(
                            {
                                "course_id": cid,
                                "title": _norm_ws(a.get_text(" ", strip=True)),
                                "url": href,
                            }
                        )
            else:
                v = _norm_ws(dd.get_text(" ", strip=True))
                if k:
                    details[k] = v

    return {"name": name, "details": details, "courses": courses}


def parse_h5p_page(html_str: str, final_url: str, base_url: str) -> dict[str, Any]:
    """Parse /mod/h5pactivity/view.php into title, intro, package_url, and report_url."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    title = _extract_title(soup, "H5P Activity")
    intro_el = main.select_one("#intro, .activity-description")
    intro = clean_html_text(str(intro_el), max_chars=4000) if intro_el else ""

    embed_url = ""
    package_url = ""
    iframe = main.select_one('iframe[src*="h5p/embed.php"]') or soup.select_one(
        'iframe[src*="h5p/embed.php"]'
    )
    if iframe and iframe.get("src"):
        embed_url = _abs_url(final_url, str(iframe["src"]))
        qs = parse_qs(urlsplit(embed_url).query)
        raw_pkg = (qs.get("url") or [""])[0]
        if raw_pkg:
            package_url = _abs_url(base_url, unquote(raw_pkg))

    if not package_url:
        for link in _extract_pluginfile_links(soup, base_url):
            if ".h5p" in link.lower():
                package_url = link
                break

    report_link = main.select_one('a[href*="mod/h5pactivity/report.php"]') or soup.select_one(
        'a[href*="mod/h5pactivity/report.php"]'
    )
    report_url = (
        _abs_url(final_url, str(report_link["href"]))
        if report_link and report_link.get("href")
        else ""
    )

    return {
        "title": title,
        "final_url": final_url,
        "intro": intro,
        "embed_url": embed_url,
        "package_url": package_url,
        "report_url": report_url,
    }


def parse_h5p_report(html_str: str) -> list[dict[str, Any]]:
    """Parse /mod/h5pactivity/report.php into deduplicated attempt records."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    attempts: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str]] = set()

    for table in main.select("table"):
        headers = [_norm_ws(th.get_text(" ", strip=True)).lower() for th in table.select("thead th")]
        if not headers or "score" not in " ".join(headers):
            continue
        for row in table.select("tbody tr"):
            cells = row.find_all(["th", "td"])
            if len(cells) < 3:
                continue
            vals = [_norm_ws(c.get_text(" ", strip=True)) for c in cells]
            attempt_no = vals[0] if len(vals) > 0 else ""
            date = vals[1] if len(vals) > 1 else ""
            score = vals[2] if len(vals) > 2 else ""
            max_score = vals[3] if len(vals) > 3 else ""
            duration = vals[4] if len(vals) > 4 else ""
            completion = vals[5] if len(vals) > 5 else ""
            success = vals[6] if len(vals) > 6 else ""
            dedup_key = (attempt_no, date, score)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            attempts.append(
                {
                    "attempt": attempt_no,
                    "date": date,
                    "score": score,
                    "max_score": max_score,
                    "duration": duration,
                    "completion": completion,
                    "success": success,
                }
            )
    return attempts


def parse_quiz_view_page(html_str: str, final_url: str, base_url: str) -> dict[str, Any]:
    """Parse /mod/quiz/view.php into rules, dates, attempt history, and review URLs."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    title = _extract_title(soup, "Quiz")

    intro_el = main.select_one("#intro, .activity-description")
    intro = clean_html_text(str(intro_el), max_chars=8000) if intro_el else ""

    activity_dates: list[str] = []
    for d in main.select(".activity-dates div, [data-region='activity-dates'] div"):
        txt = _norm_ws(d.get_text(" ", strip=True))
        if txt and txt not in activity_dates:
            activity_dates.append(txt)

    quiz_info = [
        _norm_ws(p.get_text(" ", strip=True))
        for p in main.select(".quizinfo p, .quizinfo li")
        if _norm_ws(p.get_text(" ", strip=True))
    ]

    attempts: list[dict[str, Any]] = []
    table = main.select_one("table.quizattemptsummary")
    if table:
        headers = [_norm_ws(th.get_text(" ", strip=True)).lower() for th in table.select("thead th")]
        for row in table.select("tbody tr"):
            cells = row.find_all(["th", "td"])
            if not cells:
                continue
            entry: dict[str, Any] = {}
            review_url = ""
            attempt_id = ""
            for idx, cell in enumerate(cells):
                col = headers[idx] if idx < len(headers) else f"col_{idx}"
                val = _norm_ws(cell.get_text(" ", strip=True))
                rev_link = cell.select_one('a[href*="mod/quiz/review.php"]')
                if rev_link and rev_link.get("href"):
                    review_url = _abs_url(final_url, str(rev_link["href"]))
                    attempt_id = (parse_qs(urlsplit(review_url).query).get("attempt") or [""])[0]
                if "attempt" in col:
                    entry["attempt"] = val
                elif "state" in col:
                    entry["state"] = val
                elif "marks" in col:
                    entry["marks"] = val
                elif "grade" in col:
                    entry["grade"] = val
                elif "review" in col:
                    entry["review_label"] = val
                else:
                    entry[col or f"col_{idx}"] = val
            if review_url:
                entry["review_url"] = review_url
            if attempt_id:
                entry["attempt_id"] = attempt_id
            attempts.append(entry)

    fb_el = main.select_one(".quizfeedback, #feedback")
    overall_feedback = clean_html_text(str(fb_el), max_chars=4000) if fb_el else ""

    return {
        "title": title,
        "final_url": final_url,
        "intro": intro,
        "activity_dates": activity_dates,
        "quiz_info": quiz_info,
        "attempts": attempts,
        "overall_feedback": overall_feedback,
    }


_QUIZ_NON_TYPE_CLASSES = frozenset(
    {
        "que",
        "deferredfeedback",
        "immediatefeedback",
        "interactive",
        "adaptivenopenalty",
        "adaptive",
        "manualgraded",
        "notyetanswered",
        "answersaved",
        "complete",
        "correct",
        "incorrect",
        "partiallycorrect",
        "requiresgrading",
        "graded",
        "invalidanswer",
        "blocked",
    }
)


def parse_quiz_review_page(html_str: str, final_url: str, base_url: str) -> dict[str, Any]:
    """Parse /mod/quiz/review.php into attempt summary and per-question review items."""
    soup = BeautifulSoup(html_str, "html.parser")
    main = _extract_main(soup)
    title = _extract_title(soup, "Quiz Review")

    summary: dict[str, str] = {}
    for row in main.select("table.quizreviewsummary tr"):
        th = row.find("th")
        td = row.find("td")
        if th and td:
            k = _norm_ws(th.get_text(" ", strip=True))
            v = _norm_ws(td.get_text(" ", strip=True))
            if k:
                summary[k] = v

    questions: list[dict[str, Any]] = []
    for q in main.select("div.que"):
        classes = [str(c) for c in (q.get("class") or [])]
        qtype = ""
        for cls in classes:
            if cls not in _QUIZ_NON_TYPE_CLASSES:
                qtype = cls
                break

        no_el = q.select_one(".info .no, .info .qno")
        state_el = q.select_one(".info .state")
        grade_el = q.select_one(".info .grade")
        qtext_el = q.select_one(".qtext")

        options: list[dict[str, Any]] = []
        user_answers: list[str] = []

        ans_block = q.select_one(".answer")
        if ans_block:
            # Radio / checkbox choices
            choice_rows = ans_block.select(".r0, .r1")
            if choice_rows:
                for row in choice_rows:
                    inp = row.select_one('input[type="radio"], input[type="checkbox"]')
                    selected = bool(inp and inp.has_attr("checked"))
                    label_el = row.select_one("label, .flex-fill, .ml-1") or row
                    opt_text = _norm_ws(label_el.get_text(" ", strip=True))
                    if opt_text:
                        options.append({"text": opt_text, "selected": selected})
                        if selected:
                            user_answers.append(opt_text)

            # Text / numerical input
            for inp in ans_block.select('input[type="text"], input:not([type])'):
                val = str(inp.get("value") or "").strip()
                if val:
                    user_answers.append(val)

            # Essay textarea
            for ta in ans_block.select("textarea"):
                val = _norm_ws(ta.get_text(" ", strip=True))
                if val:
                    user_answers.append(val)

            # Gapselect / matching dropdowns
            for sel in ans_block.select("select"):
                sel_opt = sel.select_one("option[selected]")
                if sel_opt:
                    val = _norm_ws(sel_opt.get_text(" ", strip=True))
                    if val:
                        user_answers.append(val)

        spec_fb_el = q.select_one(".outcome .specificfeedback, .specificfeedback")
        gen_fb_el = q.select_one(".outcome .generalfeedback, .generalfeedback")
        right_el = q.select_one(".outcome .rightanswer, .rightanswer")

        questions.append(
            {
                "number": _norm_ws(no_el.get_text(" ", strip=True)) if no_el else "",
                "question_type": qtype,
                "state": _norm_ws(state_el.get_text(" ", strip=True)) if state_el else "",
                "grade": _norm_ws(grade_el.get_text(" ", strip=True)) if grade_el else "",
                "prompt": clean_html_text(str(qtext_el), max_chars=8000) if qtext_el else "",
                "options": options,
                "user_answers": user_answers,
                "specific_feedback": clean_html_text(str(spec_fb_el), max_chars=4000)
                if spec_fb_el
                else "",
                "general_feedback": clean_html_text(str(gen_fb_el), max_chars=4000)
                if gen_fb_el
                else "",
                "right_answer": clean_html_text(str(right_el), max_chars=4000)
                if right_el
                else "",
                "file_links": _extract_pluginfile_links(q, base_url),
            }
        )

    return {
        "title": title,
        "final_url": final_url,
        "summary": summary,
        "question_count": len(questions),
        "questions": questions,
    }
