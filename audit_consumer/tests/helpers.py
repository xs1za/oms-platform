import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

VALID_EVENT = {
    "audit_id": "1d7a6f6e-5b1e-4f4e-9e4a-0f6a2d8c1b11",
    "schema_version": 1,
    "event_type": "problem_event_action",
    "service": "OMS3",
    "problem_event_id": "6f1c2f4e-8a4b-4c2e-9c3d-7b1a0e5d2f44",
    "correlation_id": "22222222-2222-2222-2222-222222222000",
    "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
    "action_id": "b0d2a1c3-4e5f-4a6b-8c7d-9e0f1a2b3c4d",
    "action": "reprocess",
    "action_status": "queued",
    "actor_id": "operations",
    "actor_name": None,
    "from_status": "pending",
    "to_status": "retry_scheduled",
    "result": None,
    "processing_generation": 3,
    "occurred_at": "2026-11-16T09:12:31Z",
}


def event(**changes):
    value = copy.deepcopy(VALID_EVENT)
    value.update(changes)
    return value


def encoded(value):
    return json.dumps(value, separators=(",", ":")).encode("utf-8")
