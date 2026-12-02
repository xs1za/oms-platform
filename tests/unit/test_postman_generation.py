import importlib.util
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "platform" / "scripts" / "generate_postman_collection.py"
OPENAPI = ROOT / "platform" / "contracts" / "openapi_oms_microservices.json"


def load_generator():
    spec = importlib.util.spec_from_file_location("generate_postman_collection", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def walk(items):
    for item in items:
        if "item" in item:
            yield from walk(item["item"])
        else:
            yield item


class PostmanGenerationTest(unittest.TestCase):
    def test_collection_has_named_path_parameters_and_security_headers(self):
        generator = load_generator()
        openapi = json.loads(OPENAPI.read_text(encoding="utf-8"))
        collection = generator.generate_collection(openapi, generator.empty_collection(openapi), from_scratch=True)

        serialized = json.dumps(collection, ensure_ascii=False)
        self.assertNotIn("{{param}}", serialized)

        requests = {item["name"]: item["request"] for item in walk(collection["item"])}

        internal = next(request for name, request in requests.items() if "internal" in name.lower())
        self.assertIn({"key": "X-Service-Token", "value": "{{oms5_internal_service_secret}}"}, internal["header"])
        self.assertIn("startsAtFrom=", internal["url"])

        problem_events = next(request for name, request in requests.items() if name == "List problem Kafka events")
        self.assertNotIn("?", problem_events["url"])

        performer = next(request for name, request in requests.items() if "by person_id" in name.lower())
        self.assertIn({"key": "X-Service-Token", "value": "{{oms2_service_secret}}"}, performer["header"])


if __name__ == "__main__":
    unittest.main()
