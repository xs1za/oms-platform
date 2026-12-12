import importlib.util
import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "platform" / "scripts" / "generate_postman_collection.py"
OPENAPI = ROOT / "platform" / "contracts" / "openapi_oms_microservices.json"
COLLECTION = ROOT / "platform" / "contracts" / "postman_oms_microservices_collection.json"
QA_DOC = ROOT / "platform" / "docs" / "qa" / "OMS-API-FULL-FLOW_QA.md"
QA_COLLECTIONS = (
    ROOT / "platform" / "contracts" / "postman_oms_public_collection.json",
    ROOT / "platform" / "contracts" / "postman_oms_ops_collection.json",
)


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
    def test_contract_uses_url_versioning(self):
        openapi = json.loads(OPENAPI.read_text(encoding="utf-8"))

        self.assertEqual(openapi["info"]["version"], "3.0.0")
        self.assertEqual(
            [server["url"] for server in openapi["servers"]],
            ["http://oms.local"],
        )

        for path in openapi["paths"]:
            if path.startswith("/health"):
                continue
            if path.startswith("/api/employees/"):
                # Legacy paths are removed by DOC-API-0006.
                continue
            self.assertTrue(path.startswith("/v1/"), path)
            self.assertNotRegex(path, r"/oms[1-5](?:/|$)")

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

        problem_events = next(request for name, request in requests.items() if name.endswith("List problem Kafka events"))
        self.assertNotIn("?", problem_events["url"])

        performer = next(request for name, request in requests.items() if "by person_id" in name.lower())
        self.assertIn({"key": "X-Service-Token", "value": "{{oms2_service_secret}}"}, performer["header"])

    def test_public_collection_shift_history_sends_bearer(self):
        collection = json.loads(QA_COLLECTIONS[0].read_text(encoding="utf-8"))
        request = next(item["request"] for item in walk(collection["item"]) if item["name"] == "oms5GetShiftHistory")
        headers = {header["key"].lower(): header["value"] for header in request["header"]}
        self.assertEqual(headers.get("authorization"), "Bearer {{access_token}}")
        self.assertNotIn("x-service-token", headers)

    def test_service_token_request_uses_collection_variable(self):
        generator = load_generator()
        openapi = json.loads(OPENAPI.read_text(encoding="utf-8"))
        collection = generator.generate_collection(
            openapi,
            generator.empty_collection(openapi),
            from_scratch=True,
        )

        requests = {item["name"]: item["request"] for item in walk(collection["item"])}
        payload = json.loads(requests["OMS1 service token"]["body"]["raw"])
        self.assertEqual(payload["client_secret"], "{{service_token}}")

    def test_collection_uses_versioned_paths(self):
        collection = json.loads(COLLECTION.read_text(encoding="utf-8"))

        for item in walk(collection["item"]):
            raw_url = item["request"]["url"]
            path = re.sub(r"^\{\{oms[1-5]_base_url\}\}", "", raw_url).split("?", 1)[0]
            if path.startswith("/health"):
                continue
            if path.startswith("/api/employees/"):
                # Legacy paths are removed by DOC-API-0006.
                continue
            self.assertTrue(path.startswith("/v1/"), f"{item['name']}: {raw_url}")
            self.assertNotRegex(path, r"/oms[1-5](?:/|$)")

    def test_collection_uses_single_gateway_base_url(self):
        collection = json.loads(COLLECTION.read_text(encoding="utf-8"))
        base_variables = {
            str(variable.get("key")): variable.get("value")
            for variable in collection.get("variable", [])
            if isinstance(variable, dict) and str(variable.get("key", "")).endswith("_base_url")
        }

        self.assertEqual(set(base_variables), {f"oms{index}_base_url" for index in range(1, 6)})
        self.assertTrue(all(value == "http://oms.local" for value in base_variables.values()))

    def test_request_names_start_with_service_code(self):
        generator = load_generator()
        openapi = json.loads(OPENAPI.read_text(encoding="utf-8"))
        collection = generator.generate_collection(
            openapi,
            generator.empty_collection(openapi),
            from_scratch=True,
        )

        names = [item["name"] for item in walk(collection["item"])]
        # 66 OpenAPI operations become 66 requests: health is published once.
        self.assertEqual(len(names), 66)
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("OMS1 user token (username or verified phone)", names)
        self.assertTrue(all(re.fullmatch(r"OMS[1-5] .+", name) for name in names))
        self.assertFalse(any(re.search(r"[A-Z]+-\d{2}$", name) for name in names))

    def test_qa_document_contains_every_collection_request_name(self):
        names = set()
        for collection_path in QA_COLLECTIONS:
            collection = json.loads(collection_path.read_text(encoding="utf-8"))
            names.update(item["name"] for item in walk(collection["item"]))
        doc = QA_DOC.read_text(encoding="utf-8")
        code_blocks = set(re.findall(r"```text\n(.*?)\n```", doc, re.S))

        missing = names - code_blocks
        self.assertFalse(missing, f"QA doc missing request names: {sorted(missing)}")


if __name__ == "__main__":
    unittest.main()
