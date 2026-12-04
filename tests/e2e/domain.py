"""Domain values used by the OMS5 E2E checks.

Change this module when the OMS5 contract changes: funnel stages, engagement
types, validation statuses, or shift statuses. Tests must not keep their own
copies of these values.
"""

SELF_EMPLOYED = "self_employed"
GPH = "gph"

PROFILE_ACTIVE = "active"

VERIFIED = "verified"
PENDING = "pending"
REJECTED = "rejected"

READY_FOOD = "PERFORMER_READY_FOOD"
READY_NON_FOOD = "PERFORMER_READY_NON_FOOD"
DOCS_PENDING = "PERFORMER_DOCS_PENDING"
PROFILE_DELETED = "PERFORMER_PROFILE_DELETED"

MEDICAL_FOOD = "food"
MEDICAL_NON_FOOD = "non_food"

SHIFT_CONFIRM = "A10_CONFIRM"
SHIFT_SOURCING = "A20_SOURCING"
SHIFT_CHOICE = "A30_CHOICE"
SHIFT_EXECUTION = "A40_EXECUTION"
SHIFT_VERIFY = "A50_VERIFY"
SHIFT_SETTLE = "A60_SETTLE"
SHIFT_CONFIRM_CLOSE = "A70_CONFIRM"
SHIFT_CLOSED = "A80_CLOSED"

CLOSE_PAID = "paid"
CLOSE_CANCELED = "canceled"

EVENT_ASSIGNED = "operations.shift.assigned"
EVENT_COMPLETED = "operations.shift.completed"
EVENT_PERFORMER_CHANGED = "people.performer_profile.changed"

TOPIC_OPERATIONS = "operations.performer.v1"
TOPIC_PEOPLE = "people.performer.v1"
