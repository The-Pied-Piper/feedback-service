"""Inbound request adapter for the ``Widgets`` tag.

Translates wire DTOs (generated Pydantic models) into domain objects, calls the
application port, and maps the result back onto a response DTO. This file is
yours: `service-gen sync` never overwrites it.
"""

from __future__ import annotations

from uuid import UUID

from app.application.ports.widgets_port import WidgetsPort
from app.generated.models import CreateWidgetRequest, Widget, WidgetPage


class WidgetsRequestAdapter:
    def __init__(self, service: WidgetsPort) -> None:
        self._service = service

    async def list_widgets(
        self,
        page_size: int | None = None,
        page_token: str | None = None,
    ) -> WidgetPage:
        limit = 20 if page_size is None or page_size < 1 else min(page_size, 100)
        # TODO: decode page_token into the cursor the application understands
        # (None for the first page) and reject one you did not issue.
        # Drop the cursor if the list is always one page.
        cursor = page_token
        result = await self._service.list_widgets(
            limit=limit,
            cursor=cursor,
        )
        # TODO: encode the application's next cursor into the response's next page token.
        # TODO: nested properties must already be DTO-shaped; convert them.
        return WidgetPage(
            items=result.items,
            # next_page_token is optional: map it to send it, leave it out to omit it.
        )

    async def create_widget(
        self,
        body: CreateWidgetRequest,
    ) -> Widget:
        result = await self._service.create_widget(
            name=body.name,
            weight_grams=body.weight_grams,
        )
        return Widget(
            id=result.id,
            name=result.name,
            weight_grams=result.weight_grams,
        )

    async def get_widget(
        self,
        widget_id: UUID,
    ) -> Widget:
        result = await self._service.get_widget(
            widget_id=widget_id,
        )
        return Widget(
            id=result.id,
            name=result.name,
            weight_grams=result.weight_grams,
        )

    async def delete_widget(
        self,
        widget_id: UUID,
    ) -> None:
        await self._service.delete_widget(
            widget_id=widget_id,
        )
