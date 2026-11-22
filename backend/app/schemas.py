"""Shared Pydantic base classes."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class CamelModel(BaseModel):
    """Model that is snake_case in Python and camelCase in JSON.

    Fields can be populated by either name, so the same model validates data
    coming from the database (snake_case) and from API clients (camelCase).
    """

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        from_attributes=True,
    )
