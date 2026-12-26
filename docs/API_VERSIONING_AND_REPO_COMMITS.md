# API versioning and multi-repo commit guide

Документ описывает правила версионирования API и рекомендуемые коммиты для выбранной схемы `Multi-Repo`: каждая команда владеет отдельным репозиторием сервиса и его OpenAPI-фрагментом, а platform repo собирает из фрагментов общие public/ops контракты и хранит инфраструктуру.

## Репозитории

Рекомендуемые GitHub repositories:

- `oms-platform` - реестр API, сборка public/ops OpenAPI и Postman, общие Kubernetes манифесты, генераторы и документация.
- `oms1-auth-service` - OMS1 Auth Service.
- `oms2-employee-service` - OMS2 Employee Service.
- `oms3-report-service` - OMS3 Report Service.
- `oms4-notification-service` - OMS4 Notification Service.
- `oms5-operations-service` - OMS5 Operations Service.
- `oms-pwa` - PWA исполнителя.

## Ownership

- Команда сервиса меняет только свой service repo.
- Команда PWA меняет только репозиторий `oms-pwa`.
- Команда platform меняет `oms-platform`.
- Источник истины для операций API — service-owned `OMS*/api/openapi.yaml`. Platform собирает из них `openapi_oms_public.json` и `openapi_oms_ops.json`.
- Изменение public API без обновления service-owned `api/openapi.yaml` и пересборки bundles запрещено.

## Версионирование API

### Формат

Клиент видит только major версию семейства:

```text
/v<major>/<family>/...
```

Major хранится в реестре:

```text
platform/contracts/api_resource_registry.yaml -> families.<family>.major
```

Сейчас все семейства имеют `major: 1`. Полная SemVer-версия в URL не публикуется.

### MAJOR

Major повышается при breaking changes для конкретного семейства:

- удален endpoint;
- изменен URL или HTTP method;
- обязательное поле добавлено в request;
- поле удалено из response;
- тип поля изменен;
- response status изменен несовместимо;
- изменена схема авторизации.

Порядок для нового major:

1. Расширить `validate_api_registry.py`, который сейчас допускает только `major: 1`.
2. В `api_resource_registry.yaml` повысить `major` и добавить новые `public_prefixes` вида `/v2/...`.
3. Обновить пути в service-owned `OMS*/api/openapi.yaml`.
4. Добавить маршруты Gateway для нового prefix.
5. Пересобрать public/ops bundles и Postman collections.

Старый major остается доступен до окончания окна deprecation. Для первого breaking-релиза окно deprecation по умолчанию равно 0.

### MINOR

Major не меняется при backward-compatible изменениях:

- добавлен новый endpoint;
- добавлено необязательное поле request/response;
- добавлен новый response code без удаления старого поведения;
- добавлен новый enum value, если клиенты готовы к неизвестным значениям;
- добавлен новый service-specific health endpoint.

URL остается `/v<major>/...`, пересобираются bundles и collections.

### PATCH

Major не меняется при изменениях без изменения поведения API:

- исправление описаний;
- исправление examples;
- исправление Postman scripts/mock examples;
- уточнение документации;
- исправление неиспользуемых schemas без изменения requests/responses.

### Версия bundle

`info.version` в `openapi_oms_public.json` и `openapi_oms_ops.json` — служебная версия bundle, а не версия API для клиента. Ее задает `platform/scripts/generate_openapi_bundles.py`, сейчас `1.0.0`. Сгенерированные JSON не редактируются вручную. Версия API для клиента определяется `families.<family>.major` в реестре.

## Доменные версии и API/Ops контуры

Публичный API строится по схеме `/<major>/<family>/...`. Major принадлежит семейству API, а не сервису. Начальная версия всех семейств — `1`.

```text
Production API: https://api.oms.it-spectr.com/v1/...
Staging API:    https://api.stg.oms.it-spectr.com/v1/...
Dev/Kind API:   http://api.oms.test/v1/...

Production Ops: https://ops.oms.it-spectr.com/v1/...
Staging Ops:    https://ops.stg.oms.it-spectr.com/v1/...
Dev/Kind Ops:   http://ops.oms.test/v1/...
```

Источник истины по семействам, владельцам, major, exposure plane и backend prefixes:

```text
platform/contracts/api_resource_registry.yaml
```

Сервисные команды владеют фрагментами `api/openapi.yaml` в своих репозиториях. Platform собирает из них два независимых контракта:

- `platform/contracts/openapi_oms_public.json` — только `plane: public`;
- `platform/contracts/openapi_oms_ops.json` — только `plane: ops`.

Пути к фрагментам и ref заданы в:

```text
platform/contracts/spec-sources.yaml
```

`openapi_oms_microservices.json` и `postman_oms_microservices_collection.json` — переходный baseline. Они не участвуют в сборке public/ops bundles, и новые изменения в них не вносятся. Исключение по использованию: `postman_oms_microservices_collection.json` остаётся источником запроса `OMS1 service token` (AUTH-05) для внутреннего `/auth/service-token`.

Примеры семейств:

| Семейство                     | Владелец | Plane  | Префиксы (`public_prefixes`)                                                                       |
| ----------------------------- | -------- | ------ | -------------------------------------------------------------------------------------------------- |
| `auth`                        | OMS1     | public | `/v1/auth`                                                                                         |
| `identity`                    | OMS1     | ops    | `/v1/users`, `/v1/role-assignments`, `/v1/operator-employment-periods`, `/v1/external-memberships` |
| `people`                      | OMS2     | public | `/v1/people`, `/v1/work-periods`                                                                   |
| `reporting`                   | OMS3     | public | `/v1/report-tasks`                                                                                 |
| `report_problem_events`       | OMS3     | ops    | `/v1/reports/problem-events`                                                                       |
| `notifications`               | OMS4     | public | `/v1/notifications`                                                                                |
| `notification_problem_events` | OMS4     | ops    | `/v1/notifications/problem-events`                                                                 |
| `performers`                  | OMS5     | internal | `/v1/performers` (не публикуется)                                                                  |
| `scheduling`                  | OMS5     | public | `/v1/shifts`, `/v1/shift-offers`                                                                   |
| `clients`                     | OMS5     | public | `/v1/clients`                                                                                      |
| `timesheets`                  | OMS5     | public | `/v1/timesheets`                                                                                   |
| `operations`                  | OMS5     | ops    | `/v1/operations`                                                                                   |

Семейство `performers` имеет `plane: internal`: путь остаётся в registry для описания владельца и контракта, но не попадает в public/ops bundles и не маршрутизируется Gateway. Публичный `GET /v1/performers/{performerId}` удалён по `INFRA-SEC-0002`; чтение проекции выполняется внутри кластера через OMS5 `/internal/performers/*`.

Gateway переписывает публичный prefix во внутренний backend prefix. Вложенные пути наследуют major и plane своего семейства. Внутренние префиксы заданы в `api_resource_registry.yaml -> internal_prefixes`: `/internal/performers`, `/internal/shifts`, `/external/assignment-stats`, `/auth/service-token`, `/auth/verify`, `/v1/internal`, `/v1/external`, `/v1/auth/service-token`, `/v1/auth/verify`, `/oms1/health`–`/oms5/health`, `/metrics`.

Major в URL определяется реестром и меняется только для затронутого семейства.

## Contract-first workflow

1. Создать branch в service repo и изменить `OMS*/api/openapi.yaml`.
2. Если меняются владелец, plane, major, публичный или backend prefix, обновить `platform/contracts/api_resource_registry.yaml`. Если меняется путь к спецификации или ref, обновить `platform/contracts/spec-sources.yaml`.
3. В platform workspace пересобрать public/ops bundles и Postman collections в локальном режиме:

```powershell
.\.venv\Scripts\python.exe platform/scripts/generate_openapi_bundles.py --local
```

Локальные servers `http://api.oms.test` и `http://ops.oms.test` — стандарт для разработки, тестовых окружений и Kind. Production servers включаются сознательно через `--production`; production bundle в репозиторий не коммитится.

4. Проверить реестр, JSON и unit-тесты:

```powershell
.\.venv\Scripts\python.exe platform/scripts/validate_api_registry.py
.\.venv\Scripts\python.exe -m json.tool platform/contracts/openapi_oms_public.json > $null
.\.venv\Scripts\python.exe -m json.tool platform/contracts/openapi_oms_ops.json > $null
.\.venv\Scripts\python.exe -m json.tool platform/contracts/postman_oms_public_collection.json > $null
.\.venv\Scripts\python.exe -m json.tool platform/contracts/postman_oms_ops_collection.json > $null
.\.venv\Scripts\python.exe -m pytest platform/tests/unit -q
```

5. Открыть PR в service repo. В `oms-platform` подготовить отдельный PR с реестром и пересобранными файлами. Если спецификация еще не в `main`, проверить сборку через `api-bundles` с нужным `omsN_ref`.
6. После принятия platform PR и фиксации спецификации команда сервиса реализует поведение в коде.
7. Platform repo обновляет deployment manifests или docs, если изменились ports, env vars, probes или Gateway API routes.

`api-bundles` workflow пересобирает bundles из `main` всех репозиториев и падает, если закоммиченные файлы расходятся со спецификациями.

## Kafka и task queue boundaries

Kafka events в `platform/contracts` и service docs трактуются как domain/integration events, а не как команды на выполнение работы.

Используйте Kafka для:

- публикации фактов, которые уже произошли;
- независимых consumer groups;
- replay/audit;
- fan-out между сервисами.

Не используйте Kafka как универсальную замену task queue. Для командных jobs с retry, delayed retry, DLQ и обработкой одним worker используйте RabbitMQ как shared command queue и lightweight Python workers без Celery.

Для Kafka consumer-ов, которые обрабатывают domain events, действуют отдельные правила:

- consumer должен быть идемпотентным по `event_id`;
- основной Kafka topic не используется как бесконечное хранилище долгоживущих бизнес-ошибок;
- при временной технической ошибке событие должно быть сохранено в `problem_events`, а повторная обработка должна планироваться через RabbitMQ DLX/TTL retry queues;
- при бизнес-ошибке, требующей действий операционного отдела, событие должно быть сохранено в `problem_events` со статусом `pending`;
- при ошибке контракта событие должно быть сохранено в `problem_events` со статусом `dlq`;
- Kafka offset основного topic можно коммитить только после безопасного сохранения проблемного события в `problem_events`;
- RabbitMQ-сообщение retry/reprocess должно содержать только `problem_event_id`, а полный payload хранится в `problem_events`.

Реализованный пример для смен:

- `OMS5` публикует Kafka event `operations.shift.status_changed` после успешного валидного перехода статуса смены;
- Kafka key события: `shift_id`, чтобы сохранить порядок событий по одной смене внутри partition;
- `OMS3` слушает событие и помечает report cache по `shift_id` как stale;
- `OMS4` слушает событие и принимает решение о необходимости уведомления;
- `OMS3` и `OMS4` используют `problem_events` для ошибок обработки Kafka-событий;
- автоматический retry для технических ошибок выполняется через RabbitMQ DLX/TTL queues: `5m -> 15m -> 1h`;
- после неуспешной попытки через `1h` событие переводится в `manual_review`;
- бизнес-ошибки, например `store_not_found`, переводятся в `pending`;
- ошибки контракта, например неподдерживаемый `schema_version`, переводятся в `dlq`;
- операционный доступ к problem events предоставляется через admin endpoints; на стендах используется Bearer JWT с ролью `manager`, `supervisor` или `administrator`, `X-Operational-Role: operations` допускается только при `APP_ENV=local` и `OPS_AUTH_MODE=local_header`.

RabbitMQ topology для problem events:

| Exchange / Queue                    | Назначение                                                                   |
| ----------------------------------- | ---------------------------------------------------------------------------- |
| `problem-events.retry.exchange`     | Direct exchange для публикации retry-сообщений                               |
| `problem-events.reprocess.exchange` | Direct exchange для сообщений повторной обработки                            |
| `problem-events.retry.5m`           | TTL queue на 5 минут с DLX в `problem-events.reprocess.exchange`             |
| `problem-events.retry.15m`          | TTL queue на 15 минут с DLX в `problem-events.reprocess.exchange`            |
| `problem-events.retry.1h`           | TTL queue на 1 час с DLX в `problem-events.reprocess.exchange`               |
| `problem-events.reprocess`          | Очередь автоматической повторной обработки после TTL                         |
| `problem-events.reprocess.manual`   | Очередь ручной повторной обработки после действия операционного пользователя |

RabbitMQ delayed message exchange plugin не используется. Задержка retry реализуется только через dead-letter exchange + TTL queues.

Для текущего MVP RabbitMQ добавляется как shared platform component для production-like background jobs: отправка email с retry, построение тяжелых отчетов, импорт/экспорт файлов, webhook processing или другие задачи, где потеря команды влияет на бизнес-сценарий.

Рекомендуемая эволюция после подтверждения бизнес-гипотезы:

| Этап                             | Решение                                                          | Обоснование                                                                            |
| -------------------------------- | ---------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| Учебный прототип                 | Kafka only                                                       | Меньше инфраструктуры, достаточно для domain events                                    |
| MVP в production-like окружении  | Kafka + явные границы command tasks в коде                       | Не усложняем систему до появления реальной нагрузки, но не смешиваем events и commands |
| Первые критичные background jobs | RabbitMQ + lightweight workers                                   | Получаем retry, delayed retry, DLQ и one-worker processing без Celery runtime          |
| Рост нагрузки                    | Раздельное масштабирование API, workers, Kafka consumers         | API остается быстрым, фоновые задачи масштабируются отдельно                           |
| Зрелый продукт                   | Observability, DLQ tooling, idempotency keys, worker autoscaling | Снижаем операционные риски и стоимость сопровождения                                   |

Сравнение вариантов:

| Вариант                        | Плюсы                                                                            | Минусы                                                                                  |
| ------------------------------ | -------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| Kafka для всего                | Простая инфраструктура на старте; replay/audit; fan-out                          | Неестественная модель для commands; retry/DLQ придется строить самостоятельно           |
| RabbitMQ                       | Хорошая command queue; acknowledgements; routing; DLQ                            | Еще один broker в эксплуатации                                                          |
| Lightweight workers + RabbitMQ | Прозрачная реализация без Celery; явный контроль retry/DLQ; меньше runtime-магии | Retry/backoff/DLQ нужно реализовать дисциплинированно в worker code и RabbitMQ topology |
| Celery + RabbitMQ              | Готовые retry/backoff patterns                                                   | Не выбран для MVP, добавляет Celery runtime и task-signature discipline                 |

Правило для PR: если изменение добавляет командную background task, PR должен явно указать RabbitMQ queue, retry/DLQ поведение и worker ownership.

Правило для PR: если изменение добавляет Kafka consumer, PR должен явно указать идемпотентность, обработку ошибок, `problem_events` поведение и влияние на commit Kafka offset.

## Task codes

Для задач, инструкций, тест-кейсов, pull requests и коммитов используется единый формат кода:

```text
{PROJECT}-{AREA}-{NNNN}
```

Где:

- `PROJECT` - сервис или область владения;
- `AREA` - тип задачи;
- `NNNN` - номер внутри пары `PROJECT + AREA`.

Коды проектов:

| Код     | Назначение                                                        |
| ------- | ----------------------------------------------------------------- |
| `OMS1`  | OMS1 Auth Service                                                 |
| `OMS2`  | OMS2 Employee Service                                             |
| `OMS3`  | OMS3 Report Service                                               |
| `OMS4`  | OMS4 Notification Service                                         |
| `OMS5`  | OMS5 Operations Service                                           |
| `PWA`   | PWA исполнителя                                                   |
| `OMS`   | Общие кросс-сервисные задачи и epics                              |
| `INFRA` | Инфраструктура: Kafka, RabbitMQ, Kubernetes, Gateway API, brokers |
| `QA`    | Тест-планы и тест-кейсы                                           |
| `DOC`   | Документация, инструкции, OpenAPI/Postman                         |

Коды областей:

| Код     | Назначение                                                          |
| ------- | ------------------------------------------------------------------- |
| `INT`   | Интеграции, Kafka events, producer/consumer, межсервисные контракты |
| `BACK`  | Backend business logic                                              |
| `ADMIN` | Admin endpoints и операционные функции                              |
| `OPS`   | Эксплуатация, стенды, deployment, topology                          |
| `API`   | OpenAPI, Postman, API contracts                                     |
| `FE`    | Frontend applications and client-side user interfaces               |
| `QA`    | Тестирование                                                        |
| `FIX`   | Исправление дефектов                                                |
| `SEC`   | Безопасность и доступы                                              |

Примеры кодов для текущей инициативы:

| Код               | Название                                                                    |
| ----------------- | --------------------------------------------------------------------------- |
| `OMS-INT-0001`    | Epic: интеграция событий изменения статуса смены                            |
| `OMS5-INT-0001`   | Kafka-событие изменения статуса смены в OMS5                                |
| `OMS3-INT-0001`   | Consumer `operations.shift.status_changed` в OMS3 и stale report cache      |
| `OMS4-INT-0001`   | Consumer `operations.shift.status_changed` в OMS4 и решение по уведомлениям |
| `OMS3-ADMIN-0001` | `problem_events` и admin endpoints в OMS3                                   |
| `OMS4-ADMIN-0001` | `problem_events` и admin endpoints в OMS4                                   |
| `OMS-ADMIN-0001`  | Problem events: PostgreSQL, API и журнал ручных действий                    |
| `OMS-ADMIN-0002`  | Problem events: асинхронная обработка, audit pipeline и ретенция            |
| `OMS-ADMIN-0003`  | Консоль problem events: курсорная пагинация, карточка и статусы действий    |
| `OMS3-INT-0002`   | Retry/reprocess Kafka-событий через RabbitMQ в OMS3                         |
| `OMS4-INT-0002`   | Retry/reprocess Kafka-событий через RabbitMQ в OMS4                         |
| `INFRA-OPS-0001`  | RabbitMQ DLX/TTL topology для `problem_events`                              |
| `DOC-API-0001`    | OpenAPI/Postman для `problem_events`                                        |
| `QA-INT-0001`     | Тест-план Kafka-события изменения статуса смены                             |
| `QA-INT-0002`     | Тест-план retry/pending/DLQ для problem events                              |
| `QA-OPS-0001`     | Тест-кейсы RabbitMQ DLX/TTL topology                                        |
| `QA-ADMIN-0001`   | Тест-кейсы admin endpoints `problem_events`                                 |

Если GitHub Issue затрагивает несколько сервисов, предпочтительно разбить ее на сервисные задачи и инфраструктурную задачу. Если дробление временно нецелесообразно, используйте общий код `OMS-*` и перечислите сервисные коды в разделе связей.

Формат заголовка GitHub Issue:

```text
[OMS5-INT-0001][back/integration] Kafka-событие изменения статуса смены в OMS5
```

Формат блока связей:

```markdown
### Связанные задачи

- Epic: `OMS-INT-0001`
- Service tasks: `OMS3-INT-0001`, `OMS4-INT-0001`
- Infra: `INFRA-OPS-0001`
- Contract: `DOC-API-0001`
- QA: `QA-INT-0002`, `QA-OPS-0001`, `QA-ADMIN-0001`
```

Формат ссылки в коммите:

```text
Refs: OMS5-INT-0001
```

## Branch naming

Для platform:

```text
contract/oms3-report-task-download
chore/k8s-pvc-oms2-postgres
docs/swagger-update-guide
```

Для service repos:

```text
feature/report-task-download
fix/health-trailing-slash
chore/k8s-probes
```

## Commit style

Используем Conventional Commits:

```text
<type>(<scope>): <summary>
```

Типы:

- `feat` - новая функциональность.
- `fix` - исправление бага.
- `chore` - инфраструктура, build, зависимости, k8s без изменения business behavior.
- `docs` - документация.
- `test` - тесты.
- `refactor` - изменение кода без изменения поведения.
- `contract` - изменение API-контракта в platform repo.

## GitHub Issues и pull requests

1. Создай issue в репозитории команды-владельца. Платформенные и общие задачи создавай в `oms-platform`.
2. Добавь issue в GitHub Project `Platform` до начала работы.
3. В теле PR укажи `Closes #<number>` для каждой issue, которая должна закрыться после merge. Для нескольких задач используй отдельную строку на каждую issue.
4. Используй `Refs #<number>`, если PR связан с issue, но не должен её закрывать. Укажи причину: baseline, superseded-задача или отдельный этап.
5. Workflows `Pull request merged` и `Item closed` работают только с items, которые добавлены в Project. PR и issue вне Project не влияют на статус.
6. После merge проверь состояние issue `CLOSED` и статус item `Done`. При сбое automation закрой issue и обнови статус вручную.
7. Не публикуй секцию `Commit` в теле GitHub issue. Commit-сообщения остаются в локальном MD-файле задачи и в commit.

## Pull request checklist

Общие проверки:

- Issue добавлен в GitHub Project `Platform`.
- PR содержит `Closes #N` для каждой закрываемой issue или `Refs #N` с указанной причиной.
- После merge issue закрыта, а Project item переведён в `Done`.

Для platform PR:

- При изменении семейства обновлен `platform/contracts/api_resource_registry.yaml`.
- При изменении путей или ref обновлен `platform/contracts/spec-sources.yaml`.
- `python platform/scripts/generate_openapi_bundles.py --local` выполнен, public/ops bundles и Postman collections с локальными servers закоммичены.
- `python platform/scripts/validate_api_registry.py` прошел.
- `python -m pytest platform/tests/unit -q` прошел.
- `python -m json.tool` прошел для public/ops bundles и collections.
- Для breaking change повышен `families.<family>.major`, добавлены новые префиксы и Gateway routes.
- Если изменились k8s manifests, выполнен `kubectl apply --dry-run=client`.
- Сгенерированные JSON не редактировались вручную.

Для service PR:

- Реализация соответствует service-owned `api/openapi.yaml` и собранному public/ops контракту.
- Health endpoints работают.
- Docker image собирается.
- K8s manifests валидны.
- README сервиса обновлен.
