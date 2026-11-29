"""The four endpoints through the real spec and handlers, with the store replaced by a fake."""

import json
from collections.abc import Iterator
from datetime import datetime
from typing import Any
from uuid import UUID

import pytest
from starlette.testclient import TestClient

import app.main as main
from app.adapters.inbound.feedback_adapter import FeedbackRequestAdapter
from app.adapters.inbound.status_adapter import StatusRequestAdapter
from app.adapters.outbound.id_generator import UuidGenerator
from app.application.services.feedback_service import ReceiveFeedback
from app.application.services.status_service import StatusService
from app.domain.feedback import ReceivedFeedback
from app.generated.handlers import Adapters
from app.settings import Settings
from app.wiring import Wiring

BASE = "/feedback/api/v1"
LIMIT = 3


class MemoryWriter:
    def __init__(self) -> None:
        self.saved: list[ReceivedFeedback] = []

    async def save(self, received: ReceivedFeedback) -> None:
        self.saved.append(received)

    async def count_since(self, since: datetime) -> int:
        return sum(1 for received in self.saved if received.received_at >= since)


@pytest.fixture
def writer() -> MemoryWriter:
    return MemoryWriter()


@pytest.fixture
def client(writer: MemoryWriter, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    def build_adapters(settings: Settings, wiring: Wiring) -> Adapters:
        receive = ReceiveFeedback(writer, UuidGenerator(), wiring.clock, hourly_limit=LIMIT)
        return Adapters(
            feedback=FeedbackRequestAdapter(receive),
            status=StatusRequestAdapter(StatusService([])),
        )

    monkeypatch.setattr(main, "build_adapters", build_adapters)
    with main.create_app(Settings()).test_client() as test_client:
        yield test_client


def post(client: TestClient, path: str, body: dict[str, Any]) -> Any:
    return client.post(f"{BASE}{path}", json=body)


def violation_fields(response: Any) -> list[str]:
    details = response.json()["error"]["details"]
    return [v["field"] for d in details for v in d["fieldViolations"]]


KINDS = [
    ("/bug-reports", {"message": "The rate looks wrong", "page_address": "/ontario/"}),
    ("/improvement-requests", {"message": "Please add Yukon", "benefit": "More people"}),
    ("/content-requests", {"message": "May we quote you?", "email": "a@b.ca"}),
    ("/general-messages", {"message": "Hello there"}),
]


@pytest.mark.parametrize(("path", "body"), KINDS)
def test_each_kind_answers_201_with_only_an_id(
    client: TestClient, writer: MemoryWriter, path: str, body: dict[str, Any]
) -> None:
    response = post(client, path, body)

    assert response.status_code == 201
    assert list(response.json()) == ["id"]
    assert writer.saved[0].id == UUID(response.json()["id"])
    assert response.text.count(body["message"]) == 0


def test_the_spec_is_served_under_the_feedback_base_path(client: TestClient) -> None:
    assert client.get(f"{BASE}/openapi.json").status_code == 200
    assert client.get(f"{BASE}/status/livez").status_code == 200


@pytest.mark.parametrize(("path", "body"), KINDS)
def test_a_filled_trap_looks_like_success_and_stores_nothing(
    client: TestClient, writer: MemoryWriter, path: str, body: dict[str, Any]
) -> None:
    response = post(client, path, {**body, "website": "http://spam.example"})

    assert response.status_code == 201
    assert list(response.json()) == ["id"]
    assert writer.saved == []


@pytest.mark.parametrize("path", [path for path, _ in KINDS])
def test_a_message_is_required_and_the_error_names_it(client: TestClient, path: str) -> None:
    body = {"email": "a@b.ca"}
    response = post(client, path, body)

    assert response.status_code == 400
    assert response.json()["error"]["status"] == "INVALID_ARGUMENT"
    assert violation_fields(response) == ["message"]


def test_a_content_request_without_an_email_is_a_400_naming_email(client: TestClient) -> None:
    response = post(client, "/content-requests", {"message": "May we?"})

    assert response.status_code == 400
    assert violation_fields(response) == ["email"]


@pytest.mark.parametrize(("path", "body"), KINDS)
def test_a_field_the_spec_does_not_have_is_a_400(
    client: TestClient, path: str, body: dict[str, Any]
) -> None:
    response = post(client, path, {**body, "admin": True})

    assert response.status_code == 400
    assert violation_fields(response) == ["admin"]


def test_a_field_over_its_limit_is_a_400_naming_the_field(client: TestClient) -> None:
    response = post(client, "/general-messages", {"message": "x" * 4001})

    assert response.status_code == 400
    assert violation_fields(response) == ["message"]


def test_the_body_must_be_json(client: TestClient) -> None:
    response = client.post(
        f"{BASE}/general-messages", content="message=hi", headers={"Content-Type": "text/plain"}
    )

    assert response.status_code == 415
    assert response.json()["error"]["code"] == 415


def test_a_body_that_is_not_json_text_is_a_400(client: TestClient) -> None:
    response = client.post(
        f"{BASE}/general-messages", content="{nope", headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 400
    assert response.json()["error"]["status"] == "INVALID_ARGUMENT"


def test_a_message_the_rules_refuse_is_a_422_with_the_field_and_a_reason(
    client: TestClient, writer: MemoryWriter
) -> None:
    response = post(
        client, "/general-messages", {"message": "see http://a.b http://c.d http://e.f"}
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == 422
    assert error["message"] == "Please remove the links and try again."
    assert error["details"][0]["@type"] == "type.googleapis.com/google.rpc.BadRequest"
    assert error["details"][0]["fieldViolations"] == [
        {"field": "message", "description": "Please remove the links and try again."}
    ]
    assert writer.saved == []


def test_an_email_that_is_not_an_address_is_a_422_naming_email(client: TestClient) -> None:
    response = post(client, "/general-messages", {"message": "Hi there", "email": "nope"})

    assert response.status_code == 422
    assert violation_fields(response) == ["email"]


def test_a_control_character_is_a_422(client: TestClient) -> None:
    response = post(client, "/general-messages", {"message": "Hi\x00there"})

    assert response.status_code == 422
    assert violation_fields(response) == ["message"]


def test_line_breaks_are_kept(client: TestClient, writer: MemoryWriter) -> None:
    response = post(client, "/general-messages", {"message": "Line one\nLine two"})

    assert response.status_code == 201
    assert writer.saved[0].feedback.message == "Line one\nLine two"


def test_the_cap_answers_429_across_all_kinds(client: TestClient, writer: MemoryWriter) -> None:
    for path, body in KINDS[:LIMIT]:
        assert post(client, path, body).status_code == 201

    response = post(client, *KINDS[3])

    assert response.status_code == 429
    assert response.json()["error"]["status"] == "RESOURCE_EXHAUSTED"
    assert len(writer.saved) == LIMIT


def test_the_trap_still_looks_like_success_when_the_cap_is_reached(
    client: TestClient, writer: MemoryWriter
) -> None:
    for path, body in KINDS[:LIMIT]:
        post(client, path, body)

    response = post(client, "/general-messages", {"message": "Hi", "website": "x"})

    assert response.status_code == 201


def test_what_was_sent_is_never_logged(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "my-secret-sentence-about-my-salary"
    with caplog.at_level("DEBUG"):
        post(client, "/general-messages", {"message": secret, "email": "private@example.ca"})
        post(client, "/general-messages", {"message": secret * 200})
        post(client, "/general-messages", {"message": secret, "extra": 1})

    logged = json.dumps([record.getMessage() for record in caplog.records])
    assert "my-secret-sentence" not in logged
    assert "private@example.ca" not in logged


def test_a_refusal_never_repeats_what_was_sent(client: TestClient) -> None:
    secret = "my-secret-sentence-about-my-salary"
    for body in ({"message": secret * 200}, {"message": secret, "extra": secret}):
        response = post(client, "/general-messages", body)

        assert response.status_code == 400
        assert secret not in response.text
    assert (
        post(client, "/general-messages", {"message": secret, "extra": 1}).json()["error"][
            "message"
        ]
        == "extra is not a field of this form."
    )
