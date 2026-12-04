from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RunTracker:
    """Entities created by one Kind test run, removed by the cleanup helper."""

    client_ids: set[str] = field(default_factory=set)
    shift_ids: set[str] = field(default_factory=set)
    performer_ids: set[str] = field(default_factory=set)
    person_ids: set[int] = field(default_factory=set)
    assignment_ids: set[str] = field(default_factory=set)

    def add_client(self, client_id: str) -> None:
        self.client_ids.add(client_id)

    def add_shift(self, shift_id: str) -> None:
        self.shift_ids.add(shift_id)

    def add_performer(self, performer_id: str, person_id: int) -> None:
        self.performer_ids.add(performer_id)
        self.person_ids.add(person_id)

    def add_assignment(self, assignment_id: str) -> None:
        self.assignment_ids.add(assignment_id)
