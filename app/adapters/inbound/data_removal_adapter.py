"""Inbound request adapter for the ``DataRemoval`` tag.

Translates the wire DTO into the domain's removal request, calls the driving port and answers
"done". The hidden trap field is passed on as a flag. Nothing here logs or keeps the address.
This file is yours: `service-gen sync` never overwrites it.
"""

from __future__ import annotations

from app.application.ports.data_removal_port import RemoveFeedbackByEmailPort
from app.domain.feedback import DataRemovalRequest
from app.generated.models import DataRemovalInput, DataRemovalReceipt, Status


class DataRemovalRequestAdapter:
    def __init__(self, service: RemoveFeedbackByEmailPort) -> None:
        self._service = service

    async def create_data_removal_request(
        self,
        body: DataRemovalInput,
    ) -> DataRemovalReceipt:
        await self._service.remove(
            DataRemovalRequest(email=body.email), trap_filled=bool(body.website)
        )
        return DataRemovalReceipt(status=Status.done)
