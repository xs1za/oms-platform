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
                "identity",
                "people",
                "reporting",
                "report_problem_events",
                "notifications",
                "notification_problem_events",
                "performers",
                "scheduling",
                "clients",
                "timesheets",
                "operations",
            },
        )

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
