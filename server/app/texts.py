"""Characters that Postgres does not take. They come from a badly decoded message of a pager or a phone, and an
alarm must not fail for them."""

import re
from typing import Any

from pydantic import AfterValidator, BaseModel, model_validator

#: NUL, and half of a pair of surrogates
_BAD = re.compile("[\x00\ud800-\udfff]")


def clean(value: Any) -> Any:
    """The same JSON without them, in every text of it."""
    if isinstance(value, str):
        return _BAD.sub("", value)
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    return value


class CleanModel(BaseModel):
    """A body with texts that are stored. Cleaned before anything else looks at it."""

    @model_validator(mode="before")
    @classmethod
    def _clean(cls, body: Any) -> Any:
        return clean(body)


def titled(generic: str) -> AfterValidator:
    """A title that is empty, also because nothing of it was left, is no reason to send nothing."""
    return AfterValidator(lambda title: title.strip() or generic)
