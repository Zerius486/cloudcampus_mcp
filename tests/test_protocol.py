import os
import sys

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

EXPECTED_TOOLS = {
    "health_check",
    "get_profile",
    "list_courses",
    "get_recent_courses",
    "search_courses",
    "get_course_structure",
    "get_course_section",
    "list_course_files",
    "find_course_materials",
    "download_file",
    "download_files",
    "download_course_files",
    "get_module_content",
    "list_assignments",
    "get_assignment_detail",
    "get_h5p_content",
    "get_quiz_info",
    "get_quiz_review",
    "get_book_content",
    "list_forum_discussions",
    "get_forum_discussion",
    "get_grades_overview",
    "get_course_grades",
    "get_upcoming_deadlines",
    "get_calendar_events",
    "get_notifications",
    "list_messages",
    "get_conversation_messages",
    "list_course_participants",
}


def test_stdio_tools_and_health():
    async def run():
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "cloudcampus_mcp.server"],
            env=dict(os.environ),
        )
        with anyio.fail_after(30):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.list_tools()
                    assert {t.name for t in result.tools} == EXPECTED_TOOLS
                    health = await session.call_tool("health_check", {})
                    assert not health.isError
                    assert "cloudcampus_mcp" in health.content[0].text
                    batch = await session.call_tool(
                        "download_files", {"urls": ["https://www.cloudcampus.com.cn/a.pdf"] * 51}
                    )
                    assert "50" in batch.content[0].text

    anyio.run(run)
