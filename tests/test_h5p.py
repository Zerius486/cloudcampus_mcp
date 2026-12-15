import io
import json
import zipfile

import pytest

from cloudcampus_mcp.errors import CloudcampusError
from cloudcampus_mcp.h5p import parse_h5p_package


def _make_h5p_bytes(meta: dict, content: dict, extra_files: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("h5p.json", json.dumps(meta))
        zf.writestr("content/content.json", json.dumps(content))
        for path, data in (extra_files or {}).items():
            zf.writestr(path, data)
    return buf.getvalue()


def test_parse_h5p_column_with_quizzes_and_media():
    meta = {"title": "Week 1 Quiz", "language": "en", "mainLibrary": "H5P.Column"}
    content = {
        "content": [
            {
                "content": {
                    "library": "H5P.AdvancedText 1.1",
                    "params": {"text": "<p>Read the passage carefully.</p>"},
                }
            },
            {
                "content": {
                    "library": "H5P.MultiChoice 1.16",
                    "params": {
                        "question": "<p>What is 2+2?</p>",
                        "answers": [
                            {"text": "3", "correct": False},
                            {"text": "4", "correct": True},
                        ],
                    },
                }
            },
            {
                "content": {
                    "library": "H5P.Blanks 1.14",
                    "params": {
                        "text": "Fill in the blanks",
                        "questions": ["The sky is *blue*."],
                    },
                }
            },
            {
                "content": {
                    "library": "H5P.TrueFalse 1.8",
                    "params": {"question": "Water boils at 100C.", "correct": "true"},
                }
            },
        ]
    }
    raw = _make_h5p_bytes(meta, content, {"content/audio/clip.mp3": b"ID3"})
    parsed = parse_h5p_package(raw)
    assert parsed["title"] == "Week 1 Quiz"
    assert parsed["media_files"] == ["content/audio/clip.mp3"]
    types = [item["type"] for item in parsed["items"]]
    assert types == ["H5P.AdvancedText", "H5P.MultiChoice", "H5P.Blanks", "H5P.TrueFalse"]
    assert parsed["items"][1]["answers"][1]["correct"] is True
    assert parsed["items"][2]["questions"] == ["The sky is *blue*."]


def test_parse_h5p_rejects_bad_zip_and_oversized():
    with pytest.raises(CloudcampusError):
        parse_h5p_package(b"not a zip")

    raw = _make_h5p_bytes(
        {"title": "Big", "mainLibrary": "H5P.AdvancedText"},
        {"text": "hello" * 100},
    )
    with pytest.raises(CloudcampusError):
        parse_h5p_package(raw, max_uncompressed_bytes=10)


def test_parse_extended_h5p_libraries():
    pres = parse_h5p_package(
        _make_h5p_bytes(
            {"title": "Slides", "mainLibrary": "H5P.CoursePresentation"},
            {
                "presentation": {
                    "slides": [
                        {
                            "keywords": [{"main": "Intro"}],
                            "elements": [
                                {
                                    "action": {
                                        "library": "H5P.AdvancedText 1.1",
                                        "params": {"text": "<p>Slide 1 body</p>"},
                                    }
                                }
                            ],
                        }
                    ]
                }
            },
        )
    )
    assert pres["items"][0]["type"] == "H5P.CoursePresentation"
    assert pres["items"][0]["slides"][0]["title"] == "Intro"
    assert pres["items"][0]["slides"][0]["items"][0]["text"] == "Slide 1 body"

    iv = parse_h5p_package(
        _make_h5p_bytes(
            {"title": "Video Quiz", "mainLibrary": "H5P.InteractiveVideo"},
            {
                "interactiveVideo": {
                    "video": {"files": [{"path": "videos/lecture.mp4"}]},
                    "assets": {
                        "interactions": [
                            {
                                "duration": {"from": 10, "to": 20},
                                "label": "Check",
                                "action": {
                                    "library": "H5P.TrueFalse 1.8",
                                    "params": {"question": "OK?", "correct": "true"},
                                },
                            }
                        ]
                    },
                }
            },
        )
    )
    assert iv["items"][0]["video_files"] == ["videos/lecture.mp4"]
    assert iv["items"][0]["interactions"][0]["items"][0]["correct"] == "true"

    drag = parse_h5p_package(
        _make_h5p_bytes(
            {"title": "Drag", "mainLibrary": "H5P.DragQuestion"},
            {
                "question": {
                    "task": {
                        "elements": [
                            {
                                "dropZones": ["0"],
                                "type": {
                                    "library": "H5P.AdvancedText 1.1",
                                    "params": {"text": "Token A"},
                                },
                            }
                        ],
                        "dropZones": [{"label": "Zone 1", "correctElements": ["0"]}],
                    }
                }
            },
        )
    )
    assert drag["items"][0]["drop_zones"][0]["label"] == "Zone 1"
    assert drag["items"][0]["elements"][0]["items"][0]["text"] == "Token A"

    cw = parse_h5p_package(
        _make_h5p_bytes(
            {"title": "CW", "mainLibrary": "H5P.Crossword"},
            {"taskDescription": "Solve it", "words": [{"clue": "Capital of China", "answer": "Beijing"}]},
        )
    )
    assert cw["items"][0]["words"][0]["answer"] == "Beijing"

    fc = parse_h5p_package(
        _make_h5p_bytes(
            {"title": "FC", "mainLibrary": "H5P.Flashcards"},
            {"description": "Vocab", "cards": [{"text": "ubiquitous", "answer": "everywhere", "image": {"path": "images/u.png"}}]},
        )
    )
    assert fc["items"][0]["cards"][0]["image_path"] == "images/u.png"

    sp = parse_h5p_package(
        _make_h5p_bytes(
            {"title": "Sort", "mainLibrary": "H5P.SortParagraphs"},
            {"taskDescription": "Order", "paragraphs": ["<p>First</p>", "<p>Second</p>"]},
        )
    )
    assert sp["items"][0]["paragraphs"] == ["First", "Second"]
