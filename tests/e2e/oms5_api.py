from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from domain import (
    EVENT_PERFORMER_CHANGED,
    GPH,
    MEDICAL_FOOD,
    MEDICAL_NON_FOOD,
    PROFILE_ACTIVE,
    READY_FOOD,
    READY_NON_FOOD,
    SELF_EMPLOYED,
    SHIFT_CONFIRM,
    SHIFT_SOURCING,
    VERIFIED,
)
from e2e_support import HttpResponse, request, unique_person_id, utc_iso, utcnow
from tracker import RunTracker


class Oms5Client:
    """Small API client shared by the Docker and Kind E2E checks."""

    def __init__(
        self,
        base_url: str,
        *,
        service_token: str | None = None,
        auth_token: str | None = None,
        internal_token: str | None = None,
        tracker: RunTracker | None = None,
        location: str = "e2e",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.service_token = service_token
        self.auth_token = auth_token
        self.internal_token = internal_token
        self.tracker = tracker
        self.location = location

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        auth: bool = False,
        service: bool = False,
        internal: bool = False,
    ) -> HttpResponse:
        headers: dict[str, str] = {}
        if auth and self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        if service and self.service_token:
            headers["X-Service-Token"] = self.service_token
        if internal and self.internal_token:
            headers["X-Service-Token"] = self.internal_token
        return request(method, f"{self.base_url}{path}", body, headers)

    def health(self) -> HttpResponse:
        return self._request("GET", "/health/ready")

    def sync(self, person_id: int, version: int = 1, **overrides: Any) -> HttpResponse:
        payload: dict[str, Any] = {
            "person_id": str(person_id),
            "display_name": f"E2E {person_id}",
            "status": PROFILE_ACTIVE,
            "source_version": version,
            "engagement_type": SELF_EMPLOYED,
            "engagement_type_validation_status": VERIFIED,
            "funnel_stage": READY_FOOD,
            "medical_book_status": MEDICAL_FOOD,
            "completed_shifts_count": 0,
        }
        payload.update(overrides)
        response = self._request("POST", "/internal/performers/sync", payload, service=True)
        if response.status == 200 and self.tracker:
            self.tracker.add_performer(response.body["id"], person_id)
        return response

    def performer_by_person(self, person_id: int) -> HttpResponse:
        return self._request("GET", f"/internal/performers/by-person/{person_id}", service=True)

    def performer(self, performer_id: str) -> HttpResponse:
        return self._request("GET", f"/performers/{performer_id}", auth=True, service=True)

    def new_person_id(self) -> int:
        person_id = unique_person_id()
        for _ in range(50):
            if self.performer_by_person(person_id).status != 200:
                return person_id
            person_id += 1
        raise AssertionError("Could not find a free person_id for the E2E run")

    def create_client(self, name: str) -> HttpResponse:
        response = self._request(
            "POST",
            "/clients",
            {"name": name, "client_type_code": "object"},
            auth=True,
        )
        if response.status == 201 and self.tracker:
            self.tracker.add_client(response.body["id"])
        return response

    def create_shift(self, client_id: str, offset_days: int = 20) -> HttpResponse:
        starts_at = utcnow() + timedelta(days=offset_days)
        response = self._request(
            "POST",
            "/shifts",
            {
                "client_id": client_id,
                "starts_at": utc_iso(starts_at),
                "ends_at": utc_iso(starts_at + timedelta(hours=9)),
                "location": self.location,
                "pay_rate": "400.00",
                "pay_currency": "RUB",
                "pay_unit": "hour",
            },
            auth=True,
        )
        if response.status == 201 and self.tracker:
            self.tracker.add_shift(response.body["id"])
        return response

    def transition(self, shift_id: str, target: str, close_reason: str | None = None) -> HttpResponse:
        body: dict[str, Any] = {"new_status": target, "reason": self.location}
        if close_reason:
            body["close_reason"] = close_reason
        return self._request("POST", f"/shifts/{shift_id}/transition", body, auth=True)

    def move_to_sourcing(self, shift_id: str) -> None:
        for target in (SHIFT_CONFIRM, SHIFT_SOURCING):
            response = self.transition(shift_id, target)
            assert response.status == 200, response.text

    def campaign(self, shift_id: str, performer_ids: list[str]) -> HttpResponse:
        return self._request(
            "POST",
            f"/shifts/{shift_id}/offer-campaigns",
            {"performer_ids": performer_ids},
            auth=True,
        )

    def accept(self, token: str) -> HttpResponse:
        response = self._request("POST", f"/public/shift-offers/{token}/accept")
        if response.status == 200 and self.tracker:
            self.tracker.add_assignment(response.body["assignment"]["id"])
        return response

    def timesheet(self, performer_id: str, shift_id: str, work_date: date, hours: int) -> HttpResponse:
        return self._request(
            "POST",
            "/timesheets",
            {
                "performer_id": performer_id,
                "shift_id": shift_id,
                "work_date": work_date.isoformat(),
                "hours": hours,
            },
            auth=True,
        )

    def internal_shifts(self, starts_from: str, starts_to: str) -> HttpResponse:
        return self._request(
            "GET",
            f"/internal/shifts?startsAtFrom={starts_from}&startsAtTo={starts_to}",
            internal=True,
        )

    def auto_close_unfilled(self) -> HttpResponse:
        return self._request("POST", "/internal/shifts/auto-close-unfilled", internal=True)

    @staticmethod
    def profile_changed_event(person_id: int, *, engagement_type: str = GPH) -> dict[str, Any]:
        return {
            "event_id": str(uuid.uuid4()),
            "event_type": EVENT_PERFORMER_CHANGED,
            "schema_version": 1,
            "occurred_at": utc_iso(utcnow()),
            "aggregate_type": "person",
            "aggregate_id": str(person_id),
            "aggregate_version": 1,
            "payload": {
                "person_id": str(person_id),
                "profile_status": PROFILE_ACTIVE,
                "display_name": f"Kafka Projection {person_id}",
                "engagement_type": engagement_type,
                "engagement_type_validation_status": VERIFIED,
                "funnel_stage": READY_NON_FOOD,
                "medical_book_status": MEDICAL_NON_FOOD,
                "completed_shifts_count": 2,
            },
        }
