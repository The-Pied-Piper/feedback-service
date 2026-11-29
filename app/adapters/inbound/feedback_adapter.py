"""Inbound request adapter for the ``Feedback`` tag.

Translates wire DTOs (generated Pydantic models) into the domain's four feedback types, calls the
driving port and maps the id back onto the response. The hidden trap field is passed on as a
flag; nothing here judges the message. This file is yours: `service-gen sync` never overwrites it.
"""

from __future__ import annotations

from app.application.ports.feedback_port import ReceiveFeedbackPort
from app.domain.feedback import (
    BugReport,
    ContentRequest,
    GeneralMessage,
    ImprovementRequest,
)
from app.generated.models import (
    BugReportRequest,
    FeedbackReceipt,
    GeneralMessageRequest,
)
from app.generated.models import ContentRequest as ContentRequestBody
from app.generated.models import ImprovementRequest as ImprovementRequestBody


class FeedbackRequestAdapter:
    def __init__(self, service: ReceiveFeedbackPort) -> None:
        self._service = service

    async def create_bug_report(self, body: BugReportRequest) -> FeedbackReceipt:
        feedback = BugReport(message=body.message, page_address=body.page_address, email=body.email)
        return await self._receive(feedback, body.website)

    async def create_improvement_request(self, body: ImprovementRequestBody) -> FeedbackReceipt:
        feedback = ImprovementRequest(message=body.message, benefit=body.benefit, email=body.email)
        return await self._receive(feedback, body.website)

    async def create_content_request(self, body: ContentRequestBody) -> FeedbackReceipt:
        feedback = ContentRequest(
            message=body.message,
            email=body.email,
            organisation=body.organisation,
            where_it_appears=body.where_it_appears,
        )
        return await self._receive(feedback, body.website)

    async def create_general_message(self, body: GeneralMessageRequest) -> FeedbackReceipt:
        return await self._receive(
            GeneralMessage(message=body.message, email=body.email), body.website
        )

    async def _receive(
        self,
        feedback: BugReport | ImprovementRequest | ContentRequest | GeneralMessage,
        trap: str | None,
    ) -> FeedbackReceipt:
        id_ = await self._service.receive(feedback, trap_filled=bool(trap))
        return FeedbackReceipt(id=id_)
