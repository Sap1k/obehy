"""What the Android app tells those with an old build when it starts
(`src/obehy/data/api/app-notices-v1.toml`). Nothing here needs the database, so it is answered
even while no release is loaded.
"""

from __future__ import annotations

import tomllib
from functools import cache
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from obehy.api import schema

NOTICES = Path(__file__).resolve().parents[1] / "data" / "api" / "app-notices-v1.toml"

router = APIRouter(prefix="/app", tags=["app"])

Text = Annotated[str, Field(min_length=1)]
Operation = Annotated[str, Field(pattern=r"^(GET|POST) /\S+$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Words(_Strict):
    cs: Text
    en: Text

    def label(self) -> schema.Label:
        return schema.Label(cs=self.cs, en=self.en)


class Notice(_Strict):
    id: Text
    builds_to: int = Field(ge=1)
    # Operations as in the OpenAPI document, without `/api/v1`: "GET /vehicles/{vehicle_id}".
    broken: tuple[Operation, ...] = ()
    title: Words
    text: Words


class Notices(_Strict):
    notice: tuple[Notice, ...]

    @model_validator(mode="after")
    def _ids_differ(self) -> Notices:
        ids = [n.id for n in self.notice]
        if len(set(ids)) != len(ids):
            raise ValueError("two notices have the same id")
        return self

    def covering(self, build: int) -> list[Notice]:
        """The notices for `build`, the newest first."""

        return [n for n in reversed(self.notice) if build <= n.builds_to]


def parse_notices(text: str) -> Notices:
    return Notices.model_validate(tomllib.loads(text))


@cache
def load_notices() -> Notices:
    return parse_notices(NOTICES.read_text(encoding="utf-8"))


@router.get(
    "/notice",
    response_model=schema.AppNoticeAnswer,
    summary="What the app tells those with an old build when it starts",
)
def notice(
    response: Response,
    build: Annotated[int, Query(ge=1, description="The app's build number (versionCode)")],
) -> schema.AppNoticeAnswer:
    response.headers["Cache-Control"] = "no-store"
    found = load_notices().covering(build)
    if not found:
        return schema.AppNoticeAnswer(notice=None)
    newest = found[0]
    return schema.AppNoticeAnswer(
        notice=schema.AppNotice(id=newest.id, title=newest.title.label(), text=newest.text.label())
    )
