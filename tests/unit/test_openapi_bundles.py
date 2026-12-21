import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "platform" / "scripts" / "generate_openapi_bundles.py"


def load_generator():
    spec = importlib.util.spec_from_file_location("generate_openapi_bundles", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class OpenApiBundleTest(unittest.TestCase):
    def setUp(self):
        self.generator = load_generator()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "OMS1").mkdir()
        (self.root / "OMS2").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_public_bundle_shift_history_requires_bearer(self):
        bundle = json.loads((ROOT / "platform" / "contracts" / "openapi_oms_public.json").read_text(encoding="utf-8"))
        operation = bundle["paths"]["/v1/shifts/{shiftId}/history"]["get"]
        self.assertEqual(operation["security"], [{"bearerAuth": []}])
        self.assertIn("401", operation["responses"])

    def test_generated_public_and_ops_bundles_cover_pwa_routes(self):
        contracts = ROOT / "platform" / "contracts"
        public = json.loads((contracts / "openapi_oms_public.json").read_text(encoding="utf-8"))
        ops = json.loads((contracts / "openapi_oms_ops.json").read_text(encoding="utf-8"))
        public_collection = json.loads(
            (contracts / "postman_oms_public_collection.json").read_text(encoding="utf-8")
        )
        ops_collection = json.loads(
            (contracts / "postman_oms_ops_collection.json").read_text(encoding="utf-8")
        )

        public_paths = set(public["paths"])
        for path in (
            "/v1/auth/registration",
            "/v1/auth/refresh",
            "/v1/auth/password-reset/requests",
            "/v1/auth/password-reset/confirm",
            "/v1/auth/me",
            "/v1/auth/logout",
            "/v1/me/performer-profile",
            "/v1/me/documents",
            "/v1/me/identifiers/{identifierType}",
            "/v1/me/performer-profile/engagement-type",
            "/v1/bookings",
            "/v1/bookings/{bookingId}",
            "/v1/bookings/{bookingId}/cancel",
            "/v1/notification-channels",
            "/v1/offer-links/{token}",
            "/v1/webhooks/telegram",
        ):
            self.assertIn(path, public_paths)

        for path in (
            "/v1/users",
            "/v1/operations",
            "/v1/reports/problem-events",
            "/v1/auth/verify",
            "/v1/auth/service-token",
            "/v1/internal/shifts",
            "/v1/performers",
            "/v1/notification-settings",
        ):
            self.assertNotIn(path, public_paths)

        self.assertIn("/v1/notification-settings", ops["paths"])
        self.assertTrue(
            {"get", "patch"}.issubset(ops["paths"]["/v1/notification-settings"])
        )

        def requests(collection):
            result = []
            for folder in collection["item"]:
                for item in folder.get("item", []):
                    request = item.get("request", {})
                    url = request.get("url", "")
                    if isinstance(url, dict):
                        url = url.get("raw", "")
                    result.append((request.get("method", "").lower(), url))
            return result

        public_requests = requests(public_collection)
        for path in (
            "/v1/auth/registration",
            "/v1/me/performer-profile",
            "/v1/bookings",
            "/v1/notification-channels",
            "/v1/offer-links/{{token}}",
            "/v1/webhooks/telegram",
        ):
            self.assertTrue(any(path in url for _, url in public_requests), path)
        self.assertTrue(any(method == "get" and "/v1/offer-links/" in url for method, url in public_requests))
        self.assertFalse(any("/v1/notification-settings" in url for _, url in public_requests))

        ops_requests = requests(ops_collection)
        self.assertTrue(any(method == "get" and "/v1/notification-settings" in url for method, url in ops_requests))
        self.assertTrue(any(method == "patch" and "/v1/notification-settings" in url for method, url in ops_requests))

    def write_spec(self, path: Path, paths: dict):
        payload = {
            "openapi": "3.1.0",
            "info": {"title": "test", "version": "1.0.0"},
            "paths": paths,
            "components": {"schemas": {}},
        }
        path.write_text(json.dumps(payload), encoding="utf-8")

    def registry(self):
        return {
            "version": 1,
            "planes": ["public", "ops", "internal"],
            "families": {
                "auth": {
                    "owner": "OMS1",
                    "major": 1,
                    "plane": "public",
                    "auth_mode": "anonymous",
                    "public_prefixes": ["/v1/auth"],
                    "backend_prefixes": ["/auth"],
                    "spec_source": "OMS1/api/openapi.yaml",
                },
                "identity": {
                    "owner": "OMS1",
                    "major": 1,
                    "plane": "ops",
                    "auth_mode": "operator_jwt",
                    "public_prefixes": ["/v1/users"],
                    "backend_prefixes": ["/admin/users"],
                    "spec_source": "OMS1/api/openapi.yaml",
                },
                "people": {
                    "owner": "OMS2",
                    "major": 1,
                    "plane": "public",
                    "auth_mode": "user_jwt",
                    "public_prefixes": ["/v1/people"],
                    "backend_prefixes": ["/api/v1/people"],
                    "spec_source": "OMS2/api/openapi.yaml",
                },
            },
            "internal_prefixes": ["/internal/shifts"],
        }

    def test_planes_are_separated(self):
        self.write_spec(
            self.root / "OMS1" / "openapi.yaml",
            {
                "/v1/auth/token": {"post": {"operationId": "oms1Login", "responses": {"200": {"description": "ok"}}}},
                "/v1/users/{id}": {"get": {"operationId": "oms1User", "responses": {"200": {"description": "ok"}}}},
            },
        )
        self.write_spec(
            self.root / "OMS2" / "openapi.yaml",
            {
                "/v1/people": {"get": {"operationId": "oms2People", "responses": {"200": {"description": "ok"}}}},
            },
        )
        sources = {
            "OMS1": self.root / "OMS1" / "openapi.yaml",
            "OMS2": self.root / "OMS2" / "openapi.yaml",
        }
        public, _ = self.generator.build_bundle(self.registry(), sources, "public")
        ops, _ = self.generator.build_bundle(self.registry(), sources, "ops")
        self.assertEqual(set(public["paths"]), {"/v1/auth/token", "/v1/people"})
        self.assertEqual(set(ops["paths"]), {"/v1/users/{id}"})

    def test_internal_subpaths_are_excluded_from_public_bundle(self):
        (self.root / "OMS5").mkdir()
        self.write_spec(
            self.root / "OMS5" / "openapi.yaml",
            {
                "/v1/performers/{performerId}": {
                    "get": {
                        "operationId": "oms5GetPerformer",
                        "responses": {"200": {"description": "ok"}},
                    }
                },
                "/v1/performers/internal/sync": {
                    "post": {
                        "operationId": "oms5SyncPerformer",
                        "responses": {"200": {"description": "ok"}},
                    }
                },
                "/v1/internal/performers/sync": {
                    "post": {
                        "operationId": "oms5InternalSyncPerformer",
                        "responses": {"200": {"description": "ok"}},
                    }
                },
                "/v1/performers/marked-internal": {
                    "post": {
                        "operationId": "oms5MarkedInternal",
                        "x-oms-plane": "internal",
                        "responses": {"200": {"description": "ok"}},
                    }
                },
            },
        )
        registry = {
            "version": 1,
            "planes": ["public", "ops", "internal"],
            "families": {
                "performers": {
                    "owner": "OMS5",
                    "major": 1,
                    "plane": "public",
                    "auth_mode": "user_jwt_and_service_token",
                    "public_prefixes": ["/v1/performers"],
                    "backend_prefixes": ["/performers"],
                    "spec_source": "OMS5/api/openapi.yaml",
                },
            },
            "internal_prefixes": ["/v1/internal", "/v1/performers/internal"],
        }
        sources = {"OMS5": self.root / "OMS5" / "openapi.yaml"}
        public, _ = self.generator.build_bundle(registry, sources, "public")
        self.assertEqual(set(public["paths"]), {"/v1/performers/{performerId}"})

    def test_postman_includes_all_security_headers(self):
        bundle = {
            "paths": {
                "/v1/performers/{performerId}": {
                    "get": {
                        "operationId": "oms5GetPerformer",
                        "summary": "OMS5 get performer",
                        "security": [{"bearerAuth": [], "serviceTokenAuth": []}],
                        "x-oms-api-family": "performers",
                    }
                }
            }
        }
        collection = self.generator.postman_collection(bundle, "public")
        headers = collection["item"][0]["item"][0]["request"]["header"]
        self.assertIn(
            {"key": "Authorization", "value": "Bearer {{access_token}}"},
            headers,
        )
        self.assertIn(
            {"key": "X-Service-Token", "value": "{{service_token}}"},
            headers,
        )

    def test_postman_includes_required_header_parameters(self):
        bundle = {
            "paths": {
                "/v1/people": {
                    "post": {
                        "operationId": "oms2CreatePerson",
                        "x-oms-api-family": "people",
                        "security": [{"bearerAuth": []}],
                        "parameters": [
                            {
                                "name": "Idempotency-Key",
                                "in": "header",
                                "required": True,
                                "schema": {"type": "string", "format": "uuid"},
                            },
                            {
                                "name": "X-Optional",
                                "in": "header",
                                "required": False,
                                "schema": {"type": "string"},
                            },
                        ],
                        "responses": {},
                    }
                }
            }
        }
        collection = self.generator.postman_collection(bundle, "public")
        headers = collection["item"][0]["item"][0]["request"]["header"]
        self.assertIn({"key": "Idempotency-Key", "value": "{{$guid}}"}, headers)
        self.assertNotIn("X-Optional", [header["key"] for header in headers])
        self.assertEqual([header["key"] for header in headers].count("Authorization"), 1)

    def test_postman_token_request_saves_access_token(self):
        bundle = {
            "paths": {
                "/v1/auth/token": {
                    "post": {
                        "operationId": "oms1UserToken",
                        "x-oms-api-family": "auth",
                        "security": [],
                        "responses": {
                            "200": {
                                "description": "Token issued",
                                "content": {
                                    "application/json": {
                                        "schema": {"type": "object"},
                                        "example": {"access_token": "jwt"},
                                    }
                                },
                            }
                        },
                    }
                },
                "/v1/auth/service-token": {
                    "post": {
                        "operationId": "oms1ServiceToken",
                        "x-oms-api-family": "auth",
                        "security": [],
                        "responses": {
                            "200": {
                                "description": "Token issued",
                                "content": {
                                    "application/json": {
                                        "schema": {"type": "object"},
                                        "example": {"access_token": "jwt"},
                                    }
                                },
                            }
                        },
                    }
                },
                "/v1/people": {
                    "get": {
                        "operationId": "oms2People",
                        "x-oms-api-family": "people",
                        "responses": {},
                    }
                },
            }
        }
        collection = self.generator.postman_collection(bundle, "public")
        items = {
            item["name"]: item
            for folder in collection["item"]
            for item in folder["item"]
        }
        token_event = items["oms1UserToken"]["event"][0]
        self.assertEqual(token_event["listen"], "test")
        script = "\n".join(token_event["script"]["exec"])
        self.assertIn('pm.collectionVariables.set("access_token", body.access_token);', script)
        self.assertIn('pm.environment.set("access_token", body.access_token);', script)
        service_script = items["oms1ServiceToken"]
        self.assertNotIn("event", service_script)
        self.assertNotIn("event", items["oms2People"])

    def test_postman_includes_request_body_and_response_examples(self):
        bundle = {
            "paths": {
                "/v1/auth/token": {
                    "post": {
                        "operationId": "oms1Login",
                        "summary": "OMS1 user token",
                        "security": [],
                        "x-oms-api-family": "auth",
                        "requestBody": {
                            "required": True,
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/TokenRequest"},
                                    "example": {
                                        "username": "+375291234567",
                                        "password": "test-password",
                                    },
                                }
                            },
                        },
                        "responses": {
                            "200": {
                                "description": "Token issued",
                                "content": {
                                    "application/json": {
                                        "schema": {"$ref": "#/components/schemas/TokenResponse"},
                                        "example": {"access_token": "jwt", "token_type": "bearer"},
                                    }
                                },
                            }
                        },
                    }
                }
            },
            "components": {"schemas": {}},
        }
        collection = self.generator.postman_collection(bundle, "public")
        item = collection["item"][0]["item"][0]
        body = item["request"]["body"]
        self.assertEqual(body["mode"], "raw")
        self.assertEqual(body["options"]["raw"]["language"], "json")
        self.assertEqual(
            json.loads(body["raw"]),
            {"username": "+375291234567", "password": "test-password"},
        )
        example = item["response"][0]
        self.assertEqual(example["code"], 200)
        self.assertEqual(example["status"], "Token issued")
        self.assertEqual(
            json.loads(example["body"]),
            {"access_token": "jwt", "token_type": "bearer"},
        )
        self.assertEqual(
            example["header"],
            [{"key": "Content-Type", "value": "application/json"}],
        )
        self.assertEqual(example["originalRequest"]["method"], "POST")
        self.assertEqual(example["originalRequest"]["url"], "{{api_base_url}}/v1/auth/token")

    def test_postman_converts_path_variables_and_required_query_parameters(self):
        bundle = {
            "paths": {
                "/v1/things/{thingId}": {
                    "get": {
                        "operationId": "oms1Thing",
                        "x-oms-api-family": "things",
                        "parameters": [
                            {"$ref": "#/components/parameters/ThingId"},
                            {
                                "name": "limit",
                                "in": "query",
                                "required": True,
                                "schema": {"type": "integer", "default": 5},
                            },
                            {
                                "name": "cursor",
                                "in": "query",
                                "required": False,
                                "schema": {"type": "string"},
                            },
                        ],
                        "responses": {"200": {"description": "ok"}},
                    }
                }
            },
            "components": {
                "parameters": {
                    "ThingId": {
                        "name": "thingId",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                }
            },
        }
        collection = self.generator.postman_collection(bundle, "public")
        request = collection["item"][0]["item"][0]["request"]
        self.assertEqual(
            request["url"],
            "{{api_base_url}}/v1/things/{{thingId}}?limit=5",
        )
        variables = {variable["key"]: variable["value"] for variable in collection["variable"]}
        self.assertEqual(variables["thingId"], "")

    def test_postman_generates_body_from_schema_without_examples(self):
        bundle = {
            "paths": {
                "/v1/nodes": {
                    "post": {
                        "operationId": "oms1CreateNode",
                        "x-oms-api-family": "nodes",
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Node"}
                                }
                            }
                        },
                        "responses": {},
                    }
                }
            },
            "components": {
                "schemas": {
                    "Node": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "kind": {"type": "string", "enum": ["head", "division"]},
                            "parent": {"$ref": "#/components/schemas/Node"},
                        },
                    }
                }
            },
        }
        collection = self.generator.postman_collection(bundle, "public")
        body = collection["item"][0]["item"][0]["request"]["body"]
        self.assertEqual(json.loads(body["raw"]), {"name": "string", "kind": "head"})

    def test_postman_uses_first_named_example_and_resolves_response_refs(self):
        bundle = {
            "paths": {
                "/v1/tasks": {
                    "post": {
                        "operationId": "oms3CreateTask",
                        "x-oms-api-family": "reports",
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {"type": "object"},
                                    "examples": {
                                        "first": {"value": {"reportType": "shifts"}},
                                        "second": {"value": {"reportType": "people"}},
                                    },
                                }
                            }
                        },
                        "responses": {"401": {"$ref": "#/components/responses/Unauthorized"}},
                    }
                }
            },
            "components": {
                "responses": {
                    "Unauthorized": {
                        "description": "Unauthorized",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {"detail": {"type": "string"}},
                                }
                            }
                        },
                    }
                }
            },
        }
        collection = self.generator.postman_collection(bundle, "public")
        item = collection["item"][0]["item"][0]
        self.assertEqual(json.loads(item["request"]["body"]["raw"]), {"reportType": "shifts"})
        response = item["response"][0]
        self.assertEqual(response["code"], 401)
        self.assertEqual(response["status"], "Unauthorized")
        self.assertEqual(json.loads(response["body"]), {"detail": "string"})

    def test_duplicate_operation_id_fails(self):
        self.write_spec(
            self.root / "OMS1" / "openapi.yaml",
            {
                "/v1/auth/token": {"post": {"operationId": "same", "responses": {"200": {"description": "ok"}}}},
                "/v1/auth/token/refresh": {"post": {"operationId": "same", "responses": {"200": {"description": "ok"}}}},
            },
        )
        sources = {"OMS1": self.root / "OMS1" / "openapi.yaml"}
        with self.assertRaises(ValueError):
            self.generator.build_bundle(self.registry(), sources, "public")

    def test_servers_default_to_local_and_production_is_explicit(self):
        self.write_spec(
            self.root / "OMS1" / "openapi.yaml",
            {
                "/v1/auth/token": {"post": {"operationId": "oms1Login", "responses": {"200": {"description": "ok"}}}},
                "/v1/users/{id}": {"get": {"operationId": "oms1User", "responses": {"200": {"description": "ok"}}}},
            },
        )
        sources = {"OMS1": self.root / "OMS1" / "openapi.yaml"}

        default_public, _ = self.generator.build_bundle(self.registry(), sources, "public")
        default_ops, _ = self.generator.build_bundle(self.registry(), sources, "ops")
        production_public, _ = self.generator.build_bundle(self.registry(), sources, "public", local=False)
        production_ops, _ = self.generator.build_bundle(self.registry(), sources, "ops", local=False)

        self.assertEqual(default_public["servers"], [{"url": "http://api.oms.test"}])
        self.assertEqual(default_ops["servers"], [{"url": "http://ops.oms.test"}])
        self.assertEqual(production_public["servers"], [{"url": "https://api.oms.it-spectr.com"}])
        self.assertEqual(production_ops["servers"], [{"url": "https://ops.oms.it-spectr.com"}])

    def test_external_ref_fails(self):
        self.write_spec(
            self.root / "OMS1" / "openapi.yaml",
            {
                "/v1/auth/token": {
                    "post": {
                        "operationId": "oms1Login",
                        "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {"$ref": "https://example.test/s.json"}}}}},
                    }
                },
            },
        )
        sources = {"OMS1": self.root / "OMS1" / "openapi.yaml"}
        with self.assertRaises(ValueError):
            self.generator.build_bundle(self.registry(), sources, "public")
