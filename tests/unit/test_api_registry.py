import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "platform" / "scripts" / "validate_api_registry.py"
REGISTRY = ROOT / "platform" / "contracts" / "api_resource_registry.yaml"
PUBLIC_BUNDLE = ROOT / "platform" / "contracts" / "openapi_oms_public.json"
OPS_BUNDLE = ROOT / "platform" / "contracts" / "openapi_oms_ops.json"
PUBLIC_COLLECTION = ROOT / "platform" / "contracts" / "postman_oms_public_collection.json"
OPS_COLLECTION = ROOT / "platform" / "contracts" / "postman_oms_ops_collection.json"


def load_validator():
    spec = importlib.util.spec_from_file_location("validate_api_registry", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class ApiRegistryTest(unittest.TestCase):
    def setUp(self):
        self.validator = load_validator()
        self.registry = self.validator.load_registry(REGISTRY)

    def test_registry_is_valid(self):
        self.assertEqual(self.validator.validate_registry(self.registry), [])

    def test_registry_contains_required_families(self):
        self.assertEqual(
            set(self.registry["families"]),
            {
                "auth",
                "auth_session",
                "identity",
                "people",
                "performer_self_service",
                "reporting",
                "report_problem_events",
                "notifications",
                "notification_problem_events",
                "notification_channels",
                "offer_links",
                "telegram_webhook",
                "notification_settings",
                "performers",
                "scheduling",
                "bookings",
                "clients",
                "timesheets",
                "operations",
            },
        )

    def test_auth_family_splits_anonymous_and_protected_prefixes(self):
        families = self.registry["families"]
        self.assertEqual(
            families["auth"]["public_prefixes"],
            [
                "/v1/auth/token",
                "/v1/auth/registration",
                "/v1/auth/refresh",
                "/v1/auth/password-reset",
            ],
        )
        self.assertEqual(families["auth"]["auth_mode"], "anonymous")
        self.assertEqual(families["auth_session"]["public_prefixes"], ["/v1/auth/me", "/v1/auth/logout"])
        self.assertEqual(families["auth_session"]["auth_mode"], "user_jwt")
        self.assertNotIn("/v1/auth", families["auth"]["public_prefixes"])
        anonymous_prefixes = {
            prefix
            for family in families.values()
            if family["plane"] == "public" and family["auth_mode"] == "anonymous"
            for prefix in family["public_prefixes"]
        }
        self.assertNotIn("/v1/auth", anonymous_prefixes)
        self.assertNotIn("/v1/auth/me", anonymous_prefixes)
        self.assertNotIn("/v1/auth/logout", anonymous_prefixes)

    def test_new_performer_families(self):
        families = self.registry["families"]
        expected = {
            "performer_self_service": ("OMS2", "public", "user_jwt", ["/v1/me"], ["/api/v1/me"]),
            "bookings": ("OMS5", "public", "user_jwt", ["/v1/bookings"], ["/bookings"]),
            "notification_channels": (
                "OMS4",
                "public",
                "user_jwt",
                ["/v1/notification-channels"],
                ["/notification-channels"],
            ),
            "offer_links": ("OMS4", "public", "anonymous", ["/v1/offer-links"], ["/offer-links"]),
            "telegram_webhook": (
                "OMS4",
                "public",
                "anonymous",
                ["/v1/webhooks/telegram"],
                ["/webhooks/telegram"],
            ),
            "notification_settings": (
                "OMS4",
                "ops",
                "operator_jwt",
                ["/v1/notification-settings"],
                ["/admin/notification-settings"],
            ),
        }
        for name, (owner, plane, auth_mode, public_prefixes, backend_prefixes) in expected.items():
            with self.subTest(family=name):
                family = families[name]
                self.assertEqual(family["owner"], owner)
                self.assertEqual(family["plane"], plane)
                self.assertEqual(family["auth_mode"], auth_mode)
                self.assertEqual(family["public_prefixes"], public_prefixes)
                self.assertEqual(family["backend_prefixes"], backend_prefixes)

    def test_notification_settings_is_not_public(self):
        families = self.registry["families"]
        self.assertEqual(families["notification_settings"]["plane"], "ops")
        public_prefixes = {
            prefix
            for family in families.values()
            if family["plane"] == "public"
            for prefix in family["public_prefixes"]
        }
        self.assertNotIn("/v1/notification-settings", public_prefixes)

    def test_performer_entities_have_different_owners(self):
        families = self.registry["families"]
        self.assertEqual(families["people"]["owner"], "OMS2")
        self.assertEqual(families["performers"]["owner"], "OMS5")
        self.assertEqual(families["performers"]["plane"], "internal")
        self.assertEqual(families["performers"]["auth_mode"], "user_jwt_and_service_token")
        self.assertIn("/v1/people", families["people"]["public_prefixes"])
        self.assertIn("/v1/performers", families["performers"]["public_prefixes"])

    def test_performer_read_is_not_published_to_public_plane(self):
        public_bundle = json.loads(PUBLIC_BUNDLE.read_text(encoding="utf-8"))
        ops_bundle = json.loads(OPS_BUNDLE.read_text(encoding="utf-8"))
        public_collection = PUBLIC_COLLECTION.read_text(encoding="utf-8")
        ops_collection = OPS_COLLECTION.read_text(encoding="utf-8")

        for bundle in (public_bundle, ops_bundle):
            self.assertNotIn("/v1/performers/{performerId}", bundle["paths"])
        self.assertNotIn("oms5GetPerformer", public_collection)
        self.assertNotIn("oms5GetPerformer", ops_collection)

    def test_internal_paths_are_not_public(self):
        public = {
            prefix
            for family in self.registry["families"].values()
            for prefix in family["public_prefixes"]
        }
        self.assertTrue(set(self.registry["internal_prefixes"]).isdisjoint(public))


if __name__ == "__main__":
    unittest.main()
