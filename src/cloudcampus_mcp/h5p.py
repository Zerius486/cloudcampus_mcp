"""Safe in-memory H5P (.h5p ZIP) content and quiz extractor."""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any

from .errors import CloudcampusError
from .parsers import clean_html_text

MEDIA_EXTENSIONS = (
    ".mp3",
    ".wav",
    ".ogg",
    ".m4a",
    ".mp4",
    ".webm",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".webp",
    ".pdf",
)


def _strip_html(val: Any, max_chars: int = 8000) -> str:
    if not isinstance(val, str):
        return ""
    return clean_html_text(val, max_chars=max_chars)


def _lib_name(library: str) -> str:
    return library.split(" ", 1)[0] if library else ""


def _extract_node(node: Any, items: list[dict[str, Any]], depth: int = 0) -> None:
    if depth > 12 or not isinstance(node, dict):
        return

    # Moodle H5P sub-content wrapper: {"library": "H5P.MultiChoice 1.16", "params": {...}}
    if "library" in node and "params" in node and isinstance(node["params"], dict):
        lib = _lib_name(str(node["library"]))
        params = node["params"]
        extracted = _extract_by_library(lib, params, depth)
        if extracted:
            items.append(extracted)
            return

    # Generic nested containers (H5P.Column, InteractiveBook, QuestionSet, etc.)
    for key in ("content", "chapters", "questions", "cards", "panels", "slides", "elements"):
        sub = node.get(key)
        if isinstance(sub, list):
            for child in sub:
                if isinstance(child, dict):
                    if "action" in child and isinstance(child["action"], dict):
                        _extract_node(child["action"], items, depth + 1)
                    elif "content" in child and isinstance(child["content"], dict):
                        _extract_node(child["content"], items, depth + 1)
                    elif "item" in child and isinstance(child["item"], dict):
                        _extract_node(child["item"], items, depth + 1)
                    else:
                        _extract_node(child, items, depth + 1)


def _extract_by_library(lib: str, params: dict[str, Any], depth: int) -> dict[str, Any] | None:
    if lib == "H5P.AdvancedText":
        text = _strip_html(params.get("text", ""))
        return {"type": lib, "text": text} if text else None

    if lib == "H5P.MultiChoice":
        question = _strip_html(params.get("question", ""))
        answers = []
        for ans in params.get("answers", []) or []:
            if isinstance(ans, dict):
                answers.append(
                    {
                        "text": _strip_html(ans.get("text", "")),
                        "correct": bool(ans.get("correct", False)),
                    }
                )
        return {"type": lib, "question": question, "answers": answers}

    if lib == "H5P.TrueFalse":
        return {
            "type": lib,
            "question": _strip_html(params.get("question", "")),
            "correct": str(params.get("correct", "")),
        }

    if lib == "H5P.Blanks":
        texts = [
            _strip_html(q)
            for q in (params.get("questions", []) or [])
            if isinstance(q, str)
        ]
        return {
            "type": lib,
            "task_description": _strip_html(params.get("text", "")),
            "questions": texts,
        }

    if lib == "H5P.DragText":
        return {
            "type": lib,
            "task_description": _strip_html(params.get("taskDescription", "")),
            "text_field": _strip_html(params.get("textField", "")),
        }

    if lib == "H5P.MarkTheWords":
        return {
            "type": lib,
            "task_description": _strip_html(params.get("taskDescription", "")),
            "text_field": _strip_html(params.get("textField", "")),
        }

    if lib == "H5P.SingleChoiceSet":
        choices = []
        for ch in params.get("choices", []) or []:
            if isinstance(ch, dict):
                choices.append(
                    {
                        "question": _strip_html(ch.get("question", "")),
                        "answers": [
                            _strip_html(a)
                            for a in (ch.get("answers", []) or [])
                            if isinstance(a, str)
                        ],
                    }
                )
        return {"type": lib, "choices": choices}

    if lib == "H5P.Summary":
        summaries = []
        for grp in params.get("summaries", []) or []:
            if isinstance(grp, dict):
                summaries.append(
                    [
                        _strip_html(s)
                        for s in (grp.get("summary", []) or [])
                        if isinstance(s, str)
                    ]
                )
        return {
            "type": lib,
            "intro": _strip_html(params.get("intro", "")),
            "summaries": summaries,
        }

    if lib == "H5P.Dialogcards":
        cards = []
        for card in params.get("dialogs", []) or []:
            if isinstance(card, dict):
                cards.append(
                    {
                        "text": _strip_html(card.get("text", "")),
                        "answer": _strip_html(card.get("answer", "")),
                    }
                )
        return {
            "type": lib,
            "title": _strip_html(params.get("title", "")),
            "description": _strip_html(params.get("description", "")),
            "cards": cards,
        }

    if lib == "H5P.Accordion":
        panels = []
        for panel in params.get("panels", []) or []:
            if isinstance(panel, dict):
                sub_items: list[dict[str, Any]] = []
                _extract_node(panel.get("content", {}), sub_items, depth + 1)
                panels.append(
                    {
                        "title": _strip_html(panel.get("title", "")),
                        "content": sub_items,
                    }
                )
        return {"type": lib, "panels": panels}

    if lib == "H5P.Essay":
        return {
            "type": lib,
            "task_description": _strip_html(params.get("taskDescription", "")),
            "sample_solution": _strip_html(
                (params.get("solution") or {}).get("sample", "")
            ),
        }

    if lib == "H5P.Audio":
        files = [f.get("path", "") for f in (params.get("files", []) or []) if isinstance(f, dict)]
        return {"type": lib, "files": [f for f in files if f]}

    if lib == "H5P.Image":
        file_obj = params.get("file") or {}
        path = file_obj.get("path", "") if isinstance(file_obj, dict) else ""
        alt = _strip_html(params.get("alt", ""))
        return {"type": lib, "path": path, "alt": alt} if (path or alt) else None

    if lib in ("H5P.Column", "H5P.QuestionSet", "H5P.InteractiveBook"):
        sub_items = []
        _extract_node(params, sub_items, depth + 1)
        return {"type": lib, "items": sub_items} if sub_items else None

    if lib == "H5P.CoursePresentation":
        pres = params.get("presentation") if isinstance(params.get("presentation"), dict) else params
        raw_slides = pres.get("slides", []) or []
        slides_out = []
        for idx, slide in enumerate(raw_slides, start=1):
            if not isinstance(slide, dict):
                continue
            slide_items: list[dict[str, Any]] = []
            for el in slide.get("elements", []) or []:
                if isinstance(el, dict) and isinstance(el.get("action"), dict):
                    _extract_node(el["action"], slide_items, depth + 1)
            kw_list = slide.get("keywords") or []
            slide_title = ""
            if isinstance(kw_list, list) and kw_list and isinstance(kw_list[0], dict):
                slide_title = _strip_html(kw_list[0].get("main", ""))
            slides_out.append({"slide": idx, "title": slide_title, "items": slide_items})
        return {"type": lib, "slides": slides_out} if slides_out else None

    if lib == "H5P.InteractiveVideo":
        iv = params.get("interactiveVideo") if isinstance(params.get("interactiveVideo"), dict) else params
        video_obj = iv.get("video") if isinstance(iv.get("video"), dict) else {}
        video_files = [
            f.get("path", "")
            for f in (video_obj.get("files", []) or [])
            if isinstance(f, dict) and f.get("path")
        ]
        assets = iv.get("assets") if isinstance(iv.get("assets"), dict) else {}
        interactions_out = []
        for inter in assets.get("interactions", []) or []:
            if not isinstance(inter, dict):
                continue
            dur = inter.get("duration") if isinstance(inter.get("duration"), dict) else {}
            inter_items: list[dict[str, Any]] = []
            if isinstance(inter.get("action"), dict):
                _extract_node(inter["action"], inter_items, depth + 1)
            interactions_out.append(
                {
                    "from": dur.get("from"),
                    "to": dur.get("to"),
                    "label": _strip_html(inter.get("label", "")),
                    "items": inter_items,
                }
            )
        return {
            "type": lib,
            "video_files": video_files,
            "interactions": interactions_out,
        }

    if lib == "H5P.DragQuestion":
        q_obj = params.get("question") if isinstance(params.get("question"), dict) else {}
        task = q_obj.get("task") if isinstance(q_obj.get("task"), dict) else {}
        elements_out = []
        for el in task.get("elements", []) or []:
            if not isinstance(el, dict):
                continue
            el_items: list[dict[str, Any]] = []
            if isinstance(el.get("type"), dict):
                _extract_node(el["type"], el_items, depth + 1)
            elements_out.append(
                {
                    "drop_zones": el.get("dropZones", []),
                    "items": el_items,
                }
            )
        drop_zones_out = []
        for dz in task.get("dropZones", []) or []:
            if not isinstance(dz, dict):
                continue
            drop_zones_out.append(
                {
                    "label": _strip_html(dz.get("label", "")),
                    "correct_elements": dz.get("correctElements", []),
                }
            )
        return {
            "type": lib,
            "drop_zones": drop_zones_out,
            "elements": elements_out,
        }

    if lib == "H5P.Crossword":
        words_out = []
        for w in params.get("words", []) or []:
            if isinstance(w, dict):
                extra = w.get("extraClue") if isinstance(w.get("extraClue"), dict) else {}
                extra_items: list[dict[str, Any]] = []
                if extra:
                    _extract_node(extra, extra_items, depth + 1)
                words_out.append(
                    {
                        "clue": _strip_html(w.get("clue", "")),
                        "answer": str(w.get("answer", "")).strip(),
                        "extra_clue": extra_items,
                    }
                )
        return {
            "type": lib,
            "task_description": _strip_html(params.get("taskDescription", "")),
            "words": words_out,
        }

    if lib == "H5P.Flashcards":
        cards_out = []
        for card in params.get("cards", []) or []:
            if isinstance(card, dict):
                img = card.get("image") if isinstance(card.get("image"), dict) else {}
                tip_obj = card.get("tip") if isinstance(card.get("tip"), dict) else {}
                cards_out.append(
                    {
                        "text": _strip_html(card.get("text", "")),
                        "answer": _strip_html(card.get("answer", "")),
                        "tip": _strip_html(tip_obj.get("text", ""))
                        if tip_obj
                        else _strip_html(card.get("tip", "")),
                        "image_path": str(img.get("path", "")),
                    }
                )
        return {
            "type": lib,
            "description": _strip_html(params.get("description", "")),
            "cards": cards_out,
        }

    if lib == "H5P.SortParagraphs":
        paragraphs = [
            _strip_html(p)
            for p in (params.get("paragraphs", []) or [])
            if isinstance(p, str) and _strip_html(p)
        ]
        return {
            "type": lib,
            "task_description": _strip_html(params.get("taskDescription", "")),
            "paragraphs": paragraphs,
        }

    # Generic fallback: collect top-level text/question strings & recurse into nested sub-contents
    sub_items = []
    _extract_node(params, sub_items, depth + 1)
    snippets: dict[str, Any] = {}
    for k in ("title", "text", "question", "taskDescription", "description", "intro"):
        val = params.get(k)
        if isinstance(val, str) and val.strip():
            cleaned = _strip_html(val)
            if cleaned:
                snippets[k] = cleaned
    if sub_items:
        snippets["items"] = sub_items
    if snippets:
        return {"type": lib, **snippets}
    return None


def parse_h5p_package(
    zip_bytes: bytes,
    max_uncompressed_bytes: int = 50 * 1024 * 1024,
) -> dict[str, Any]:
    """Parse an .h5p ZIP archive safely in memory into metadata, media list, and structured items."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise CloudcampusError("H5P 资源不是有效的 ZIP 压缩包。") from exc

    with zf:
        total_uncompressed = sum(info.file_size for info in zf.infolist())
        if total_uncompressed > max_uncompressed_bytes:
            raise CloudcampusError(
                f"H5P 解压体积过大（{total_uncompressed} bytes），已拒绝解析。"
            )

        names = set(zf.namelist())
        meta: dict[str, Any] = {}
        if "h5p.json" in names:
            meta = json.loads(zf.read("h5p.json").decode("utf-8", errors="replace"))

        content_raw: dict[str, Any] = {}
        if "content/content.json" in names:
            content_raw = json.loads(
                zf.read("content/content.json").decode("utf-8", errors="replace")
            )

        media_files = sorted(
            name
            for name in names
            if name.startswith("content/")
            and name.lower().endswith(MEDIA_EXTENSIONS)
        )

        main_lib = _lib_name(str(meta.get("mainLibrary", "")))
        items: list[dict[str, Any]] = []
        if main_lib and content_raw:
            top = _extract_by_library(main_lib, content_raw, 0)
            if top:
                if top.get("type") in ("H5P.Column", "H5P.QuestionSet", "H5P.InteractiveBook") and "items" in top:
                    items = top["items"]
                else:
                    items = [top]
        if not items and content_raw:
            _extract_node(content_raw, items, 0)

        return {
            "title": str(meta.get("title", "")),
            "language": str(meta.get("language", "")),
            "main_library": str(meta.get("mainLibrary", "")),
            "media_files": media_files,
            "items": items,
        }
