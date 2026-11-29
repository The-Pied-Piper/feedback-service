"""New ids, so the application never makes one itself and a test can set them."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID


class IdGenerator(Protocol):
    def new_id(self) -> UUID:
        """An id nobody has used."""
        ...
