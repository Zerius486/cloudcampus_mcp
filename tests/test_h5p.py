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
