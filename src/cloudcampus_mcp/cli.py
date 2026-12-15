"""Command-line interface for Cloudcampus (Moodle) MCP client."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .client import CloudcampusClient
from .config import Settings
from .errors import CloudcampusError


def _emit(data: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    if isinstance(data, list):
        for item in data:
            print(json.dumps(item, ensure_ascii=False))
        return
    if isinstance(data, dict):
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    print(data)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cloudcampus-cli",
        description="Read-only CLI for Cloudcampus (Moodle).",
    )
    parser.add_argument("--env", default="", help="Path to .env file")
    parser.add_argument("--json", action="store_true", help="Output formatted JSON")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("health", help="Check local config readiness")
    sub.add_parser("profile", help="Show user profile")

    p_courses = sub.add_parser("courses", help="List enrolled courses")
    p_courses.add_argument("--classification", default="all")
    p_courses.add_argument("--refresh", action="store_true")

    p_struct = sub.add_parser("structure", help="Show course section/module tree")
    p_struct.add_argument("course_id")
    p_struct.add_argument("--no-labels", action="store_true")
    p_struct.add_argument("--no-completion", action="store_true")

    p_sec = sub.add_parser("section", help="Read rendered content of a course section/tab")
    p_sec.add_argument("course_id")
    p_sec.add_argument("section_number", type=int)
    p_sec.add_argument("--subtabs", action="store_true")

    p_files = sub.add_parser("files", help="List course files/modules")
    p_files.add_argument("course_id")
    p_files.add_argument("--all", action="store_true")
    p_files.add_argument("--section", default="")
    p_files.add_argument("--keyword", default="")
    p_files.add_argument("--resolve", action="store_true")

    p_find = sub.add_parser("find", help="Find downloadable files recursively")
    p_find.add_argument("course_id")
    p_find.add_argument("--keyword", default="")
    p_find.add_argument("--ext", action="append", default=[])
    p_find.add_argument("--section", default="")
    p_find.add_argument("--include-h5p", action="store_true")
    p_find.add_argument("--include-section-media", action="store_true")

    p_dl_urls = sub.add_parser("download-urls", help="Batch download up to 50 direct URLs")
    p_dl_urls.add_argument("urls", nargs="+")
    p_dl_urls.add_argument("--output", default="")
    p_dl_urls.add_argument("--overwrite", action="store_true")

    p_dl = sub.add_parser("download", help="Download course files")
    p_dl.add_argument("course_id")
    p_dl.add_argument("--output", default="")
    p_dl.add_argument("--module-url", default="")
    p_dl.add_argument("--cmid", default="")
    p_dl.add_argument("--section", default="")
    p_dl.add_argument("--keyword", default="")
    p_dl.add_argument("--include-h5p", action="store_true")
    p_dl.add_argument("--limit", type=int, default=0)
    p_dl.add_argument("--overwrite", action="store_true")

    p_assign = sub.add_parser("assignments", help="List course assignments")
    p_assign.add_argument("course_id")
    p_assign.add_argument("--status", action="store_true")

    p_h5p = sub.add_parser("h5p", help="Inspect H5P content and attempts")
    p_h5p.add_argument("--url", default="")
    p_h5p.add_argument("--cmid", default="")

    p_quiz = sub.add_parser("quiz", help="Inspect standard Moodle quiz info or attempt review")
    p_quiz.add_argument("--url", default="")
    p_quiz.add_argument("--cmid", default="")
    p_quiz.add_argument("--attempt-id", default="")
    p_quiz.add_argument("--review-url", default="")

    p_book = sub.add_parser("book", help="Read Moodle book content")
    p_book.add_argument("--url", default="")
    p_book.add_argument("--cmid", default="")
    p_book.add_argument("--chapter-id", default="")

    p_forum = sub.add_parser("forum", help="List forum discussions or read a thread")
    p_forum.add_argument("--url", default="")
    p_forum.add_argument("--cmid", default="")
    p_forum.add_argument("--discussion-id", default="")

    p_grades = sub.add_parser("grades", help="Show grade overview or course grades")
    p_grades.add_argument("course_id", nargs="?", default="")

    p_deadlines = sub.add_parser("deadlines", help="Show upcoming deadlines")
    p_deadlines.add_argument("--course-id", default="")
    p_deadlines.add_argument("--limit", type=int, default=20)

    p_cal = sub.add_parser("calendar", help="Show calendar events")
    p_cal.add_argument("--view", default="upcoming")
    p_cal.add_argument("--year", type=int, default=0)
    p_cal.add_argument("--month", type=int, default=0)
    p_cal.add_argument("--course-id", default="")

    p_notif = sub.add_parser("notifications", help="Show popup notifications")
    p_notif.add_argument("--limit", type=int, default=20)

    p_msg = sub.add_parser("messages", help="Show messaging conversations")
    p_msg.add_argument("--conversation-id", default="")
    p_msg.add_argument("--limit", type=int, default=20)

    p_part = sub.add_parser("participants", help="List course participants")
    p_part.add_argument("course_id")
    p_part.add_argument("--role", default="")

    p_mod = sub.add_parser("module", help="Read generic module content")
    p_mod.add_argument("url")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = Settings(env_path=Path(args.env)) if args.env else Settings()
    client = CloudcampusClient(settings)

    try:
        cmd = args.command
        if cmd == "health":
            res: Any = client.health_check()
        elif cmd == "profile":
            res = client.get_profile()
        elif cmd == "courses":
            res = client.list_courses(
                classification=args.classification, refresh=args.refresh
            )
        elif cmd == "structure":
            res = client.get_course_structure(
                args.course_id,
                include_labels=not args.no_labels,
                include_completion=not args.no_completion,
            )
        elif cmd == "section":
            res = client.get_course_section(
                args.course_id,
                section_number=args.section_number,
                include_subtabs=args.subtabs,
            )
        elif cmd == "files":
            res = client.list_course_files(
                args.course_id,
                include_all_types=args.all,
                section=args.section,
                keyword=args.keyword,
                resolve_urls=args.resolve,
            )
        elif cmd == "find":
            res = client.find_course_materials(
                args.course_id,
                keyword=args.keyword,
                extensions=args.ext or None,
                section=args.section,
                include_h5p=args.include_h5p,
                include_section_media=args.include_section_media,
            )
        elif cmd == "download-urls":
            res = client.download_files(
                args.urls,
                output_dir=args.output or None,
                overwrite=args.overwrite,
            )
        elif cmd == "download":
            res = client.download_course_files(
                args.course_id,
                output_dir=args.output or None,
                module_url=args.module_url,
                cmid=args.cmid,
                section=args.section,
                keyword=args.keyword,
                include_h5p=args.include_h5p,
                limit=args.limit,
                overwrite=args.overwrite,
            )
        elif cmd == "assignments":
            res = client.list_assignments(args.course_id, include_status=args.status)
        elif cmd == "h5p":
            res = client.get_h5p_content(url=args.url, cmid=args.cmid)
        elif cmd == "quiz":
            if args.attempt_id or args.review_url:
                res = client.get_quiz_review(
                    url=args.review_url, attempt_id=args.attempt_id
                )
            else:
                res = client.get_quiz_info(url=args.url, cmid=args.cmid)
        elif cmd == "book":
            res = client.get_book_content(
                url=args.url, cmid=args.cmid, chapter_id=args.chapter_id
            )
        elif cmd == "forum":
            if args.discussion_id or "/discuss.php" in args.url:
                res = client.get_forum_discussion(
                    url=args.url, discussion_id=args.discussion_id
                )
            else:
                res = client.list_forum_discussions(url=args.url, cmid=args.cmid)
        elif cmd == "grades":
            res = (
                client.get_course_grades(args.course_id)
                if args.course_id
                else client.get_grades_overview()
            )
        elif cmd == "deadlines":
            res = client.get_upcoming_deadlines(
                course_id=args.course_id, limit=args.limit
            )
        elif cmd == "calendar":
            res = client.get_calendar_events(
                view=args.view,
                year=args.year,
                month=args.month,
                course_id=args.course_id,
            )
        elif cmd == "notifications":
            res = client.get_notifications(limit=args.limit)
        elif cmd == "messages":
            res = (
                client.get_conversation_messages(
                    args.conversation_id, limit=args.limit
                )
                if args.conversation_id
                else client.list_messages(limit=args.limit)
            )
        elif cmd == "participants":
            res = client.list_course_participants(
                args.course_id, role_filter=args.role
            )
        elif cmd == "module":
            res = client.get_module_content(url=args.url)
        else:
            parser.error(f"Unknown command: {cmd}")
            return 2

        _emit(res, as_json=args.json or cmd != "courses")
        return 0
    except CloudcampusError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
