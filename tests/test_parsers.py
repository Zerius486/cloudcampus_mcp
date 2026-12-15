from cloudcampus_mcp.parsers import (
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
    parse_moodle_cfg,
    parse_participants,
    parse_profile,
    parse_quiz_review_page,
    parse_quiz_view_page,
    safe_filename,
)

BASE = "https://www.cloudcampus.com.cn"


def test_safe_filename_guards_reserved_and_long_names():
    assert safe_filename('a/b:c*d?"<>|.pdf') == "a_b_c_d_.pdf"
    assert safe_filename("CON.txt") == "file_CON.txt"
    assert safe_filename("   ...  ") == "untitled"
    long_name = "x" * 220 + ".pptx"
    out = safe_filename(long_name, max_len=50)
    assert len(out) <= 50
    assert out.endswith(".pptx")


def test_login_and_cfg_parsers():
    html_str = """
    <html><head><script>
    M.cfg = {"wwwroot":"https://www.cloudcampus.com.cn","sesskey":"abc123","userId":42};
    </script></head><body>
    <input type="hidden" name="logintoken" value="tok999">
    <div class="alert alert-danger">Invalid login, please try again</div>
    </body></html>
    """
    assert parse_login_token(html_str) == "tok999"
    assert parse_login_error(html_str) == "Invalid login, please try again"
    cfg = parse_moodle_cfg(html_str)
    assert cfg["sesskey"] == "abc123"
    assert cfg["userId"] == 42


def test_parse_home_courses_and_course_enrichment():
    home = """
    <a href="/course/view.php?id=101">Course <span>One</span></a>
    <a href="/course/view.php?id=101">Course One</a>
    <a href="https://www.cloudcampus.com.cn/course/view.php?id=202">Course Two</a>
    """
    courses = parse_home_courses(home, BASE)
    assert [c["course_id"] for c in courses] == ["101", "202"]
    assert courses[0]["title"] == "Course One"

    course_html = """
    <html><title>Course: Test Course | Cloudcampus</title><body>
    <li class="section" data-id="10">
      <div class="summary"><p>Week 1 intro</p></div>
      <li class="activity modtype_label" data-id="501">
        <div class="contentwithoutlink">Read chapter 1 <a href="/pluginfile.php/1/a.pdf">a.pdf</a></div>
      </li>
      <li class="activity modtype_assign" data-id="502">
        <button class="btn btn-success" data-action="toggle-manual-completion">Done</button>
        <div class="availabilityinfo">Restricted Not available unless done</div>
      </li>
    </li></body></html>
    """
    enriched = parse_course_page_enrichment(course_html, BASE)
    assert enriched["sections"]["10"]["summary"] == "Week 1 intro"
    assert enriched["cms"]["501"]["label_text"].startswith("Read chapter 1")
    assert enriched["cms"]["501"]["file_links"] == [f"{BASE}/pluginfile.php/1/a.pdf"]
    assert enriched["cms"]["502"]["completion"] == "done"
    assert "Restricted" in enriched["cms"]["502"]["availability"]


def test_parse_folder_nested():
    folder_html = """
    <div role="main">
      <h2>Workshop 1</h2>
      <div class="foldertree">
        <ul>
          <li><span>Slides</span>
            <ul>
              <li><a href="/pluginfile.php/10/mod_folder/content/0/Slides/deck.pdf?forcedownload=1">deck.pdf</a></li>
            </ul>
          </li>
          <li><a href="/pluginfile.php/10/mod_folder/content/0/notes.docx">notes.docx</a></li>
        </ul>
      </div>
    </div>
    """
    parsed = parse_folder_page(folder_html, BASE)
    assert parsed["title"] == "Workshop 1"
    assert parsed["files"] == [
        {
            "name": "deck.pdf",
            "folder_path": "Slides",
            "url": f"{BASE}/pluginfile.php/10/mod_folder/content/0/Slides/deck.pdf?forcedownload=1",
        },
        {
            "name": "notes.docx",
            "folder_path": "",
            "url": f"{BASE}/pluginfile.php/10/mod_folder/content/0/notes.docx",
        },
    ]


def test_parse_assign_book_forum_grades_participants_profile_h5p():
    assign_html = """
    <div role="main">
      <h1>Essay 1</h1>
      <div class="activity-dates"><div>Due: Friday, 10 Jan 2026</div></div>
      <div id="intro">Write 500 words <a href="/pluginfile.php/2/brief.pdf">brief.pdf</a></div>
      <div class="submissionstatustable">
        <table>
          <tr><th>Submission status</th><td>Submitted for grading</td></tr>
          <tr><th>File submissions</th><td><a href="/pluginfile.php/3/my.docx">my.docx</a></td></tr>
        </table>
      </div>
      <div class="feedback"><table><tr><th>Grade</th><td>85.00 / 100.00</td></tr></table></div>
    </div>
    """
    assign = parse_assign_page(assign_html, f"{BASE}/mod/assign/view.php?id=9", BASE)
    assert assign["title"] == "Essay 1"
    assert assign["submission_status"]["Submission status"] == "Submitted for grading"
    assert assign["intro_attachments"][0]["name"] == "brief.pdf"
    assert assign["submitted_files"][0]["name"] == "my.docx"
    assert assign["feedback"]["details"]["Grade"] == "85.00 / 100.00"

    book_html = """
    <div class="book_toc">
      <ul>
        <li><strong>1. Overview</strong></li>
        <li><a href="view.php?id=50&amp;chapterid=1002">2. Details</a></li>
      </ul>
    </div>
    <div role="main"><div class="book_content"><h3>1. Overview</h3><p>Hello book</p></div></div>
    """
    book = parse_book_page(book_html, f"{BASE}/mod/book/view.php?id=50", BASE)
    assert len(book["toc"]) == 2
    assert book["toc"][1]["url"] == f"{BASE}/mod/book/view.php?id=50&chapterid=1002"
    assert "Hello book" in book["current_chapter"]["text"]

    forum_html = """
    <div role="main">
      <h1>Announcements</h1>
      <table class="discussion-list"><tbody>
        <tr class="discussion">
          <td><a href="/mod/forum/discuss.php?d=77">Welcome</a></td>
          <td class="author-info">Prof Lee</td>
          <td class="replies">2</td>
        </tr>
      </tbody></table>
    </div>
    """
    forum = parse_forum_page(forum_html, BASE)
    assert forum["discussions"][0]["discussion_id"] == "77"

    disc_html = """
    <div role="main">
      <h1>Welcome</h1>
      <article class="forum-post-container" data-post-id="11">
        <h3>Welcome</h3>
        <div class="author"><a href="#">Prof Lee</a></div>
        <time>Mon, 1 Sep</time>
        <div class="post-content-container"><p>Class starts Monday.</p></div>
      </article>
    </div>
    """
    disc = parse_forum_discussion(disc_html, f"{BASE}/mod/forum/discuss.php?d=77", BASE)
    assert disc["posts"][0]["author"] == "Prof Lee"
    assert "Class starts Monday." in disc["posts"][0]["text"]

    grades_ov_html = """
    <div role="main"><table><tbody>
      <tr><td><a href="/grade/report/user/index.php?id=101">EAP 101</a></td><td>92.50</td></tr>
    </tbody></table></div>
    """
    ov = parse_grades_overview(grades_ov_html, BASE)
    assert ov == [
        {
            "course_id": "101",
            "course_name": "EAP 101",
            "course_url": f"{BASE}/grade/report/user/index.php?id=101",
            "grade": "92.50",
        }
    ]

    grades_user_html = """
    <div role="main">
      <h1>User report</h1>
      <table class="user-grade">
        <thead><tr><th>Grade item</th><th>Weight</th><th>Grade</th><th>Range</th><th>Percentage</th></tr></thead>
        <tbody>
          <tr><th>Quiz 1</th><td>20%</td><td>90.00 Grade analysis</td><td>0-100</td><td>90.00 %</td></tr>
        </tbody>
      </table>
    </div>
    """
    guser = parse_course_grades(grades_user_html, BASE)
    assert guser["items"][0]["grade"] == "90.00"
    assert guser["items"][0]["percentage"] == "90.00 %"

    part_html = """
    <div role="main"><table id="participants"><tbody>
      <tr>
        <td><a href="/user/view.php?id=5&amp;course=10"><span class="userinitials">AB</span>Alice Bob</a></td>
        <td>Student</td><td>Group A</td><td>2 mins</td>
      </tr>
    </tbody></table></div>
    """
    parts = parse_participants(part_html, BASE)
    assert parts[0]["user_id"] == "5"
    assert parts[0]["name"] == "Alice Bob"
    assert parts[0]["roles"] == "Student"

    prof_html = """
    <div role="main">
      <h1>Alice Bob: Public profile</h1>
      <dl>
        <dt>Country</dt><dd>China</dd>
        <dt>Course profiles</dt><dd><ul><li><a href="/user/view.php?id=5&amp;course=10">EAP 101</a></li></ul></dd>
      </dl>
    </div>
    """
    prof = parse_profile(prof_html, BASE)
    assert prof["name"] == "Alice Bob"
    assert prof["details"]["Country"] == "China"
    assert prof["courses"][0]["course_id"] == "10"

    h5p_html = """
    <div role="main">
      <h1>Grammar Quiz</h1>
      <a href="https://www.cloudcampus.com.cn/mod/h5pactivity/report.php?a=12&amp;userid=5">Attempts</a>
      <iframe src="https://www.cloudcampus.com.cn/h5p/embed.php?url=https%3A%2F%2Fwww.cloudcampus.com.cn%2Fpluginfile.php%2F99%2Fmod_h5pactivity%2Fpackage%2F0%2Fquiz.h5p&amp;preventredirect=1"></iframe>
    </div>
    """
    h5p = parse_h5p_page(h5p_html, f"{BASE}/mod/h5pactivity/view.php?id=88", BASE)
    assert h5p["package_url"] == f"{BASE}/pluginfile.php/99/mod_h5pactivity/package/0/quiz.h5p"
    assert "report.php" in h5p["report_url"]

    rep_html = """
    <div role="main">
      <table><thead><tr><th>#</th><th>Date</th><th>Score</th><th>Max score</th><th>Duration</th></tr></thead>
      <tbody><tr><td>1</td><td>Today</td><td>8 / 10</td><td>10</td><td>1 min</td></tr></tbody></table>
      <table><thead><tr><th>#</th><th>Date</th><th>Score</th><th>Max score</th><th>Duration</th></tr></thead>
      <tbody><tr><td>1</td><td>Today</td><td>8 / 10</td><td>10</td><td>1 min</td></tr></tbody></table>
    </div>
    """
    rep = parse_h5p_report(rep_html)
    assert len(rep) == 1
    assert rep[0]["score"] == "8 / 10"


def test_parse_course_tabs_and_section_with_embedded_image():
    tab_html = """
    <html><body>
      <ul class="nav-tabs"></ul>
      <ul class="nav-tabs">
        <li><a class="nav-link active" href="/course/view.php?id=10001&amp;section=0#tabs-tree-start">Overview</a></li>
        <li><a class="nav-link" href="/course/view.php?id=10001&amp;section=65#tabs-tree-start">Week 15</a></li>
      </ul>
      <ul class="nav-tabs">
        <li><a class="nav-link active" href="/course/view.php?id=10001&amp;section=65#tabs-tree-start">Index</a></li>
        <li><a class="nav-link" href="/course/view.php?id=10001&amp;section=67#tabs-tree-start">In-Class</a></li>
      </ul>
      <div role="main">
        <li id="section-67" class="section">
          <h3 class="sectionname">In-Class</h3>
          <div class="summary"><p>Review tasks</p></div>
          <li class="activity modtype_label" data-id="2001">
            <div class="contentwithoutlink">
              <p>Self-reflection rubric:</p>
              <img src="https://www.cloudcampus.com.cn/pluginfile.php/3001/mod_label/intro/rubric.png" alt="Rubric">
            </div>
          </li>
          <li class="activity modtype_folder" data-id="2002">
            <a class="aalink" href="https://www.cloudcampus.com.cn/mod/folder/view.php?id=2002">
              <span class="instancename">Whole-course review <span class="accesshide">Folder</span></span>
            </a>
          </li>
        </li>
      </div>
    </body></html>
    """
    tabs = parse_course_tabs(tab_html, BASE)
    assert [(t["section_number"], t["title"]) for t in tabs] == [(0, "Overview"), (65, "Week 15")]

    sec = parse_course_section_page(tab_html, f"{BASE}/course/view.php?id=10001&section=67", BASE, 67)
    assert sec["title"] == "In-Class"
    assert sec["summary"] == "Review tasks"
    assert [s["section_number"] for s in sec["subtabs"]] == [65, 67]
    assert sec["labels"][0]["file_links"] == [
        f"{BASE}/pluginfile.php/3001/mod_label/intro/rubric.png"
    ]
    assert sec["modules"][0]["name"] == "Whole-course review"
    assert sec["modules"][0]["module_type"] == "folder"
    assert sec["file_links"] == [f"{BASE}/pluginfile.php/3001/mod_label/intro/rubric.png"]


def test_parse_quiz_view_and_review_pages():
    view_html = """
    <div role="main">
      <h1>Midterm Practice Quiz</h1>
      <div id="intro"><p>Read instructions carefully.</p></div>
      <div class="activity-dates"><div>Closes: Friday, 20 Dec 2026</div></div>
      <div class="quizinfo"><p>Attempts allowed: 2</p><p>Time limit: 30 mins</p></div>
      <table class="quizattemptsummary">
        <thead><tr><th>Attempt</th><th>State</th><th>Marks / 10.00</th><th>Grade / 100.00</th><th>Review</th></tr></thead>
        <tbody>
          <tr>
            <td>1</td><td>Finished</td><td>8.00</td><td>80.00</td>
            <td><a href="/mod/quiz/review.php?attempt=555">Review</a></td>
          </tr>
        </tbody>
      </table>
      <div class="quizfeedback"><p>Well done!</p></div>
    </div>
    """
    view = parse_quiz_view_page(view_html, f"{BASE}/mod/quiz/view.php?id=88", BASE)
    assert view["title"] == "Midterm Practice Quiz"
    assert view["quiz_info"] == ["Attempts allowed: 2", "Time limit: 30 mins"]
    assert view["attempts"][0]["attempt_id"] == "555"
    assert view["attempts"][0]["review_url"] == f"{BASE}/mod/quiz/review.php?attempt=555"
    assert view["overall_feedback"] == "Well done!"

    review_html = """
    <div role="main">
      <h1>Midterm Practice Quiz</h1>
      <table class="quizreviewsummary">
        <tr><th>State</th><td>Finished</td></tr>
        <tr><th>Grade</th><td>80.00 out of 100.00</td></tr>
      </table>
      <div class="que multichoice deferredfeedback correct">
        <div class="info"><span class="no">Question <span class="qno">1</span></span><span class="state">Correct</span><span class="grade">Mark 1.00 out of 1.00</span></div>
        <div class="qtext"><p>Pick the prime number.</p><img src="/pluginfile.php/7/q1.png"></div>
        <div class="answer">
          <div class="r0"><input type="radio" checked="checked"><label>a. 2</label></div>
          <div class="r1"><input type="radio"><label>b. 4</label></div>
        </div>
        <div class="outcome"><div class="specificfeedback">Your answer is correct.</div><div class="rightanswer">The correct answer is: 2</div></div>
      </div>
      <div class="que shortanswer deferredfeedback incorrect">
        <div class="info"><span class="no">Question 2</span><span class="state">Incorrect</span><span class="grade">Mark 0.00 out of 1.00</span></div>
        <div class="qtext"><p>Capital of France?</p></div>
        <div class="answer"><input type="text" value="Lyon"></div>
        <div class="outcome"><div class="rightanswer">The correct answer is: Paris</div></div>
      </div>
    </div>
    """
    rev = parse_quiz_review_page(review_html, f"{BASE}/mod/quiz/review.php?attempt=555", BASE)
    assert rev["summary"]["State"] == "Finished"
    assert rev["question_count"] == 2
    q1, q2 = rev["questions"]
    assert q1["question_type"] == "multichoice"
    assert q1["user_answers"] == ["a. 2"]
    assert q1["file_links"] == [f"{BASE}/pluginfile.php/7/q1.png"]
    assert q2["question_type"] == "shortanswer"
    assert q2["user_answers"] == ["Lyon"]
    assert "Paris" in q2["right_answer"]
