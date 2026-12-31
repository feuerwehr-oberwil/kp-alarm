"""Every setting of the server. From the environment only; a wrong value stops the start.

Lists and objects are JSON in their variable, for example
``INTAKE_KEYS={"centre": "…"}`` or ``CONSUMER_KEYS={"wall": {"key": "…", "rights": ["read"]}}``.
"""

import json
from pathlib import Path
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from . import brand
from .sending.book import BY_HAND
from .station.area import HomeArea
from .station.next_group import NextGroupRule

PushMode = Literal["off", "shadow", "live"]

#: ``read``: open alarms, counts and groups. ``names``: who answers, by name. ``dispatch``: ring by hand.
#: ``messages``: write to the crew, ask questions and read the answers. ``notices``: write only.
Right = Literal["read", "names", "dispatch", "messages", "notices"]

_LOCAL = ("http://localhost", "http://127.0.0.1")
Center = tuple[Annotated[float, Field(ge=-180, le=180)], Annotated[float, Field(ge=-90, le=90)]]
KeyName = Annotated[str, Field(pattern=r"^[a-z0-9_-]{1,32}$")]
Key = Annotated[SecretStr, Field(min_length=24)]
#: a part of an address at Microsoft
Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9!._-]+$")]


class Consumer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: Key
    rights: list[Right] = Field(min_length=1)


class BackupFolder(BaseModel):
    """A folder on SharePoint and the program that may write into it (Microsoft Entra, only this folder)."""

    model_config = ConfigDict(extra="forbid")
    #: of this server among others that use the same folder; it only removes copies with its own name
    name: str = Field(pattern=r"^[a-z0-9-]{1,32}$")
    tenant_id: Id
    client_id: Id
    client_secret: SecretStr = Field(min_length=1)
    drive_id: Id
    folder_id: Id
    #: ⚠️ the public key, ``age1…``. The private one never comes near the server
    age_recipient: str = Field(pattern=r"^age1[02-9ac-hj-np-z]{58}$")


def _https(url: str, *, local: bool = False) -> str:
    if url and not url.startswith(("https://", *(_LOCAL if local else ()))):
        raise ValueError("must start with https://")
    return url


class Settings(BaseSettings):
    # hide_input: a refused value may be a secret
    model_config = SettingsConfigDict(hide_input_in_errors=True, env_ignore_empty=True)

    #: `postgres://` and `postgresql://` are taken too: hosts hand out these forms
    database_url: str
    #: signs the invitations. Another one ends every link that is on its way
    secret_key: str = Field(min_length=32)
    #: the address people open, for links and cookies
    public_url: str = ""
    #: the built web part; unset = API only
    web_dir: Path | None = None
    #: how many reverse proxies stand in front, each adding to X-Forwarded-For (limits.py · ``client_ip``)
    trusted_forwarded_hops: int = Field(default=0, ge=0, le=5)

    # --- people in ---
    #: address (or absolute path) of the station's ``index.json``; its folder has the other files
    station_index_url: str = ""
    station_index_token: SecretStr = SecretStr("")
    station_index_minutes: int = Field(default=60, ge=1)
    #: a file that takes away more than this share waits for an admin
    station_max_lost_percent: int = Field(default=20, ge=0, le=100)
    #: an index that the publisher made longer ago than this is a fault, also when it can be read
    station_max_age_days: int = Field(default=3, ge=1)

    # --- alarm in, consumers ---
    #: name of a source → its key
    intake_keys: dict[KeyName, Key] = {}
    consumer_keys: dict[KeyName, Consumer] = {}

    # --- push out ---
    #: ``shadow`` decides and records, and sends to no phone
    push_mode: PushMode = "off"
    #: the JSON of a Google service account
    fcm_service_account: SecretStr = SecretStr("")
    #: how often an iPhone rings for one alarm while its owner does not answer (its tone ends after half a minute)
    iphone_rings: int = Field(default=1, ge=1, le=3)
    #: gets a POST with one line of German text when something is wrong with an alarm; no names
    notice_url: SecretStr = SecretStr("")
    #: less confirmed than this is wrong too
    notice_below_percent: int = Field(default=70, ge=0, le=100)

    #: True: who is new rings only once an admin switches them on. False, after the trial: they ring by themselves
    trial: bool = True

    # --- watch and backup ---
    #: Gets a GET each minute while all is well (heartbeat.py). ``live``: the sign-in at Google and
    #: the phones are ready. ``shadow``: the server records alarms; only while ``TRIAL`` is true. ``off``: never.
    #: Whoever has the address can fake it
    heartbeat_url: SecretStr = SecretStr("")
    #: where the nightly copy of the database goes (backup.py); None = there is none
    offsite_backup: BackupFolder | None = None

    # --- mail out ---
    mail_url: str = ""
    mail_key: SecretStr = SecretStr("")

    # --- the station ---
    #: its own name on the pages; unset = the name of the app
    station_name: str = Field(default=brand.NAME, max_length=100)
    #: language of the pages
    locale: str = Field(default="de-CH", pattern=r"^[a-z]{2}(-[A-Z]{2})?$")
    logo_url: str = ""
    #: where the apps are; unset = no button
    play_store_url: str = ""
    app_store_url: str = ""
    #: an app with an older build number asks its member to update; it rings all the same
    min_app_android: int | None = Field(default=None, ge=0)
    min_app_ios: int | None = Field(default=None, ge=0)
    #: colour of the pages, ``#rrggbb``; unset = the app's own
    accent: str = Field(default="", pattern=r"^(#[0-9a-fA-F]{6})?$")
    #: ``[longitude, latitude]``, where a map opens
    center: Center | None = None
    #: Name of another alarm system that the station still has: whoever orders an alarm here reads that it does not
    #: alarm with this one. Unset = no such line
    other_alarm_system: str = Field(default="", max_length=60)
    #: where «Einsatz öffnen» leads without the app
    einsatz_url: str = ""
    #: GeoJSON; None = no automatic status until the member draws an area
    home_area: HomeArea | None = None
    #: which group officers see marked as the next to call; None = no mark
    next_group: NextGroupRule | None = None
    time_zone: str = "Europe/Zurich"
    #: Sentences of the privacy page: whom to ask, and where the server stands. Unset = the page leaves them out
    privacy_contact: str = Field(default="", max_length=300)
    privacy_hosting: str = Field(default="", max_length=300)

    @field_validator("database_url")
    @classmethod
    def _async_driver(cls, url: str) -> str:
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+asyncpg://" + url.removeprefix(prefix)
        return url

    @field_validator("public_url")
    @classmethod
    def _public(cls, url: str) -> str:
        return _https(url, local=True).rstrip("/")

    @field_validator("mail_url", "einsatz_url", "logo_url", "play_store_url", "app_store_url")
    @classmethod
    def _secure(cls, url: str) -> str:
        return _https(url)

    @field_validator("heartbeat_url")
    @classmethod
    def _secret_address(cls, url: SecretStr) -> SecretStr:
        _https(url.get_secret_value())
        return url

    @field_validator("time_zone")
    @classmethod
    def _zone(cls, name: str) -> str:
        ZoneInfo(name)
        return name

    @model_validator(mode="after")
    def _together(self) -> Self:
        keys = [*self.intake_keys.values(), *(c.key for c in self.consumer_keys.values())]
        if len({k.get_secret_value() for k in keys}) < len(keys):
            raise ValueError("two sources or consumers have the same key")
        if BY_HAND in self.intake_keys:
            raise ValueError(f"no source can have the name {BY_HAND}")
        if self.push_mode == "live":
            try:
                account = json.loads(self.fcm_service_account.get_secret_value())
                assert {"client_email", "private_key", "project_id"} <= account.keys()  # noqa: S101
            except (ValueError, AttributeError, AssertionError):
                raise ValueError("PUSH_MODE=live needs the JSON of a service account in FCM_SERVICE_ACCOUNT") from None
        return self


settings = Settings()
