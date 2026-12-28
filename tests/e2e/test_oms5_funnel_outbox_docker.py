from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import urllib.request
import warnings
from datetime import date, timedelta
from uuid import uuid4

import pytest
from docker_stack import DockerStack
from domain import (
    CLOSE_CANCELED,
    CLOSE_PAID,
    DOCS_PENDING,
    EVENT_ASSIGNED,
    EVENT_COMPLETED,
    GPH,
    MEDICAL_FOOD,
    MEDICAL_NON_FOOD,
    PENDING,
    PROFILE_DELETED,
    READY_FOOD,
    READY_NON_FOOD,
    REJECTED,
    SELF_EMPLOYED,
    SHIFT_CHOICE,
    SHIFT_CLOSED,
    SHIFT_CONFIRM,
    SHIFT_CONFIRM_CLOSE,
    SHIFT_EXECUTION,
    SHIFT_SETTLE,
    SHIFT_SOURCING,
    SHIFT_VERIFY,
    TOPIC_OPERATIONS,
    TOPIC_PEOPLE,
    VERIFIED,
)
from e2e_support import assert_stable, read_flag, utcnow, wait_until
from oms5_api import Oms5Client

SERVICE_TOKEN = "e2e-service-token"
INTERNAL_TOKEN = "e2e-internal-token"
OPERATOR_PERSON_ID = 424_242

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.e2e_docker,
    pytest.mark.skipif(
        not read_flag("OMS5_E2E_DOCKER"),
        reason="set OMS5_E2E_DOCKER=1 to run the OMS5 Docker E2E check",
    ),
]


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def fake_oms1_token(base_url: str) -> str:
    request = urllib.request.Request(
        f"{base_url}/auth/token",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)["access_token"]


@pytest.fixture(scope="module")
def stack() -> DockerStack:
    if shutil.which("docker") is None:
        pytest.skip("docker is not available")

    project = f"oms5-e2e-{uuid4().hex[:10]}"
    image = f"oms5:e2e-{project}"
    app_port = free_port()
    db_port = free_port()
    fake_oms1_port = free_port()
    env = dict(os.environ)
    env.update(
        {
            "OMS5_E2E_APP_PORT": str(app_port),
            "OMS5_E2E_DB_PORT": str(db_port),
            "OMS5_E2E_FAKE_OMS1_PORT": str(fake_oms1_port),
            "OMS5_E2E_IMAGE": image,
            "OMS5_E2E_SERVICE_TOKEN": SERVICE_TOKEN,
            "OMS5_E2E_INTERNAL_TOKEN": INTERNAL_TOKEN,
            "OMS5_E2E_OPERATOR_PERSON_ID": str(OPERATOR_PERSON_ID),
        }
    )
    stack = DockerStack(
        project=project,
        env=env,
        app_url=f"http://127.0.0.1:{app_port}",
        database_url=f"postgresql://oms5:oms5@127.0.0.1:{db_port}/oms5",
        fake_oms1_url=f"http://127.0.0.1:{fake_oms1_port}",
    )
    try:
        up = stack.compose("up", "-d", "--build", "--wait", "--wait-timeout", "300", timeout=900)
        if up.returncode != 0:
            logs = stack.compose("logs", "--no-color", timeout=120)
            pytest.fail(f"docker compose up failed:\n{up.stderr}\n{logs.stdout}\n{logs.stderr}")
        yield stack
    finally:
        down = stack.compose("down", "-v", "--remove-orphans", timeout=180)
        if down.returncode != 0:
            warnings.warn(f"docker compose down failed: {down.stderr}", RuntimeWarning, stacklevel=1)
        subprocess.run(
            ["docker", "image", "rm", "-f", image],
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
        )


@pytest.fixture(scope="module")
def api(stack: DockerStack) -> Oms5Client:
    return Oms5Client(
        stack.app_url,
        service_token=SERVICE_TOKEN,
        internal_token=INTERNAL_TOKEN,
        auth_token=fake_oms1_token(stack.fake_oms1_url),
        location="docker-e2e",
    )


@pytest.fixture
def client(api: Oms5Client) -> dict:
    response = api.create_client(f"OMS5 E2E Docker {uuid4().hex[:8]}")
    assert response.status == 201, response.text
    return response.body


@pytest.fixture
def sourcing_shift(api: Oms5Client, client: dict) -> dict:
    response = api.create_shift(client["id"], offset_days=20)
    assert response.status == 201, response.text
    shift = response.body
    api.move_to_sourcing(shift["id"])
    return shift


@pytest.fixture
def offer_context(api: Oms5Client, sourcing_shift: dict) -> dict:
    person_id = api.new_person_id()
    performer_response = api.sync(person_id)
    assert performer_response.status == 200, performer_response.text
    campaign = api.campaign(sourcing_shift["id"], [performer_response.body["id"]])
    assert campaign.status == 200, campaign.text
    return {
        "shift": sourcing_shift,
        "performer": performer_response.body,
        "person_id": person_id,
        "offer": campaign.body["offers"][0],
    }


@pytest.fixture
def accepted_assignment(api: Oms5Client, stack: DockerStack, offer_context: dict) -> dict:
    stack.wait_kafka()
    accepted = api.accept(offer_context["offer"]["token"])
    assert accepted.status == 200, accepted.text
    assignment = accepted.body["assignment"]
    stack.wait_published(assignment["id"], EVENT_ASSIGNED, topic=TOPIC_OPERATIONS)
    return {
        **offer_context,
        "accepted": accepted,
        "assignment": assignment,
        "assignment_id": assignment["id"],
    }


def test_performer_sync_contract(api: Oms5Client) -> None:
    person_id = api.new_person_id()
    response = api.sync(person_id)
    assert response.status == 200, response.text
    assert response.body["engagement_type"] == SELF_EMPLOYED
    assert response.body["funnel_stage"] == READY_FOOD
    performer_id = response.body["id"]

    by_person = api.performer_by_person(person_id)
    by_id = api.performer(performer_id)
    assert by_person.status == 200 and by_id.status == 200, f"{by_person.text} {by_id.text}"
    assert by_person.body["engagement_type_validation_status"] == VERIFIED
    assert by_person.body["medical_book_status"] == MEDICAL_FOOD
    assert by_id.body["funnel_stage"] == READY_FOOD


def test_campaign_rejects_not_ready_performers(api: Oms5Client, stack: DockerStack, sourcing_shift: dict) -> None:
    ready = api.sync(api.new_person_id())
    assert ready.status == 200, ready.text

    rejected_profiles = [
        {"engagement_type_validation_status": PENDING},
        {"engagement_type_validation_status": REJECTED},
        {"funnel_stage": DOCS_PENDING},
        {"funnel_stage": PROFILE_DELETED},
    ]
    for overrides in rejected_profiles:
        not_ready = api.sync(api.new_person_id(), **overrides)
        assert not_ready.status == 200, not_ready.text
        response = api.campaign(sourcing_shift["id"], [ready.body["id"], not_ready.body["id"]])
        detail = (response.body or {}).get("detail", {})
        assert response.status == 409, response.text
        assert detail.get("code") == "performer_not_ready", detail
        assert detail.get("reasons"), detail

    assert stack.count_campaign_rows(sourcing_shift["id"]) == (0, 0)


def test_campaign_rejects_self_assignment(api: Oms5Client, stack: DockerStack, sourcing_shift: dict) -> None:
    performer = api.sync(OPERATOR_PERSON_ID)
    assert performer.status == 200, performer.text

    response = api.campaign(sourcing_shift["id"], [performer.body["id"]])
    assert response.status == 409, response.text
    assert response.body["detail"]["code"] == "self_assignment_not_allowed"
    assert stack.count_campaign_rows(sourcing_shift["id"]) == (0, 0)


def test_public_accept_and_engagement_snapshot(api: Oms5Client, stack: DockerStack, accepted_assignment: dict) -> None:
    accepted = accepted_assignment["accepted"]
    assignment = accepted_assignment["assignment"]
    assert assignment["engagement_type"] == SELF_EMPLOYED
    assert "token_hash" not in assignment
    assert "responded_at" not in assignment
    assert "token_hash" not in accepted.body["offer"]

    snapshot = stack.assignment_row(accepted_assignment["assignment_id"])
    assert snapshot[0] == SELF_EMPLOYED and snapshot[1] is None

    updated = api.sync(accepted_assignment["person_id"], version=2, engagement_type=GPH)
    assert updated.status == 200 and updated.body["engagement_type"] == GPH
    assert stack.assignment_row(accepted_assignment["assignment_id"])[0] == SELF_EMPLOYED


def test_outbox_survives_kafka_outage(api: Oms5Client, stack: DockerStack, offer_context: dict) -> None:
    stack.compose("stop", "kafka", timeout=90)
    try:
        accepted = api.accept(offer_context["offer"]["token"])
        assert accepted.status == 200, accepted.text
        assignment_id = accepted.body["assignment"]["id"]

        rows = [
            row
            for row in stack.outbox_rows(assignment_id)
            if row["topic"] == TOPIC_OPERATIONS and row["event_type"] == EVENT_ASSIGNED
        ]
        assert len(rows) == 1, rows
        assert rows[0]["published_at"] is None
        assert rows[0]["payload"]["aggregate_id"] == str(offer_context["person_id"])
        assert rows[0]["payload"]["payload"]["engagement_type"] == SELF_EMPLOYED
        assert rows[0]["payload"]["aggregate_version"] == rows[0]["aggregate_version"]
        wait_until(
            lambda: next(
                row
                for row in stack.outbox_rows(assignment_id)
                if row["topic"] == TOPIC_OPERATIONS and row["event_type"] == EVENT_ASSIGNED
            )["attempts"] >= 1,
            timeout=45,
            interval=1,
            description="publisher retry attempts while Kafka is down",
        )
    finally:
        stack.compose("start", "kafka", timeout=90)
        stack.wait_kafka()

    published = stack.wait_published(assignment_id, EVENT_ASSIGNED, topic=TOPIC_OPERATIONS)
    assert published["payload"]["aggregate_id"] == str(offer_context["person_id"])


def test_completion_fact_published_once(api: Oms5Client, stack: DockerStack, accepted_assignment: dict) -> None:
    shift = accepted_assignment["shift"]
    performer = accepted_assignment["performer"]
    assignment_id = accepted_assignment["assignment_id"]
    work_date = date.fromisoformat(shift["starts_at"][:10])

    timesheet = api.timesheet(performer["id"], shift["id"], work_date, hours=8)
    assert timesheet.status == 200, timesheet.text
    for target in (SHIFT_EXECUTION, SHIFT_VERIFY, SHIFT_SETTLE):
        response = api.transition(shift["id"], target)
        assert response.status == 200, response.text

    completed = stack.wait_published(
        assignment_id, EVENT_COMPLETED, topic=TOPIC_OPERATIONS
    )
    assert completed["payload"]["payload"]["hours"] == 8.0
    assert len(completed["payload"]["payload"]["timesheets"]) == 1
    assert completed["payload"]["payload"]["engagement_type"] == SELF_EMPLOYED
    assert stack.assignment_row(assignment_id)[1] is not None

    for target in (SHIFT_CONFIRM_CLOSE, SHIFT_CLOSED):
        response = api.transition(shift["id"], target, close_reason=CLOSE_PAID)
        assert response.status == 200, response.text
    completed_rows = [
        row
        for row in stack.outbox_rows(assignment_id)
        if row["topic"] == TOPIC_OPERATIONS and row["event_type"] == EVENT_COMPLETED
    ]
    assert len(completed_rows) == 1

    restarted = stack.compose("restart", "oms5-publisher", timeout=90)
    assert restarted.returncode == 0, restarted.stderr
    assert_stable(
        lambda: stack.outbox_state(
            assignment_id, EVENT_COMPLETED, topic=TOPIC_OPERATIONS
        ),
        seconds=6,
        description="completed outbox row after publisher restart",
    )

    messages = stack.consumed_messages(TOPIC_OPERATIONS)
    person_messages = [(key, value) for key, value in messages if key == str(accepted_assignment["person_id"])]
    types = [value.get("event_type") for _, value in person_messages]
    assert types.count(EVENT_ASSIGNED) == 1, types
    assert types.count(EVENT_COMPLETED) == 1, types
    assert all(value.get("aggregate_id") == str(accepted_assignment["person_id"]) for _, value in person_messages)


def test_canceled_shift_has_no_completion_fact(
    api: Oms5Client, stack: DockerStack, offer_context: dict
) -> None:
    accepted = api.accept(offer_context["offer"]["token"])
    assert accepted.status == 200, accepted.text
    assignment_id = accepted.body["assignment"]["id"]

    response = api.transition(offer_context["shift"]["id"], SHIFT_CLOSED, close_reason=CLOSE_CANCELED)
    assert response.status == 200, response.text
    completed = [row for row in stack.outbox_rows(assignment_id) if row["event_type"] == EVENT_COMPLETED]
    assert completed == []


def test_unassigned_and_auto_closed_shifts_have_no_facts(
    api: Oms5Client, stack: DockerStack, client: dict
) -> None:
    unassigned_response = api.create_shift(client["id"], offset_days=24)
    assert unassigned_response.status == 201, unassigned_response.text
    unassigned = unassigned_response.body
    for target in (
        SHIFT_CONFIRM,
        SHIFT_SOURCING,
        SHIFT_CHOICE,
        SHIFT_EXECUTION,
        SHIFT_VERIFY,
        SHIFT_SETTLE,
    ):
        response = api.transition(unassigned["id"], target)
        assert response.status == 200, response.text
    assert stack.count_outbox_for_shift(unassigned["id"]) == 0

    auto_shift_id = str(uuid4())
    old_start = utcnow() - timedelta(days=120)
    stack.db_execute(
        """
        INSERT INTO shifts (id, client_id, starts_at, ends_at, location, required_performers_count,
            status, assigned_performer_id, assigned_performer_person_id, close_reason, failure_reason,
            auto_closed, auto_close_reason, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, 1, %s, NULL, NULL, NULL, NULL, false, NULL, now(), now())
        """,
        (auto_shift_id, client["id"], old_start, old_start + timedelta(hours=9), "old", SHIFT_SOURCING),
    )
    auto_close = api.auto_close_unfilled()
    assert auto_close.status == 200, auto_close.text
    auto_status = stack.db_one("SELECT status, auto_closed FROM shifts WHERE id = %s", (auto_shift_id,))
    assert auto_status[0] == SHIFT_CLOSED and auto_status[1] is True
    assert stack.count_outbox_for_shift(auto_shift_id) == 0


def test_projection_from_kafka(api: Oms5Client, stack: DockerStack) -> None:
    person_id = api.new_person_id()
    event = api.profile_changed_event(person_id, engagement_type=GPH)
    produced = stack.kafka(
        "kafka-console-producer.sh",
        ["--bootstrap-server", "localhost:9092", "--topic", TOPIC_PEOPLE],
        stdin=json.dumps(event) + "\n",
    )
    assert produced.returncode == 0, produced.stderr

    def projected_performer() -> dict | None:
        response = api.performer_by_person(person_id)
        return response.body if response.status == 200 else None

    projected = wait_until(
        projected_performer,
        timeout=90,
        interval=2,
        description="projection from people.performer.v1",
    )
    assert projected["engagement_type"] == GPH
    assert projected["funnel_stage"] == READY_NON_FOOD
    assert projected["medical_book_status"] == MEDICAL_NON_FOOD
    assert projected["completed_shifts_count"] == 2


def test_health(api: Oms5Client) -> None:
    health = api.health()
    assert health.status == 200, health.text
