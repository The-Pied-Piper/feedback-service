"""Every refused request writes one warning record; an accepted one writes none."""

import json
import logging
from collections.abc import Iterator
from typing import Any

import pytest
from starlette.testclient import TestClient

import app.main as main
from app.adapters.inbound.data_removal_adapter import DataRemovalRequestAdapter
from app.adapters.inbound.feedback_adapter import FeedbackRequestAdapter
from app.adapters.inbound.refusal_log import MAX_INPUT, Refused, log_refusal
from app.adapters.inbound.status_adapter import StatusRequestAdapter
from app.adapters.outbound.id_generator import UuidGenerator
from app.application.services.data_removal_service import RemoveFeedbackByEmail
from app.application.services.feedback_service import ReceiveFeedback
from app.application.services.status_service import StatusService
from app.generated.handlers import Adapters
from app.settings import Settings
from app.wiring import Wiring
from tests.test_feedback_http import KINDS, MemoryWriter, post

BASE = "/feedback/v1"
LIMIT = 10


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    writer = MemoryWriter()

    def build_adapters(settings: Settings, wiring: Wiring) -> Adapters:
        receive = ReceiveFeedback(writer, UuidGenerator(), wiring.clock, hourly_limit=LIMIT)
        remove = RemoveFeedbackByEmail(wiring.feedback, writer, wiring.clock, hourly_limit=LIMIT)
        return Adapters(
            data_removal=DataRemovalRequestAdapter(remove),
            feedback=FeedbackRequestAdapter(receive),
            status=StatusRequestAdapter(StatusService([])),
        )

    monkeypatch.setattr(main, "build_adapters", build_adapters)
    with main.create_app(Settings()).test_client() as test_client:
        yield test_client


def records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "app.refusals"]


def record(caplog: pytest.LogCaptureFixture) -> dict[str, Any]:
    (found,) = records(caplog)
    assert found.levelno == logging.WARNING
    assert "\n" not in found.getMessage()
    payload: dict[str, Any] = json.loads(found.getMessage().removeprefix("Refused request "))
    return payload


def test_a_valid_message_of_each_kind_logs_nothing(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        for path, body in KINDS:
            assert post(client, path, body).status_code == 201

    assert records(caplog) == []
    assert "rate looks wrong" not in caplog.text


def test_a_rule_refusal_logs_status_type_field_reason_and_the_input(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        response = post(client, "/general-messages", {"message": "Hello\x00there"})

    assert response.status_code == 422
    assert record(caplog) == {
        "status": 422,
        "type": "/problems/invalid-argument",
        "path": f"{BASE}/general-messages",
        "violations": [
            {
                "field": "message",
                "reason": "Please remove the special characters from your message.",
                "input": "Hello\x00there",
            }
        ],
    }
    assert "\x00" not in caplog.text


def test_a_spec_refusal_logs_the_field_and_the_cut_input(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        response = post(client, "/general-messages", {"message": "x" * 4001})

    assert response.status_code == 400
    entry = record(caplog)["violations"][0]
    assert entry["field"] == "message"
    assert entry["reason"] == "This is too long."
    assert entry["input"] == ("'" + "x" * MAX_INPUT)[:MAX_INPUT]
    assert "x" * (MAX_INPUT + 2) not in caplog.text


@pytest.mark.parametrize(
    ("body", "field", "reason"),
    [
        ({}, "message", "This is required."),
        ({"message": "Hi", "admin": "<script>"}, "admin", "Not a field of this form."),
    ],
)
def test_a_missing_or_unknown_field_logs_its_name(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
    body: dict[str, Any],
    field: str,
    reason: str,
) -> None:
    with caplog.at_level(logging.DEBUG):
        assert post(client, "/general-messages", body).status_code == 400

    assert record(caplog)["violations"] == [{"field": field, "reason": reason}]


def test_a_wrong_content_type_is_a_415_record(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        response = client.post(
            f"{BASE}/general-messages", content="message=Hi", headers={"content-type": "text/plain"}
        )

    assert response.status_code == 415
    assert record(caplog)["status"] == 415


def test_a_body_over_the_limit_logs_its_size_and_no_text(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    body = json.dumps({"message": "SECRETWORDS" * 20000})
    with caplog.at_level(logging.DEBUG):
        response = client.post(
            f"{BASE}/general-messages", content=body, headers={"content-type": "application/json"}
        )

    assert response.status_code == 413
    assert record(caplog)["status"] == 413
    assert "SECRETWORDS" not in caplog.text


def test_the_hourly_cap_is_a_429_record(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    for _ in range(LIMIT):
        assert post(client, "/general-messages", {"message": "Hello"}).status_code == 201
    with caplog.at_level(logging.DEBUG):
        assert post(client, "/general-messages", {"message": "Hello"}).status_code == 429

    found = record(caplog)
    assert found["status"] == 429
    assert found["type"] == "/problems/resource-exhausted"


def test_a_refused_email_logs_the_field_and_reason_but_not_the_address(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        response = post(client, "/general-messages", {"message": "Hi", "email": "not-an-email"})

    assert response.status_code == 422
    assert record(caplog)["violations"] == [
        {"field": "email", "reason": "Please check your email address."}
    ]
    assert "not-an-email" not in caplog.text


def test_an_email_of_the_wrong_type_is_not_logged(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        response = post(client, "/general-messages", {"message": "Hi", "email": 12345678})

    assert response.status_code == 400
    assert records(caplog) != []
    assert "12345678" not in caplog.text


def test_the_other_fields_of_a_refused_request_are_not_logged(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        post(client, "/bug-reports", {"message": "Bad\x00", "page_address": "/valid/page/"})

    assert "/valid/page/" not in caplog.text


def test_a_line_break_or_forged_record_in_the_input_stays_inside_one_record(
    caplog: pytest.LogCaptureFixture,
) -> None:
    forged = "ok\nWARNING:app.refusals:Refused request {}\r\x1b[31m "
    with caplog.at_level(logging.DEBUG):
        log_refusal(422, "/problems/invalid-argument", "/p\nath", [Refused("message", "r", forged)])

    message = records(caplog)[0].getMessage()
    assert message.count("\n") == 0
    assert "\r" not in message
    assert "\x1b" not in message
    assert " " not in message
    assert json.loads(message.removeprefix("Refused request "))["violations"][0]["input"] == forged


def test_an_error_that_is_not_a_refusal_is_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        log_refusal(503, "/problems/unavailable", "/x", detail="down")

    assert records(caplog) == []


@pytest.mark.parametrize("path", ["/general-messages", "/data-removal-requests"])
@pytest.mark.parametrize(
    "body",
    [
        '"private@example.ca"',
        '[{"message": "VALIDSECRET", "email": "private@example.ca"}]',
        '"{\\"message\\": \\"VALIDSECRET\\", \\"email\\": \\"private@example.ca\\"}"',
    ],
)
def test_a_body_that_is_not_an_object_logs_no_text_from_it(
    client: TestClient, caplog: pytest.LogCaptureFixture, path: str, body: str
) -> None:
    with caplog.at_level(logging.DEBUG):
        response = client.post(
            f"{BASE}{path}", content=body, headers={"content-type": "application/json"}
        )

    assert response.status_code == 400
    assert len(records(caplog)) == 1
    assert "private@example.ca" not in caplog.text
    assert "VALIDSECRET" not in caplog.text


def test_a_body_longer_than_its_declared_length_is_logged_once_as_a_413(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    chunk = b'{"message": "' + b"x" * 30000
    with caplog.at_level(logging.DEBUG):
        response = client.post(
            f"{BASE}/general-messages",
            content=iter([chunk] * 7),
            headers={"content-type": "application/json", "content-length": "100"},
        )

    assert response.status_code == 413
    assert record(caplog)["status"] == 413
