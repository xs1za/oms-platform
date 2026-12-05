# Workflow: OpenAPI и Postman collection

Актуальный workflow использует service-owned фрагменты и два exposure plane:

- `platform/contracts/api_resource_registry.yaml` - владельцы, версии и plane.
- `platform/contracts/spec-sources.yaml` - пути к `api/openapi.yaml` сервисов.
- `platform/contracts/openapi_oms_public.json` - public bundle.
- `platform/contracts/openapi_oms_ops.json` - ops bundle.
- `platform/contracts/postman_oms_public_collection.json` - public collection.
- `platform/contracts/postman_oms_ops_collection.json` - ops collection.
- `platform/scripts/generate_openapi_bundles.py` - сборка из фрагментов.

```powershell
python platform/scripts/generate_openapi_bundles.py
python platform/scripts/generate_openapi_bundles.py --local
```

`--local` заменяет production servers на `http://api.oms.test` и `http://ops.oms.test`.

Старые файлы `openapi_oms_microservices.json` и `postman_oms_microservices_collection.json` остаются как переходный baseline до завершения миграции.

## Главный принцип

Source of truth распределён: команда владеет `api/openapi.yaml` своего сервиса, а platform собирает и валидирует public/ops bundles.

`platform/contracts/postman_oms_microservices_collection.json` - сценарная Postman collection, которая хранит examples, mock responses, scripts и удобную структуру папок.

## Что менять в OpenAPI

Меняйте `platform/contracts/openapi_oms_microservices.json`, если изменились:

- URL endpoint;
- HTTP method;
- request body;
- JSON Schema;
- response schema;
- status codes;
- API description;
- request examples, которые должны быть источником истины.

Именно из OpenAPI Postman корректно отображает `Body -> Schema`.

## Что менять в Postman collection

Меняйте `platform/contracts/postman_oms_microservices_collection.json`, если нужно изменить:

- Postman examples для mock server;
- test scripts;
- pre-request scripts;
- collection variables;
- порядок или названия папок;
- сценарии вроде async polling;
- mock-specific responses.

Не используйте collection как source of truth для JSON Schema. Postman не гарантирует отображение таких схем в UI `Body -> Schema` для обычной collection.

## Порядок внесения изменений

1. Измените API-контракт в `platform/contracts/openapi_oms_microservices.json`.
2. Если нужны новые examples/scripts, добавьте или поправьте их в `platform/contracts/postman_oms_microservices_collection.json`.
3. Запустите генератор в обычном overlay-режиме. При изменении контракта добавьте `--refresh-responses`, чтобы сохранённые примеры ответов совпали со схемами:

```powershell
python platform/scripts/generate_postman_collection.py --refresh-responses
```

4. Проверьте JSON-файлы:

```powershell
python -m json.tool platform/contracts/openapi_oms_microservices.json > $null
python -m json.tool platform/contracts/postman_oms_microservices_collection.json > $null
```

5. Импортируйте или обновите файлы в Postman.

## Как работает генератор

`platform/scripts/generate_postman_collection.py` берет:

- схемы, описания и request examples из `platform/contracts/openapi_oms_microservices.json`;
- examples, mock responses, scripts и структуру из `platform/contracts/postman_oms_microservices_collection.json`.

После генерации:

- `request.description` в collection обновляется из OpenAPI;
- JSON Schema добавляется в описание request;
- raw JSON body получает пример из OpenAPI;
- existing examples и scripts сохраняются.
- OpenAPI operations, которых нет в collection, добавляются автоматически;
- операции, которых больше нет в OpenAPI, удаляются из collection;
- каждый путь OpenAPI должен попасть ровно в одну папку сервиса; health-пути проверяются по `x-postman-services`. При нарушении генератор завершается с ошибкой;
- дубли по `method + path` удаляются с учетом того, что `{taskId}` и `{{reportTaskId}}` считаются одним path-параметром;
- path-параметры существующих запросов пересобираются из OpenAPI, поэтому `{{param}}` не остается;
- имя каждого запроса начинается с кода сервиса `OMSx`, например `OMS1 user token (username or verified phone)`; QA ID в имя не входит;
- security-заголовки добавляются и перезаписываются из `security` операции: `bearerAuth` → `Bearer {{access_token}}`, `serviceTokenAuth` → `{{oms2_service_secret}}`, `internalServiceTokenAuth` → `{{oms5_internal_service_secret}}`;
- в URL добавляются только обязательные query-параметры; необязательные фильтры остаются в OpenAPI как документация.

Точные имена запросов для шагов QA перечислены в `platform/docs/qa/OMS-API-FULL-FLOW_QA.md` в блоках кода.

## Режимы генерации

### Overlay-режим

Используйте по умолчанию, когда `platform/contracts/postman_oms_microservices_collection.json` уже существует и в нем есть ручные Postman-сценарии, examples, mock responses или scripts.

```powershell
python platform/scripts/generate_postman_collection.py
```

Полная форма команды:

```powershell
python platform/scripts/generate_postman_collection.py `
  --openapi platform/contracts/openapi_oms_microservices.json `
  --overlay platform/contracts/postman_oms_microservices_collection.json `
  --output platform/contracts/postman_oms_microservices_collection.json
```

Этот режим:

- берет API-контракт из OpenAPI;
- сохраняет ручные Postman examples/scripts/mock responses из overlay collection;
- добавляет отсутствующие requests из OpenAPI;
- удаляет дубли endpoint-ов.

### From-scratch режим

Используйте, если нужно создать `platform/contracts/postman_oms_microservices_collection.json` с нуля только из OpenAPI.

```powershell
python platform/scripts/generate_postman_collection.py `
  --from-scratch `
  --openapi platform/contracts/openapi_oms_microservices.json `
  --output platform/contracts/postman_oms_microservices_collection.json
```

Этот режим:

- игнорирует `--overlay`;
- создает базовую Postman collection v2.1;
- добавляет service folders `OMS1`-`OMS5`;
- добавляет requests, descriptions, JSON body examples и mock-ready response examples из OpenAPI;
- добавляет переменные `oms1_base_url`-`oms5_base_url` (все указывают на `http://oms.local`), `access_token`, `service_token`, `oms2_service_secret`, `oms5_internal_service_secret` и переменные для path-параметров.

Ограничение: from-scratch режим не может восстановить ручные Postman scripts, сложные сценарии polling и custom mock examples, если они не описаны в OpenAPI. Для сохранения таких вещей используйте overlay-режим.

## Проверка после генерации

```powershell
python -m json.tool platform/contracts/openapi_oms_microservices.json > $null
python -m json.tool platform/contracts/postman_oms_microservices_collection.json > $null
python -m compileall -q platform/scripts
```

## Почему два файла

OpenAPI нужен для строгого API-контракта и корректного отображения `Body -> Schema` в Postman.

Postman Collection нужна для рабочих сценариев, mocks и scripts.

## Плюсы такого разделения

- OpenAPI остается чистым контрактом.
- Postman collection сохраняет удобные сценарии тестирования.
- Можно создавать mock server на основе examples.
- Можно генерировать collection повторно без потери scripts/examples.

## Минусы

- Есть два файла.
- Нужно соблюдать порядок изменений.
- После изменения OpenAPI нужно запускать генератор.

## Рекомендуемое правило

Если вопрос касается контракта API - сначала меняйте OpenAPI.

Если вопрос касается поведения Postman - меняйте collection.

После любых изменений запускайте генератор и проверку JSON.

## QA-коллекции

Коллекции для генерации тестовых данных и других QA-сценариев, которые не описывают контракт OMS, храните отдельно в `platform/docs/qa/` и импортируйте в Postman как самостоятельную коллекцию.

Пример: `platform/docs/qa/postman_problem_event_demo_collection.json` — три запроса, которые публикуют битые `operations.shift.status_changed` через HTTP API AKHQ.

Не добавляйте такие запросы в `platform/contracts/postman_oms_microservices_collection.json`:

- генератор `platform/scripts/generate_postman_collection.py` удаляет requests, которых нет в OpenAPI;
- проверка folder coverage требует, чтобы каждый request лежал в папке сервиса и соответствовал OpenAPI;
- запросы к AKHQ не являются частью API-контракта OMS и не должны попадать в contract/mock collection.
