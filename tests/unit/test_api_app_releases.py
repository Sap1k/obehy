"""The check of the API against the released versions of the app (`obehy.api.app_releases`)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from obehy.api import app_releases
from obehy.api.app_notices import Notice, Notices, Words, load_notices
from obehy.api.app_releases import Contract, add_release, problems, released
from obehy.api.commands import openapi_document

NONE = Notices(notice=())


def _field(type: Any, *, optional: bool = False, nullable: bool = False) -> dict[str, Any]:
    return {"type": type, "optional": optional, "nullable": nullable}


CONTRACT: dict[str, Any] = {
    "build": 3,
    "version": "0.3.0",
    "requests": [
        {"method": "GET", "path": "/things", "query": {"q": "a"}, "answer": {"object": "Things"}},
        {"method": "GET", "path": "/things/a%25b", "query": {}, "answer": {"object": "Thing"}},
        {
            "method": "POST",
            "path": "/things/match",
            "query": {},
            "body": {"id": "a"},
            "answer": {"object": "Thing"},
        },
    ],
    "types": {
        "Things": {"things": _field({"list": {"type": {"object": "Thing"}, "nullable": False}})},
        "Thing": {
            "id": _field("string"),
            "size": _field("number", optional=True, nullable=True),
            "state": _field({"enum": ["on", "off"]}),
            "names": _field({"map": {"type": "string", "nullable": False}}, optional=True),
            "part": _field({"object": "Thing"}, optional=True, nullable=True),
            "at": _field({"list": {"type": "number", "nullable": False}}, optional=True),
        },
    },
}


def _answer(name: str) -> dict[str, Any]:
    schema = {"$ref": f"#/components/schemas/{name}"}
    return {"200": {"content": {"application/json": {"schema": schema}}}, "422": {}}


def _document() -> dict[str, Any]:
    match_body = {"properties": {"id": {"type": "string"}}, "required": ["id"], "type": "object"}
    return {
        "paths": {
            "/api/v1/things": {
                "get": {
                    "parameters": [{"name": "q", "in": "query", "required": True}],
                    "responses": _answer("ThingList"),
                }
            },
            "/api/v1/things/{id}": {
                "get": {
                    "parameters": [{"name": "id", "in": "path", "required": True}],
                    "responses": _answer("Thing"),
                }
            },
            "/api/v1/things/match": {
                "post": {
                    "requestBody": {"content": {"application/json": {"schema": match_body}}},
                    "responses": _answer("Thing"),
                }
            },
        },
        "components": {
            "schemas": {
                "ThingList": {
                    "type": "object",
                    "properties": {
                        "things": {"type": "array", "items": {"$ref": "#/components/schemas/Thing"}}
                    },
                    "required": ["things"],
                },
                "Thing": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "size": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
                        "state": {"type": "string", "enum": ["on", "off"]},
                        "names": {"type": "object", "additionalProperties": {"type": "string"}},
                        "at": {
                            "type": "array",
                            "prefixItems": [{"type": "number"}, {"type": "integer"}],
                        },
                        "part": {
                            "anyOf": [{"$ref": "#/components/schemas/Thing"}, {"type": "null"}]
                        },
                    },
                    "required": ["id", "state"],
                },
            }
        },
    }


def _found(document: dict[str, Any], notices: Notices = NONE) -> list[str]:
    return problems(Contract.model_validate(CONTRACT), document, notices)


def _notice(builds_to: int, *broken: str) -> Notices:
    words = Words(cs="x", en="x")
    return Notices(
        notice=(Notice(id="a", builds_to=builds_to, broken=broken, title=words, text=words),)
    )


def test_an_api_that_only_grows_is_fine() -> None:
    document = _document()
    assert _found(document) == []
    schemas = document["components"]["schemas"]
    schemas["Thing"]["properties"]["new"] = {"type": "string"}
    schemas["Thing"]["required"].append("new")
    document["paths"]["/api/v1/things"]["get"]["parameters"].append({"name": "n", "in": "query"})
    document["paths"]["/api/v1/more"] = {"get": {"responses": _answer("Thing")}}
    assert _found(document) == []


@pytest.mark.parametrize(
    ("field", "change", "problem"),
    [
        ("id", None, "id is gone"),
        ("size", None, "size is gone"),
        ("id", {"type": "integer"}, "id is now integer, not string"),
        ("id", {"anyOf": [{"type": "string"}, {"type": "null"}]}, "id may now be null"),
        ("size", {"type": "string"}, "size is now string, not number"),
        ("state", {"type": "string", "enum": ["on", "off", "idle"]}, "state may now be idle"),
        ("state", {"type": "string"}, "state may now be anything"),
        (
            "at",
            {"type": "array", "prefixItems": [{"type": "string"}]},
            "at[] is now string, not number",
        ),
        ("names", {"type": "array", "items": {"type": "string"}}, "names{} is now array"),
        ("names", {"type": "object", "additionalProperties": True}, "names{} is now object"),
    ],
)
def test_a_changed_field_is_found(field: str, change: Any, problem: str) -> None:
    document = _document()
    properties = document["components"]["schemas"]["Thing"]["properties"]
    if change is None:
        del properties[field]
    else:
        properties[field] = change
    found = _found(document)
    assert f"GET /things: answer.things[].{problem}" in found
    assert f"GET /things/a%25b: answer.{problem}" in found


def test_a_field_that_may_be_missing_and_changed_requests_are_found() -> None:
    document = _document()
    document["components"]["schemas"]["Thing"]["required"].remove("id")
    assert "GET /things/a%25b: answer.id may now be missing" in _found(document)

    document = _document()
    document["paths"]["/api/v1/things"]["get"]["parameters"] = [
        {"name": "query", "in": "query", "required": True}
    ]
    body = document["paths"]["/api/v1/things/match"]["post"]["requestBody"]["content"]
    body["application/json"]["schema"]["required"].append("date")
    assert _found(document) == [
        "GET /things: parameter q is gone",
        "GET /things: parameter query is now required",
        "POST /things/match: body field date is now required",
    ]

    document = _document()
    del document["paths"]["/api/v1/things"]
    assert _found(document) == ["GET /things: there is no such operation"]


def test_a_notice_lets_through_what_it_names_in_the_builds_it_covers_and_nothing_else() -> None:
    document = _document()
    del document["paths"]["/api/v1/things/{id}"]
    gone = "GET /things/a%25b: there is no such operation"
    assert _found(document) == [gone]
    assert _found(document, _notice(3, "GET /things/{id}")) == []
    assert _found(document, _notice(2, "GET /things/{id}")) == [gone]
    # A warning breaks nothing yet, and another operation broken is still found.
    assert _found(document, _notice(3)) == [gone]
    del document["paths"]["/api/v1/things"]
    assert _found(document, _notice(3, "GET /things/{id}")) == [
        "GET /things: there is no such operation"
    ]


def test_a_release_is_added_once_and_only_if_the_api_serves_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(app_releases, "RELEASES", tmp_path / "app-releases")
    text = json.dumps(CONTRACT)
    broken = _document()
    del broken["paths"]["/api/v1/things"]
    assert add_release(text, broken)[1] != []
    assert released() == []
    assert add_release(text, _document())[1] == []
    assert add_release(text, _document())[1] == []
    assert [c.build for c in released()] == [3]
    other = copy.deepcopy(CONTRACT)
    other["version"] = "0.3.1"
    assert "raise versionCode" in add_release(json.dumps(other), _document())[1][0]


def test_the_api_still_serves_every_released_version_of_the_app() -> None:
    """Failing here, a change would break the app on someone's phone. Keep the old field or
    operation next to the new one, or tell those builds: a notice in app-notices-v1.toml."""

    document = json.loads(openapi_document())
    found = [
        f"{contract.version} (build {contract.build}): {problem}"
        for contract in released()
        for problem in problems(contract, document, load_notices())
    ]
    assert not found, "\n".join(found)
