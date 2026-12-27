"""作品档案、平台链接与本机游戏记录。"""

import re
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator

GAME_KEY = r"^[a-z]{2,18}-[a-zA-Z0-9_-]{1,72}$"


def web_address(value: str) -> str:
    """原站操作只允许普通网页，避免把站外指令传入系统。"""
    try:
        parts = urlsplit(value)
        if (parts.scheme == "https" and parts.hostname and not parts.username and not parts.password
                and not re.search(r"[\x00-\x20\\]", value)):
            return value
    except ValueError:
        pass
    return ""


class GameLink(BaseModel):
    source: str
    label: str
    kind: str = "本体"
    action: Literal["page", "direct", "resolve"] = "page"
    url: str = ""
    resource_id: str = ""
    platform: str = ""
    language: str = ""
    size: str = ""
    count: int | None = Field(default=None, gt=0)

    _check_url = field_validator("url")(web_address)


class Game(BaseModel):
    key: str = Field(pattern=GAME_KEY)
    title: str = Field(min_length=1, max_length=500)
    original: str = ""
    cover: str = ""
    banner: str = ""
    intro: str = ""
    date: str = ""
    company: str = ""
    tags: list[str] = Field(default_factory=list)
    platforms: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    ratings: dict[str, float] = Field(default_factory=dict)
    minutes: int | None = None
    adult: bool = False
    free: bool = False
    refs: dict[str, str] = Field(default_factory=dict)
    links: list[GameLink] = Field(default_factory=list)
    related: list[str] = Field(default_factory=list)

    _check_cover = field_validator("cover", "banner")(web_address)


class GamePage(BaseModel):
    items: list[Game] = Field(default_factory=list)
    next_cursor: str = ""
    links: list[GameLink] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)


class GameArchive(BaseModel):
    folder: str
    kind: str
    method: Literal["网盘", "直链", "授权取链"]
    provider: str


class GameRecord(BaseModel):
    game: Game
    favorite: bool = False
    executable: str = ""
    seconds: int = 0
    folder: str = ""
    running: bool = False
    has_password: bool = False
    note: str = ""
    archives: list[GameArchive] = Field(default_factory=list)
