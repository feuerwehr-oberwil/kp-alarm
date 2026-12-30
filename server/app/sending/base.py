"""The base of all tables. It stands here so that sending needs nothing else of the server."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass
