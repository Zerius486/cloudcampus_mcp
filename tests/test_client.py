import io
import json
import zipfile

import httpx
import pytest

from cloudcampus_mcp.client import CloudcampusClient
from cloudcampus_mcp.config import Settings
from cloudcampus_mcp.errors import CloudcampusAuthError, CloudcampusError

BASE = "https://www.cloudcampus.com.cn"


def _sample_h5p_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("h5p.json", json.dumps({"title": "Sample H5P", "mainLibrary": "H5P.TrueFalse"}))
        zf.writestr("content/content.json", json.dumps({"question": "Is sky blue?", "correct": "true"}))
    return buf.getvalue()


def _make_mock_transport():
    state = {"logged_in": False, "ajax_calls": 0, "expired_once": False}
    h5p_bytes = _sample_h5p_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/login/index.php" and request.method == "GET":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text='<input name="logintoken" value="tok123">',
            )
        if path == "/login/index.php" and request.method == "POST":
            body = request.content.decode("utf-8")
            if "password=wrong" in body:
                return httpx.Response(
                    200,
                    headers={"Content-Type": "text/html"},
                    text='<div class="alert-danger">Invalid login</div>',
                )
            state["logged_in"] = True
            return httpx.Response(
                303,
                headers={"Location": f"{BASE}/"},
            )
        if path == "/" and request.method == "GET":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text='<html><script>M.cfg = {"sesskey":"sess1","userId":99};</script></html>',
            )

        if not state["logged_in"]:
            return httpx.Response(302, headers={"Location": f"{BASE}/login/index.php"})

        if path == "/lib/ajax/service.php":
            state["ajax_calls"] += 1
            payload = json.loads(request.content.decode("utf-8"))
            method = payload[0]["methodname"]
            if method == "core_course_get_enrolled_courses_by_timeline_classification":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "error": False,
                            "data": {
                                "courses": [
                                    {
                                        "id": 101,
                                        "fullname": "EAP 101 &amp; Skills",
                                        "shortname": "EAP101",
                                        "coursecategory": "Autumn",
                                        "progress": 50,
                                        "viewurl": f"{BASE}/course/view.php?id=101",
                                    }
                                ]
                            },
                        }
                    ],
                )
            if method == "core_courseformat_get_state":
                if not state["expired_once"]:
                    state["expired_once"] = True
                    return httpx.Response(
                        200,
                        json=[
                            {
                                "error": True,
                                "exception": {
                                    "errorcode": "invalidsesskey",
                                    "message": "Invalid sesskey",
                                },
                            }
                        ],
                    )
                inner = {
                    "course": {"id": "101"},
                    "section": [
                        {"id": "1", "number": 1, "title": "Week 1", "visible": True, "cmlist": ["11"]},
                        {"id": "2", "number": 2, "title": "In-Class", "visible": True, "cmlist": ["12", "13"]},
                    ],
                    "cm": [
                        {"id": "11", "module": "resource", "name": "Syllabus", "visible": True, "uservisible": True, "url": f"{BASE}/mod/resource/view.php?id=11"},
                        {"id": "12", "module": "folder", "name": "Week 1 Files", "visible": True, "uservisible": True, "url": f"{BASE}/mod/folder/view.php?id=12"},
                        {"id": "13", "module": "h5pactivity", "name": "Warmup Quiz", "visible": True, "uservisible": True, "url": f"{BASE}/mod/h5pactivity/view.php?id=13"},
                    ],
                }
                return httpx.Response(200, json=[{"error": False, "data": json.dumps(inner)}])
            if method == "core_calendar_get_action_events_by_timesort":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "error": False,
                            "data": {
                                "events": [
                                    {
                                        "id": 7,
                                        "name": "Essay Due",
                                        "modulename": "assign",
                                        "eventtype": "due",
                                        "timestart": 1765123200,
                                        "overdue": False,
                                        "course": {"id": 101, "fullname": "EAP 101"},
                                        "url": f"{BASE}/mod/assign/view.php?id=55",
                                    }
                                ]
                            },
                        }
                    ],
                )
            return httpx.Response(200, json=[{"error": False, "data": {}}])

        if path == "/course/view.php":
            sec = request.url.params.get("section", "0")
            if sec == "2":
                return httpx.Response(
                    200,
                    headers={"Content-Type": "text/html"},
                    text=(
                        '<html><body><div role="main"><li id="section-2" class="section">'
                        '<h3 class="sectionname">In-Class</h3>'
                        '<li class="activity modtype_label" data-id="99"><div class="contentwithoutlink">'
                        f'<img src="{BASE}/pluginfile.php/9/mod_label/intro/rubric.png">'
                        "</div></li></li></div></body></html>"
                    ),
                )
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text=(
                    '<html><title>Course: EAP 101 | Cloudcampus</title><body>'
                    '<ul class="nav-tabs"><li><a href="/course/view.php?id=101&amp;section=1#tabs-tree-start">Week 1</a></li></ul>'
                    '<ul class="nav-tabs">'
                    '<li><a href="/course/view.php?id=101&amp;section=1#tabs-tree-start">Index</a></li>'
                    '<li><a href="/course/view.php?id=101&amp;section=2#tabs-tree-start">In-Class</a></li>'
                    "</ul>"
                    '<li class="section" data-id="1"></li></body></html>'
                ),
            )
        if path == "/mod/resource/view.php":
            return httpx.Response(
                303,
                headers={"Location": f"{BASE}/pluginfile.php/1/mod_resource/content/0/syllabus.pdf"},
            )
        if path == "/mod/folder/view.php":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text='<div role="main"><div class="foldertree"><ul><li><a href="/pluginfile.php/2/mod_folder/content/0/handout.txt">handout.txt</a></li></ul></div></div>',
            )
        if path == "/mod/h5pactivity/view.php":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text=f'<div role="main"><iframe src="{BASE}/h5p/embed.php?url={BASE}/pluginfile.php/3/quiz.h5p"></iframe></div>',
            )
        if path == "/pluginfile.php/1/mod_resource/content/0/syllabus.pdf":
            return httpx.Response(
                200,
                headers={"Content-Type": "application/pdf"},
                content=b"%PDF-1.4\nhello",
            )
        if path == "/pluginfile.php/2/mod_folder/content/0/handout.txt":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/plain"},
                content=b"handout content",
            )
        if path == "/pluginfile.php/3/quiz.h5p":
            return httpx.Response(
                200,
                headers={"Content-Type": "application/zip"},
                content=h5p_bytes,
            )
        if path == "/pluginfile.php/9/mod_label/intro/rubric.png":
            return httpx.Response(
                200,
                headers={"Content-Type": "image/png"},
                content=b"\x89PNG\r\n\x1a\n",
            )
        if path == "/mod/quiz/view.php":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text=(
                    '<div role="main"><h1>Unit 1 Quiz</h1>'
                    '<table class="quizattemptsummary"><tbody><tr><td>1</td><td>Finished</td>'
                    f'<td><a href="{BASE}/mod/quiz/review.php?attempt=77">Review</a></td></tr></tbody></table></div>'
                ),
            )
        if path == "/mod/quiz/review.php":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text=(
                    '<div role="main"><h1>Unit 1 Quiz</h1>'
                    '<table class="quizreviewsummary"><tr><th>Grade</th><td>10.00</td></tr></table>'
                    '<div class="que truefalse correct"><div class="info"><span class="no">Question 1</span></div>'
                    '<div class="qtext">2+2=4?</div><div class="answer"><div class="r0"><input type="radio" checked="checked"><label>True</label></div></div>'
                    '<div class="outcome"><div class="rightanswer">True</div></div></div></div>'
                ),
            )

        return httpx.Response(404, text="not found")

    return httpx.MockTransport(handler)


def test_security_guardrails(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDCAMPUS_ACCOUNT", "u")
    monkeypatch.setenv("CLOUDCAMPUS_PASSWORD", "p")
    client = CloudcampusClient(
        Settings(env_path=tmp_path / ".env", download_dir=tmp_path / "dl", request_delay_ms=0),
        transport=_make_mock_transport(),
    )
    with pytest.raises(CloudcampusError):
        client.validate_url("https://evil.example.com/file.pdf")
    with pytest.raises(CloudcampusError):
        client.validate_url("http://www.cloudcampus.com.cn/file.pdf")
    with pytest.raises(CloudcampusError):
        client.validate_url(f"{BASE}/mod/assign/editsubmission.php?id=1")
    with pytest.raises(CloudcampusError):
        client.call_ajax("mod_assign_save_submission", {})
    with pytest.raises(CloudcampusError):
        client.download_file(f"{BASE}/pluginfile.php/2/mod_folder/content/0/handout.txt", filename="../escape.txt")
    client.close()


def test_login_failure_raises_auth_error(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDCAMPUS_ACCOUNT", "u")
    monkeypatch.setenv("CLOUDCAMPUS_PASSWORD", "wrong")
    client = CloudcampusClient(
        Settings(env_path=tmp_path / ".env", download_dir=tmp_path / "dl", request_delay_ms=0),
        transport=_make_mock_transport(),
    )
    with pytest.raises(CloudcampusAuthError):
        client.login()
    client.close()


def test_end_to_end_read_and_download_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDCAMPUS_ACCOUNT", "u")
    monkeypatch.setenv("CLOUDCAMPUS_PASSWORD", "p")
    dl_dir = tmp_path / "dl"
    client = CloudcampusClient(
        Settings(env_path=tmp_path / ".env", download_dir=dl_dir, request_delay_ms=0),
        transport=_make_mock_transport(),
    )

    courses = client.list_courses()
    assert len(courses) == 1
    assert courses[0]["title"] == "EAP 101 & Skills"

    # Exercises auto-relogin on invalidsesskey inside get_course_structure
    struct = client.get_course_structure("101")
    assert struct["module_count"] == 3
    assert struct["is_tabbed_course"] is True
    assert struct["sections"][1]["parent_section"] == "Week 1"
    assert struct["sections"][1]["section_path"] == "Week 1 / In-Class"

    by_parent = client.list_course_files("101", section="Week 1")
    assert by_parent["count"] == 2

    sec = client.get_course_section("101", 1, include_subtabs=True)
    assert len(sec["subtab_contents"]) == 1
    assert f"{BASE}/pluginfile.php/9/mod_label/intro/rubric.png" in sec["all_file_links"]

    found = client.find_course_materials("101", extensions=["txt"])
    assert [f["name"] for f in found["files"]] == ["handout.txt"]

    found_media = client.find_course_materials("101", section="Week 1", include_section_media=True)
    assert any(f["module_type"] == "section_media" and f["name"] == "rubric.png" for f in found_media["files"])

    batch_dl = client.download_files(
        [
            f"{BASE}/pluginfile.php/9/mod_label/intro/rubric.png",
            f"{BASE}/pluginfile.php/9/mod_label/intro/rubric.png",
            f"{BASE}/pluginfile.php/999/missing.pdf",
        ]
    )
    assert batch_dl["total"] == 2
    assert batch_dl["downloaded_count"] == 1
    assert batch_dl["error_count"] == 1
    with pytest.raises(CloudcampusError):
        client.download_files([f"{BASE}/pluginfile.php/{i}/x.pdf" for i in range(51)])

    q_info = client.get_quiz_info(cmid="40")
    assert q_info["attempts"][0]["attempt_id"] == "77"
    q_rev = client.get_quiz_review(attempt_id="77")
    assert q_rev["summary"]["Grade"] == "10.00"
    assert q_rev["questions"][0]["user_answers"] == ["True"]

    h5p = client.get_h5p_content(cmid="13", include_attempts=False)
    assert h5p["package"]["title"] == "Sample H5P"
    assert h5p["package"]["items"][0]["correct"] == "true"

    dl_res = client.download_course_files("101")
    assert len(dl_res["downloaded"]) == 2
    assert len(dl_res["skipped"]) == 0

    # Second run skips existing files
    dl_res2 = client.download_course_files("101")
    assert len(dl_res2["downloaded"]) == 0
    assert len(dl_res2["skipped"]) == 2

    deadlines = client.get_upcoming_deadlines()
    assert deadlines["events"][0]["name"] == "Essay Due"
    client.close()
