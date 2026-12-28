from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import uuid4

import pytest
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
    SHIFT_CLOSED,
    SHIFT_CONFIRM_CLOSE,
    SHIFT_EXECUTION,
    SHIFT_SETTLE,
    SHIFT_VERIFY,
    TOPIC_OPERATIONS,
    TOPIC_PEOPLE,
    VERIFIED,
)
from e2e_support import read_flag, request, utc_iso, utcnow, wait_until
from kind_support import (
    APP_URL,
    DEPLOYMENT,
    INTERNAL_SECRET_KEY,
    INTERNAL_SECRET_NAME,
    OMS1_URL,
    OPERATOR_PASSWORD,
    OPERATOR_USERNAME,
    SERVICE_SECRET_KEY,
    SERVICE_SECRET_NAME,
    assignment_engagement,
    checked_kubectl,
    cleanup,
    count_campaign_rows,
    create_oms2_performer,
    kafka,
    kafka_offsets,
    outbox_rows,
    secret,
    wait_messages_since,
    wait_published,
)
from oms5_api import Oms5Client
from tracker import RunTracker

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.e2e_kind,
    pytest.mark.skipif(
        not read_flag("OMS5_E2E_KIND"),
        reason="set OMS5_E2E_KIND=1 to run the OMS5 Kind E2E check",
    ),
]


@dataclass(frozen=True)
class KindContext:
    auth_headers: dict[str, str]
    auth_token: str
    service_token: str
    internal_token: str


@pytest.fixture(scope="module")
def context() -> KindContext:
    if shutil.which("kubectl") is None:
        pytest.skip("kubectl is not available")

    ready_replicas = checked_kubectl(
        "get", "deploy", DEPLOYMENT, "-o", "jsonpath={.status.readyReplicas}"
    ).stdout.strip()
    if not ready_replicas or int(ready_replicas) < 1:
        pytest.fail(f"deployment {DEPLOYMENT} is not ready")

    health = request("GET", f"{APP_URL}/health/ready")
    assert health.status == 200, health.text

    if not OPERATOR_PASSWORD:
        pytest.skip("set OMS5_E2E_KIND_OPERATOR_PASSWORD to run the OMS5 Kind E2E check")

    token_response = request(
        "POST",
        f"{OMS1_URL}/auth/token",
        {"username": OPERATOR_USERNAME, "password": OPERATOR_PASSWORD},
    )
    assert token_response.status == 200 and token_response.body.get("access_token"), token_response.text
    auth_headers = {"Authorization": f"Bearer {token_response.body['access_token']}"}
    principal = request("GET", f"{OMS1_URL}/auth/verify", headers=auth_headers)
    assert principal.status == 200, principal.text
    assert principal.body.get("type") == "user"
    assert "administrator" in principal.body.get("roles", [])

    service_token = secret(SERVICE_SECRET_NAME, SERVICE_SECRET_KEY)
    internal_token = secret(INTERNAL_SECRET_NAME, INTERNAL_SECRET_KEY)
    assert service_token, f"{SERVICE_SECRET_NAME}/{SERVICE_SECRET_KEY} is empty"
    assert internal_token, f"{INTERNAL_SECRET_NAME}/{INTERNAL_SECRET_KEY} is empty"
    return KindContext(
        auth_headers=auth_headers,
        auth_token=token_response.body["access_token"],
        service_token=service_token,
        internal_token=internal_token,
    )


@pytest.fixture
def tracker() -> RunTracker:
    run = RunTracker()
    yield run
    cleanup(run)


@pytest.fixture
def api(context: KindContext, tracker: RunTracker) -> Oms5Client:
    auth_token = context.auth_headers["Authorization"].removeprefix("Bearer ")
    return Oms5Client(
        APP_URL,
        service_token=context.service_token,
        internal_token=context.internal_token,
        auth_token=auth_token,
        tracker=tracker,
        location="kind-e2e",
    )


@pytest.fixture
def client(api: Oms5Client) -> dict:
    response = api.create_client(f"OMS5 E2E Kind {uuid4().hex[:8]}")
    assert response.status == 201, response.text
    return response.body


@pytest.fixture
def sourcing_shift(api: Oms5Client, client: dict) -> dict:
    response = api.create_shift(client["id"], offset_days=25)
    assert response.status == 201, response.text
    shift = response.body
    api.move_to_sourcing(shift["id"])
    return shift


@pytest.fixture
def offer_context(api: Oms5Client, context: KindContext, sourcing_shift: dict) -> dict:
    person_id = create_oms2_performer(context.auth_token)
    wait_until(
        lambda: api.performer_by_person(person_id).status == 200,
        timeout=90,
        interval=2,
        description="OMS2 performer projection in OMS5 before offer",
    )
    performer_response = api.sync(person_id, version=2, documents_status="verified")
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
def accepted_assignment(api: Oms5Client, offer_context: dict) -> dict:
    baseline = kafka_offsets(TOPIC_OPERATIONS)
    accepted = api.accept(offer_context["offer"]["token"])
    assert accepted.status == 200, accepted.text
    assignment = accepted.body["assignment"]
    wait_published(assignment["id"], EVENT_ASSIGNED, topic=TOPIC_OPERATIONS)
    return {
        **offer_context,
        "accepted": accepted,
        "assignment": assignment,
        "assignment_id": assignment["id"],
        "kafka_baseline": baseline,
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


def test_campaign_rejects_not_ready_performers(api: Oms5Client, sourcing_shift: dict) -> None:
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

    assert count_campaign_rows(sourcing_shift["id"]) == (0, 0)


def test_public_accept_and_engagement_snapshot(api: Oms5Client, accepted_assignment: dict) -> None:
    accepted = accepted_assignment["accepted"]
    assignment = accepted_assignment["assignment"]
    assert assignment["engagement_type"] == SELF_EMPLOYED
    assert "token_hash" not in assignment
    assert "responded_at" not in assignment
    assert "token_hash" not in accepted.body["offer"]

    engagement_type, completed_at = assignment_engagement(accepted_assignment["assignment_id"])
    assert engagement_type == SELF_EMPLOYED and completed_at == ""

    updated = api.sync(accepted_assignment["person_id"], version=3, engagement_type=GPH)
    assert updated.status == 200 and updated.body["engagement_type"] == GPH
    assert assignment_engagement(accepted_assignment["assignment_id"])[0] == SELF_EMPLOYED


def test_assignment_fact_published(accepted_assignment: dict) -> None:
    messages = wait_messages_since(
        TOPIC_OPERATIONS,
        accepted_assignment["kafka_baseline"],
        key=accepted_assignment["person_id"],
        expected_types=(EVENT_ASSIGNED,),
    )
    assert len(messages) == 1, messages
    assert messages[0]["aggregate_id"] == str(accepted_assignment["person_id"])


def test_completion_fact_published_once(api: Oms5Client, accepted_assignment: dict) -> None:
    shift = accepted_assignment["shift"]
    performer = accepted_assignment["performer"]
    assignment_id = accepted_assignment["assignment_id"]
    work_date = date.fromisoformat(shift["starts_at"][:10])

    timesheet = api.timesheet(performer["id"], shift["id"], work_date, hours=8)
    assert timesheet.status == 200, timesheet.text
    for target in (SHIFT_EXECUTION, SHIFT_VERIFY, SHIFT_SETTLE):
        response = api.transition(shift["id"], target)
        assert response.status == 200, response.text

    completed = wait_published(assignment_id, EVENT_COMPLETED, topic=TOPIC_OPERATIONS)
    assert completed["payload"]["payload"]["hours"] == 8.0
    assert len(completed["payload"]["payload"]["timesheets"]) == 1
    assert completed["payload"]["payload"]["engagement_type"] == SELF_EMPLOYED

    for target in (SHIFT_CONFIRM_CLOSE, SHIFT_CLOSED):
        response = api.transition(shift["id"], target, close_reason=CLOSE_PAID)
        assert response.status == 200, response.text
    completed_rows = [
        row
        for row in outbox_rows(assignment_id)
        if row["topic"] == TOPIC_OPERATIONS and row["event_type"] == EVENT_COMPLETED
    ]
    assert len(completed_rows) == 1

    messages = wait_messages_since(
        TOPIC_OPERATIONS,
        accepted_assignment["kafka_baseline"],
        key=accepted_assignment["person_id"],
        expected_types=(EVENT_ASSIGNED, EVENT_COMPLETED),
    )
    types = [message.get("event_type") for message in messages]
    assert types.count(EVENT_ASSIGNED) == 1, types
    assert types.count(EVENT_COMPLETED) == 1, types
    assert all(message.get("aggregate_id") == str(accepted_assignment["person_id"]) for message in messages)


def test_canceled_shift_has_no_completion_fact(api: Oms5Client, offer_context: dict) -> None:
    accepted = api.accept(offer_context["offer"]["token"])
    assert accepted.status == 200, accepted.text
    assignment_id = accepted.body["assignment"]["id"]

    response = api.transition(offer_context["shift"]["id"], SHIFT_CLOSED, close_reason=CLOSE_CANCELED)
    assert response.status == 200, response.text
    completed = [row for row in outbox_rows(assignment_id) if row["event_type"] == EVENT_COMPLETED]
    assert completed == []


def test_projection_from_kafka(api: Oms5Client, tracker: RunTracker) -> None:
    person_id = api.new_person_id()
    tracker.person_ids.add(person_id)
    event = api.profile_changed_event(person_id, engagement_type=GPH)
    produced = kafka(
        "kafka-console-producer.sh",
        ["--bootstrap-server", "kafka:9092", "--topic", TOPIC_PEOPLE],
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


def test_internal_shifts_requires_service_token(api: Oms5Client) -> None:
    now = utcnow()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    next_month = (month_start + timedelta(days=32)).replace(day=1)
    month_end = next_month - timedelta(seconds=1)
    query = f"startsAtFrom={utc_iso(month_start)}&startsAtTo={utc_iso(month_end)}"

    without_token = request("GET", f"{APP_URL}/internal/shifts?{query}")
    with_token = api.internal_shifts(utc_iso(month_start), utc_iso(month_end))
    assert without_token.status == 401, without_token.text
    assert with_token.status == 200, with_token.text


def test_health(api: Oms5Client) -> None:
    assert api.health().status == 200
