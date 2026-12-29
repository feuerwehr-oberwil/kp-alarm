"""Every setting of the server. From the environment only; a wrong value stops the start."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    #: `postgres://` and `postgresql://` are taken too: hosts hand out these forms
    database_url: str
    #: signs the invitations. Another one ends every link that is on its way
    secret_key: str = Field(min_length=32)
    #: the address people open, for links and cookies
    public_url: str = ""
    #: the built web part; unset = API only
    web_dir: Path | None = None

    @field_validator("database_url")
    @classmethod
    def _async_driver(cls, url: str) -> str:
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+asyncpg://" + url.removeprefix(prefix)
        return url

    @field_validator("public_url")
    @classmethod
    def _no_slash(cls, url: str) -> str:
        if url and not url.startswith(("https://", "http://localhost", "http://127.0.0.1")):
            raise ValueError("must start with https://")
        return url.rstrip("/")


settings = Settings()
