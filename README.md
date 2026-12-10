# OMS platform

`oms-platform` содержит общую инфраструктуру, API-контракты и документацию для локальной работы с OMS1-OMS5 в Kubernetes/kind.

Каждая команда владеет своим service repository. Локальный workspace содержит `platform` и клоны сервисных репозиториев рядом:

```text
OMS1/       oms1-auth-service
OMS2/       oms2-employee-service
OMS3/       oms3-report-service
OMS4/       oms4-notification-service
OMS5/       oms5-operations-service
platform/   oms-platform
```

## Структура

```text
contracts/          реестр API, сгенерированные public/ops OpenAPI и Postman collections
docs/               инструкции, архитектура и runbooks
k8s/                kind, Kafka, RabbitMQ, OpenSearch, Prometheus, Gateway API и production manifests
audit_consumer/     consumer audit-событий OMS в OpenSearch
scripts/            сборка OpenAPI bundles, генерация Postman и запуск integration tests
tests/integration/  межсервисные integration tests
tests/e2e/          opt-in Docker и Kind E2E проверки OMS5
```

## Integration tests

Запускать из корня workspace через virtualenv:

```powershell
./platform/scripts/test_integration.ps1
```

Скрипт использует `.venv/Scripts/python.exe` и по умолчанию запускает `unittest discover -s platform/tests/integration`.

## E2E tests

Инфраструктурные проверки OMS5 находятся в `platform/tests/e2e`. Сценарии разделены на независимые тесты и по умолчанию пропускаются. Docker-тесты поднимают изолированный compose-стенд и удаляют его после прогона; Kind-тесты проверяют уже развёрнутый стенд и удаляют созданные сущности. Команды и переменные описаны в `platform/tests/e2e/README.md`, правило выбора прогона — в `AGENTS.md` в корне workspace.

## OpenAPI и Postman

Источник истины: service-owned `OMS*/api/openapi.yaml`.
Реестр семейств, plane и major: `platform/contracts/api_resource_registry.yaml`.
Пути к спецификациям сервисов: `platform/contracts/spec-sources.yaml`.

Platform собирает четыре файла:

- `platform/contracts/openapi_oms_public.json`;
- `platform/contracts/openapi_oms_ops.json`;
- `platform/contracts/postman_oms_public_collection.json`;
- `platform/contracts/postman_oms_ops_collection.json`.

Собрать из корня workspace. Локальные серверы — стандарт для разработки и тестовых окружений:

```powershell
.\.venv\Scripts\python.exe platform/scripts/generate_openapi_bundles.py --local
```

Production servers включаются сознательно:

```powershell
.\.venv\Scripts\python.exe platform/scripts/generate_openapi_bundles.py --production
```

Команды вызывают интерпретатор workspace virtualenv напрямую. Активировать venv не обязательно. Глобальный `python` может не содержать `pytest` и `pyyaml`.

Проверка:

```powershell
.\.venv\Scripts\python.exe platform/scripts/validate_api_registry.py
.\.venv\Scripts\python.exe -m pytest platform/tests/unit -q
```

Переходные файлы `openapi_oms_microservices.json` и `postman_oms_microservices_collection.json` остаются baseline до завершения миграции и в сборке public/ops не участвуют.

## Основные документы

- `docs/K8S_FULL_SETUP.md` - развёртывание, смена секретов, очистка и правила остановки Kubernetes/kind.
- `docs/K8S_OPERATIONS.md` - повседневные операции, проверки API и сети, постоянные данные и диагностика.
- `docs/NODE_RED_KIND_SETUP.md` - установка Node-RED и подключение к kind.
- `docs/NODE_RED_PROBLEM_EVENTS_DASHBOARD.md` - панель problem events в Node-RED.
- `docs/PROBLEM_EVENT_WORKERS_PRODUCTION_RUNBOOK.md` - production-развертывание workers OMS3/OMS4.
- `docs/AUDIT_PIPELINE.md` - Kafka topic, consumer, OpenSearch, ISM, replay и алерты audit-событий.
- `docs/OPENSEARCH_RUNBOOK.md` - эксплуатация OpenSearch, поиск, Dashboards, ISM и диагностика.
- `docs/POSTMAN_OPENAPI_WORKFLOW.md` - OpenAPI и Postman workflow.
- `docs/SWAGGER_UPDATE_GUIDE.md` - публикация OpenAPI в Swagger UI.
- `docs/API_VERSIONING_AND_REPO_COMMITS.md` - API versioning и multi-repo workflow.
- `docs/ARCHITECTURAL_DESIGN.md` - архитектурное описание платформы.
- `docs/OPENLENS_GUIDE.md` - OpenLens/Freelens для kind-кластера.
- `docs/kafka_interservice_sequence.puml` - Kafka topic inventory and interservice flows for OMS1-OMS5.

## Хранимые домены в БД сервисов

| Сервис   | Домены                                                                                                                                                      | Таблицы / модели                                                                                                                                                                                                                                                                                       |
| -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **OMS1** | Аутентификация, роли и доступ, операторская занятость, внешние membership, проекция доступа из OMS2                                                         | `users`, `user_login_methods`, `service_clients`, `operator_positions`, `operator_employment_periods`, `operator_position_assignments`, `external_organization_memberships`, `access_role_assignments`, `access_event_inbox`, `access_consumer_state`                                                  |
| **OMS2** | People master data, имена и merge, контакты, адреса/гео, документы и идентификаторы, performer profile и занятость, shift facts из OMS5, outbox/idempotency | `Address`, `Person`, `PersonContact`, `PersonAddress`, `PersonDocument`, `PersonIdentifier`, `PersonNameHistory`, `PersonMerge`, `PerformerProfile`, `PerformerWorkPeriod`, `PerformerEngagementTypeChange`, `PerformerShiftFact`, `OperationsEventInbox`, `IntegrationOutbox`, `ApiIdempotencyRecord` |
| **OMS3** | Report tasks, problem events, audit outbox, dedup shift status                                                                                              | `report_tasks`, `problem_events`, `problem_event_actions`, `problem_event_outbox`, `audit_outbox`, `processed_shift_status_events`                                                                                                                                                                     |
| **OMS4** | Email-шаблоны и доставки, problem events, audit outbox, dedup shift status                                                                                  | `notification_templates`, `notification_deliveries`, `problem_events`, `problem_event_actions`, `problem_event_outbox`, `audit_outbox`, `processed_shift_status_events`                                                                                                                                |
| **OMS5** | Клиенты и объекты, смены и FSM, офферы и назначения, табели, проекция исполнителя из OMS2, outbox/inbox                                                     | `client_node_types`, `clients`, `performers`, `shifts`, `shift_status_history`, `offer_campaigns`, `shift_offers`, `shift_offer_views`, `shift_assignments`, `timesheets`, `person_event_inbox`, `person_consumer_state`, `operations_outbox`                                                          |

Ключевые уточнения:

- **OMS2 — master data** для Person, документов, идентификаторов, адресов и performer profile.
- **OMS5 `performers`** — не master data, а локальная проекция из OMS2 `people.performer.v1`.
- **OMS2 `PerformerShiftFact`** — проекция фактов смен из OMS5 `operations.performer.v1`.
- **OMS3 и OMS4** имеют каждый свою локальную схему problem events/audit; это не общая БД.
- **OMS3** хранит метаданные отчётов в `report_tasks`; сами XLSX-файлы лежат на диске/PVC, не в PostgreSQL.
- **OMS5** — master для clients, shifts, offers, assignments, timesheets. `Operations Store` — слишком узкий ярлык: там ещё клиенты, офферы и табели.

Служебные `schema_migrations` / `django_migrations` не считаю бизнес-доменами.