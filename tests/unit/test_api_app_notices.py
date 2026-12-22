"""The messages for old builds of the app (`obehy.api.app_notices`)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from obehy.api import app_notices
from obehy.api.app_notices import NOTICES, Notices, parse_notices


def _entry(id: str, builds_to: int, more: str = "") -> str:
    return (
        f'[[notice]]\nid = "{id}"\nbuilds_to = {builds_to}\n{more}\n'
        'title = { cs = "Čas přestoupit", en = "Time to change" }\n'
        f'text = {{ cs = "{id} cs", en = "{id} en" }}\n'
    )


# The router alone: no database, and none needed.
def _ask(monkeypatch: pytest.MonkeyPatch, notices: Notices, build: object) -> tuple[int, object]:
    monkeypatch.setattr(app_notices, "load_notices", lambda: notices)
    app = FastAPI()
    app.include_router(app_notices.router)
    answer = TestClient(app).get("/app/notice", params={"build": str(build)})
    if answer.status_code == 200:
        assert answer.headers["cache-control"] == "no-store"
    return answer.status_code, answer.json()


def test_the_newest_notice_covering_a_build_is_told(monkeypatch: pytest.MonkeyPatch) -> None:
    notices = parse_notices(_entry("old", 12) + _entry("new", 9))
    title = {"cs": "Čas přestoupit", "en": "Time to change"}
    assert _ask(monkeypatch, notices, 9) == (
        200,
        {"notice": {"id": "new", "title": title, "text": {"cs": "new cs", "en": "new en"}}},
    )
    assert _ask(monkeypatch, notices, 12) == (
        200,
        {"notice": {"id": "old", "title": title, "text": {"cs": "old cs", "en": "old en"}}},
    )
    assert _ask(monkeypatch, notices, 13) == (200, {"notice": None})
    assert _ask(monkeypatch, notices, 0)[0] == 422


@pytest.mark.parametrize(
    "text",
    [
        _entry("a", 1) + _entry("a", 2),
        _entry("a", 1, 'broken = ["vehicles"]'),
        _entry("a", 1, 'until = "2027-01-01"'),
        _entry("a", 0),
        '[[notice]]\nid = "a"\nbuilds_to = 1\ntitle = { cs = "x" }\ntext = { cs = "x", en = "x" }',
    ],
)
def test_a_bad_file_is_refused(text: str) -> None:
    with pytest.raises(ValueError):
        parse_notices(text)


def test_our_file_reads() -> None:
    parse_notices(NOTICES.read_text(encoding="utf-8"))
