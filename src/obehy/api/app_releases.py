"""Whether the API still answers what released versions of the Android app ask and read.

`src/obehy/data/api/app-releases/<build>.json` is the app's own `core/network/api-contract.json`
as that build was released: its requests, and each field it reads of the answers. They are held
against the OpenAPI document (`problems`), and sent to the API by `tests/db/test_api.py`,
which finds what the document does not say, such as a lowered limit.

Adding to an answer is always fine. An operation is broken on purpose by naming it in a notice
covering the build (`app_notices.py`); the rest of what that build uses stays checked. What a
field means is not seen here: a new meaning takes a new name.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict

from obehy.api.app_notices import Notices, load_notices

RELEASES = Path(__file__).resolve().parents[1] / "data" / "api" / "app-releases"
PREFIX = "/api/v1"

Json = Mapping[str, Any]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ListOf(_Strict):
    list: Item


class MapOf(_Strict):
    map: Item


class OneOf(_Strict):
    enum: tuple[str, ...]


class ObjectOf(_Strict):
    object: str


Read = Literal["string", "integer", "number", "boolean"] | ListOf | MapOf | OneOf | ObjectOf


class Item(_Strict):
    type: Read
    nullable: bool


class FieldRead(Item):
    optional: bool


class Request(_Strict):
    method: str
    path: str  # percent-encoded, without `/api/v1`
    query: dict[str, str]
    body: dict[str, Any] | None = None
    answer: Read

    @property
    def name(self) -> str:
        return f"{self.method} {self.path}"


class Contract(_Strict):
    build: int
    version: str
    requests: tuple[Request, ...]
    types: dict[str, dict[str, FieldRead]]


def parse_contract(text: str) -> Contract:
    return Contract.model_validate_json(text)


def released() -> list[Contract]:
    """The contracts of the released builds, the oldest first."""

    contracts: list[Contract] = []
    for path in RELEASES.glob("*.json"):
        contract = parse_contract(path.read_text(encoding="utf-8"))
        if path.stem != str(contract.build):
            raise ValueError(f"{path.name} is of build {contract.build}")
        contracts.append(contract)
    return sorted(contracts, key=lambda c: c.build)


def add_release(text: str, document: Json) -> tuple[Path, list[str]]:
    """Keeps a build's contract, unless the API fails it: where, and what is wrong with it."""

    contract = parse_contract(text)
    path = RELEASES / f"{contract.build}.json"
    if path.exists() and parse_contract(path.read_text(encoding="utf-8")) != contract:
        return path, [f"build {contract.build} is kept already, and differs: raise versionCode"]
    found = problems(contract, document, load_notices())
    if not found:
        RELEASES.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return path, found


def _fits(template: str, path: str) -> bool:
    parts, given = template.split("/"), path.split("/")
    return len(parts) == len(given) and all(
        p == g or (p.startswith("{") and p.endswith("}")) for p, g in zip(parts, given, strict=True)
    )


def broken_on_purpose(contract: Contract, request: Request, notices: Notices) -> bool:
    """Whether a notice tells this build that the operation asked for is gone or changed."""

    return any(
        method == request.method and _fits(template, request.path)
        for notice in notices.covering(contract.build)
        for method, template in (operation.split(" ", 1) for operation in notice.broken)
    )


def problems(contract: Contract, document: Json, notices: Notices) -> list[str]:
    """What this build needs and the API of the OpenAPI `document` no longer gives."""

    found: list[str] = []
    check = _Check(contract, document)
    for request in contract.requests:
        if not broken_on_purpose(contract, request, notices):
            found += [f"{request.name}: {problem}" for problem in check.request(request)]
    return list(dict.fromkeys(found))


class _Check:
    def __init__(self, contract: Contract, document: Json) -> None:
        self._types = contract.types
        self._paths = cast(dict[str, dict[str, Json]], document["paths"])
        self._schemas = cast(dict[str, Json], document["components"]["schemas"])

    def _operation(self, request: Request) -> Json | None:
        fitting = [
            (path.count("{"), path)
            for path, methods in self._paths.items()
            if request.method.lower() in methods and _fits(path.removeprefix(PREFIX), request.path)
        ]
        # As the API routes: a path spelled out goes before one with a parameter there.
        return self._paths[min(fitting)[1]][request.method.lower()] if fitting else None

    def request(self, request: Request) -> Iterator[str]:
        operation = self._operation(request)
        if operation is None:
            yield "there is no such operation"
            return
        query = {p["name"]: p for p in operation.get("parameters", ()) if p["in"] == "query"}
        for name in request.query.keys() - query.keys():
            yield f"parameter {name} is gone"
        for name, parameter in query.items():
            if parameter.get("required") and name not in request.query:
                yield f"parameter {name} is now required"
        yield from self._body(request, operation)
        answers = [
            answer["content"]["application/json"]["schema"]
            for status, answer in operation["responses"].items()
            if status.startswith("2") and "application/json" in answer.get("content", {})
        ]
        if not answers:
            yield "it answers nothing"
        for schema in answers:
            yield from self._value(request.answer, schema, "answer", nullable=False, seen=set())

    def _body(self, request: Request, operation: Json) -> Iterator[str]:
        body = operation.get("requestBody")
        if body is None:
            if request.body is not None:
                yield "it takes no body any more"
            return
        sent = request.body or {}
        for schema in self._options(body["content"]["application/json"]["schema"]):
            for name in sent.keys() - schema.get("properties", {}).keys():
                yield f"body field {name} is gone"
            for name in set(schema.get("required", ())) - sent.keys():
                yield f"body field {name} is now required"

    def _options(self, schema: Json) -> list[Json]:
        """The schemas a value may be of, references followed; null is one of them."""

        if "$ref" in schema:
            return self._options(self._schemas[schema["$ref"].rsplit("/", 1)[1]])
        for union in ("anyOf", "oneOf", "allOf"):
            if union in schema:
                return [option for part in schema[union] for option in self._options(part)]
        return [schema]

    def _value(
        self, read: Read, schema: Json, at: str, *, nullable: bool, seen: set[tuple[str, str]]
    ) -> Iterator[str]:
        for option in self._options(schema):
            if option.get("type") == "null":
                if not nullable:
                    yield f"{at} may now be null"
            elif isinstance(read, ObjectOf):
                key = (read.object, json.dumps(option, sort_keys=True))
                if key not in seen:
                    seen.add(key)
                    yield from self._object(read.object, option, at, seen)
            elif isinstance(read, ListOf):
                yield from self._items(read.list, option, "array", "items", f"{at}[]", seen)
            elif isinstance(read, MapOf):
                yield from self._items(
                    read.map, option, "object", "additionalProperties", f"{at}{{}}", seen
                )
            elif isinstance(read, OneOf):
                values = option.get("enum", [option["const"]] if "const" in option else None)
                if values is None:
                    yield f"{at} may now be anything"
                elif more := sorted(set(map(str, values)) - set(read.enum)):
                    yield f"{at} may now be {', '.join(more)}"
            else:
                given = option.get("type", "anything")
                if given != read and not (read == "number" and given == "integer"):
                    yield f"{at} is now {given}, not {read}"

    def _items(
        self, read: Item, schema: Json, kind: str, within: str, at: str, seen: set[tuple[str, str]]
    ) -> Iterator[str]:
        # A fixed tuple says what each of its places holds.
        held = schema.get("prefixItems") or [schema.get(within)]
        if schema.get("type") != kind or not all(isinstance(h, dict) for h in held):
            yield f"{at} is now {schema.get('type', 'anything')}"
            return
        for one in cast(list[Json], held):
            yield from self._value(read.type, one, at, nullable=read.nullable, seen=seen)

    def _object(
        self, name: str, schema: Json, at: str, seen: set[tuple[str, str]]
    ) -> Iterator[str]:
        if schema.get("type") != "object":
            yield f"{at} is now {schema.get('type', 'anything')}, not an object"
            return
        given, required = schema.get("properties", {}), schema.get("required", ())
        for field, read in self._types[name].items():
            where = f"{at}.{field}"
            if field not in given:
                yield f"{where} is gone"
                continue
            if not read.optional and field not in required:
                yield f"{where} may now be missing"
            yield from self._value(
                read.type, given[field], where, nullable=read.nullable, seen=seen
            )
