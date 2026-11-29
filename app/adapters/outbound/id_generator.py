"""Random ids."""

from __future__ import annotations

from uuid import UUID, uuid4


class UuidGenerator:
    def new_id(self) -> UUID:
        return uuid4()
