# Workflow: OpenAPI и Postman collection

Актуальный workflow использует service-owned фрагменты и два exposure plane:

- `platform/contracts/api_resource_registry.yaml` — владельцы семейств, major, plane и префиксы.
- `platform/contracts/spec-sources.yaml` — пути к `api/openapi.yaml` сервисов.
- `platform/contracts/openapi_oms_public.json` — public bundle.
- `platform/contracts/openapi_oms_ops.json` — ops bundle.
- `platform/contracts/postman_oms_public_collection.json` — public collection.
- `platform/contracts/postman_oms_ops_collection.json` — ops collection.
- `platform/scripts/generate_openapi_bundles.py` — сборка bundles и collections из фрагментов.

Команды выполняются из корня workspace. Локальные серверы — стандарт для разработки и тестовых окружений; production включается сознательно.

С ключом `--local` (режим по умолчанию) серверы в bundles будут `http://api.oms.test` и `http://ops.oms.test`:

```powershell
.\.venv\Scripts\python.exe platform/scripts/generate_openapi_bundles.py --local
```

С ключом `--production` серверы будут `https://api.oms.it-spectr.com` и `https://ops.oms.it-spectr.com`:

```powershell
.\.venv\Scripts\python.exe platform/scripts/generate_openapi_bundles.py --production
```

`--production` меняет только `servers` в OpenAPI bundles. Переменные `api_base_url` и `ops_base_url` в Postman collections всегда указывают на `http://api.oms.test` и `http://ops.oms.test`; для другого окружения задайте их в Postman environment.

Старые файлы `openapi_oms_microservices.json` и `postman_oms_microservices_collection.json` остаются переходным baseline до завершения миграции. В сборке public/ops bundles они не участвуют. Запрос `OMS1 service token` (AUTH-05) есть только в `platform/contracts/postman_oms_microservices_collection.json`, потому что `/auth/service-token` — внутренний endpoint.

## Главный принцип

Source of truth распределён: команда владеет `api/openapi.yaml` своего сервиса, а platform собирает и валидирует public/ops bundles.

Сгенерированные OpenAPI и Postman файлы не редактируются вручную. Любое изменение контракта начинается в service-owned `api/openapi.yaml`; после пересборки generated files обновляются целиком.

## Что менять в OpenAPI

Меняйте `OMS*/api/openapi.yaml`, если изменились:

- URL endpoint;
- HTTP method;
- request body;
- JSON Schema;
- response schema;
- status codes;
- API description;
- request examples, которые должны быть источником истины.

Если меняются владелец семейства, plane, major, публичный или backend prefix, обновите `platform/contracts/api_resource_registry.yaml`. Если меняется путь к спецификации или ref, обновите `platform/contracts/spec-sources.yaml`.

## Что генерируется в Postman

`generate_openapi_bundles.py` создаёт две collection:

- public использует `{{api_base_url}}` и операции plane `public`;
- ops использует `{{ops_base_url}}` и операции plane `ops`.

В collection попадают:

- папки по `x-oms-api-family`, например `auth`, `people`, `scheduling`;
- имя запроса из `operationId`, например `oms1UserToken`;
- method, URL, `Accept: application/json` и summary операции в поле `description`;
- security-заголовки из OpenAPI: `bearerAuth` → `Authorization: Bearer {{access_token}}`, `serviceTokenAuth` → `X-Service-Token: {{service_token}}` (сырой `OMS2_SERVICE_SECRET`, не JWT);
- обязательные header-параметры из OpenAPI; для `Idempotency-Key` генератор ставит значение `{{$guid}}`, Postman подставляет новый UUID при каждом запросе;
- body в режиме raw JSON из `requestBody.content.application/json`: сначала `example`, затем первый именованный `examples`, затем пример, собранный по схеме;
- path variables в формате `{{param}}` и одноимённые collection variables с пустым значением;
- обязательные query-параметры со значениями из `example`, `default` или схемы;
- сохранённые примеры ответов из `responses`: код, description, `Content-Type`, тело из `example`, `examples` или схемы и `originalRequest`.

Тело запроса и примеры ответов берутся из service-owned `api/openapi.yaml`. Если пример в спецификации неточный, исправляйте его там, а не в generated collection: следующая пересборка заменит файл целиком. Для схем без примеров генератор собирает правдоподобные значения, а рекурсивные схемы обрывает, чтобы не зациклиться.

Test scripts, pre-request scripts и mock responses не переносятся: в OpenAPI для них нет источника. Если нужны сценарии с scripts и mock responses, храните их отдельно, а не правьте generated collection. Исключение — `oms1UserToken`: генератор добавляет script, который сохраняет `access_token` в collection variable и в активное Postman environment. `oms1ServiceToken` в public/ops bundles не попадает: `/v1/auth/service-token` — внутренний endpoint, он есть только в `platform/contracts/postman_oms_microservices_collection.json` (запрос `OMS1 service token`). Его script сохраняет service JWT в `oms2_service_jwt`; это значение не подходит для `X-Service-Token` в OMS5. Другие scripts остаются ручными и пропадут при пересборке. Переменная `internal_service_token` нужна для прямых внутренних вызовов в QA-сценариях; внутренние endpoints в public/ops bundles не попадают.

## Что проверяет Postman v12

Генератор не встраивает OpenAPI-схемы в collection JSON: формат Postman collection не хранит body schema, поэтому при экспорте и импорте типы тела теряются ([обсуждение в Postman Community](https://community.postman.com/t/postman-collection-export-limitations-loss-of-parameters-additional-properties-and-body-schemas/83533)). Схема и коллекция в Postman существуют раздельно:

- **Spec Hub**: валидация спецификации проверяет её синтаксис и governance-правила, но не тела запросов из checked-in коллекций;
- **коллекция, сгенерированная из импортированного OpenAPI**: Postman собирает её отдельно, она не синхронизируется с `postman_oms_public_collection.json` и не заменяет checked-in артефакт.

Тело запроса против контракта проверяйте по самому bundle: `openapi_oms_public.json` и `openapi_oms_ops.json` содержат `requestBody` и полные схемы, поэтому схему нужной операции можно извлечь и проверить тело любым JSON Schema-валидатором, например `jsonschema`.

## Порядок внесения изменений

1. Измените API-контракт в `OMS*/api/openapi.yaml`.
2. При необходимости обновите `api_resource_registry.yaml` или `spec-sources.yaml`.
3. Пересоберите bundles и collections:

```powershell
.\.venv\Scripts\python.exe platform/scripts/generate_openapi_bundles.py --local
```

4. Проверьте реестр, JSON и unit-тесты:

```powershell
.\.venv\Scripts\python.exe platform/scripts/validate_api_registry.py
.\.venv\Scripts\python.exe -m json.tool platform/contracts/openapi_oms_public.json > $null
.\.venv\Scripts\python.exe -m json.tool platform/contracts/openapi_oms_ops.json > $null
.\.venv\Scripts\python.exe -m json.tool platform/contracts/postman_oms_public_collection.json > $null
.\.venv\Scripts\python.exe -m json.tool platform/contracts/postman_oms_ops_collection.json > $null
.\.venv\Scripts\python.exe -m pytest platform/tests/unit -q
```

5. Импортируйте или обновите public/ops collections в Postman.

`api-bundles` workflow запускает `validate_api_registry.py`, пересобирает bundles и collections с `--local` из `main` всех репозиториев и падает, если закоммиченные файлы расходятся со спецификациями. Production-вариант workflow не собирает: production servers включаются только вручную.

## Проверка после генерации

```powershell
.\.venv\Scripts\python.exe platform/scripts/validate_api_registry.py
.\.venv\Scripts\python.exe -m json.tool platform/contracts/openapi_oms_public.json > $null
.\.venv\Scripts\python.exe -m json.tool platform/contracts/openapi_oms_ops.json > $null
.\.venv\Scripts\python.exe -m compileall -q platform/scripts
```

## Почему два контракта

Public и ops разделены по exposure plane. Public bundle попадает на `api.oms.test`, ops bundle — на `ops.oms.test`. Внутренние префиксы из `api_resource_registry.yaml` исключаются из обоих bundles.

`info.version` в каждом bundle — служебная версия bundle, а не версия API; генератор сейчас пишет `1.0.0`. Версия API для клиента определяется `families.<family>.major` в реестре. Сейчас валидатор допускает только `major: 1`; для нового major сначала нужно расширить `validate_api_registry.py`.

## Postman variables

В обеих collection заданы:

- `api_base_url` — `http://api.oms.test`;
- `ops_base_url` — `http://ops.oms.test`;
- `access_token` — пустой, заполняется JWT после выполнения `oms1UserToken`;
- `service_token` — пустой, заполняется сырым `OMS2_SERVICE_SECRET` для заголовка `X-Service-Token`; значение задаётся вручную, это не JWT;
- `internal_service_token` — пустой, равен `OMS5_INTERNAL_SERVICE_SECRET`.

Для production или staging задайте `api_base_url` и `ops_base_url` в Postman environment, не меняя collection.

## QA-коллекции

Коллекции для генерации тестовых данных и других QA-сценариев, которые не описывают контракт OMS, храните отдельно в `platform/docs/qa/` и импортируйте в Postman как самостоятельную коллекцию.

Пример: `platform/docs/qa/postman_problem_event_demo_collection.json` — три запроса, которые публикуют битые `operations.shift.status_changed` через HTTP API AKHQ.

Не добавляйте такие запросы в `postman_oms_public_collection.json` или `postman_oms_ops_collection.json`:

- генератор перезаписывает collections из OpenAPI;
- запросы к AKHQ не являются частью API-контракта OMS.
