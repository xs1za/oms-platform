# OMS API full-flow QA

Руководство для ручной проверки public и ops API OMS1-OMS5, внутренних вызовов, ошибок и межсервисных эффектов.

## Быстрый старт

1. Проверьте Kind-контекст, маршруты Gateway и readiness по разделу 4.1. Не продолжайте при другом контексте.
2. Настройте `OMS2_SERVICE_SECRET` и `OMS5_INTERNAL_SERVICE_SECRET` по разделам 4.3 и 4.4.
3. Импортируйте public и ops коллекции по разделу 6.1.
4. Заполните `api_base_url`, `ops_base_url`, `service_token` и `internal_service_token`; динамические значения вносите по мере получения.
5. Получите пользовательские токены по разделу 7.1. До запуска Postman установите `access_token` в токен администратора; при необходимости переключайте его на токен менеджера или `qa.external.1`. Сохраняйте `user_id_*` после проверки токена через `AUTH-06` (для `user_id_rbac` можно взять ID из SQL в 7.2). `oms2_service_jwt` получите отдельно через `AUTH-05` в S2.
6. Выполняйте шаги S1–S12 по порядку. Для каждого запроса сверяйтесь с матрицей раздела 9.

Если полный reset недоступен, используйте текущие данные и создайте собственные сущности через API. Подставляйте уникальный суффикс прогона в телефоны, email, номера документов и идентификаторов, `personnel_number` и `external_id`; берите реальные ID из ответов и SQL.

## 1. Область проверки

| Сервис | Public-коллекция | Ops-коллекция | Внутренние вызовы | Health QA ID |
| --- | ---: | ---: | ---: | ---: |
| OMS1 Auth Service | 9 | 7 | 2 | 3 |
| OMS2 Employee Service | 22 | 0 | 0 | 3 |
| OMS3 Report Service | 4 | 6 | 0 | 3 |
| OMS4 Notification Service | 9 | 8 | 0 | 3 |
| OMS5 Operations Service | 19 | 5 | 5 | 6 |
| **Всего** | **63** | **26** | **7** | **18** |

Актуальные Postman-коллекции содержат 89 запросов: 63 public и 26 ops. Сценарий также проверяет семь внутренних endpoint-ов прямым вызовом и 18 health QA ID. Итого 114 QA ID, но не 114 запросов Postman.

Внутренние вызовы: AUTH-05, AUTH-06, OPS-09, OPS-17, OPS-20, OPS-21, OPS-22. Их нет в public/ops-коллекциях; вызывайте их через port-forward. Health probes также не входят в коллекции.

Старая `platform/contracts/postman_oms_microservices_collection.json` содержит 66 запросов и остаётся переходным baseline. Не используйте её для текущего ручного прогона: пути и exposure plane расходятся с актуальными public/ops контрактами. Исключение — AUTH-05: запрос `OMS1 service token` есть только в этой коллекции. Импортируйте её отдельно под именем `OMS microservices (legacy)` и выполняйте AUTH-05 из неё либо прямым вызовом по port-forward.

## 2. Артефакты

| Файл | Назначение |
| --- | --- |
| `platform/docs/qa/OMS-API-FULL-FLOW_QA.md` | этот сценарий |
| `platform/contracts/openapi_oms_public.json` | текущий public OpenAPI-контракт |
| `platform/contracts/openapi_oms_ops.json` | текущий ops OpenAPI-контракт |
| `platform/contracts/postman_oms_public_collection.json` | public Postman-коллекция, 63 запроса |
| `platform/contracts/postman_oms_ops_collection.json` | ops Postman-коллекция, 26 запросов |
| `platform/contracts/postman_oms_microservices_collection.json` | legacy-коллекция; единственный источник запроса `OMS1 service token` для AUTH-05 |
| `platform/scripts/generate_openapi_bundles.py` | сборка public/ops OpenAPI и Postman-коллекций |
| `platform/docs/qa/OMS5-INT-0003_QA_shifts_import.md` | сброс dev-контура и импорт операторов, исполнителей, клиентов и смен |
| `platform/docs/qa/OMS-ADMIN-0001-0003_INFRA-OPS-0005_QA_problem_events_end_to_end.md` | углублённая проверка problem events, retry, DLQ, audit |
| `platform/docs/qa/OMS5-INT-0001_QA_shift_status_changed_kafka.md` | проверка Kafka-события `operations.shift.status_changed` |
| `platform/docs/qa/OMS5-INT-0002_QA_problem_events_retry_pending_dlq.md` | проверка retry, pending и DLQ |

Актуальные public и ops коллекции строятся из текущих сервисных OpenAPI. Сегменты URL `{personId}`, `{shiftId}`, `{documentId}` и другие заполняются через Postman Path Variables. В переменной `service_token` хранится сырой `OMS2_SERVICE_SECRET` для заголовка `X-Service-Token`, а не JWT из AUTH-05. Сценарные QA ID остаются локальными метками; точные имена запросов совпадают с operationId и указаны в разделе 9.

## 3. Роли и границы

| Роль           | Модель  | Что делает                                          |
| -------------- | ------- | --------------------------------------------------- |
| QA-исполнитель | человек | выполняет шаги, фиксирует результаты                |
| OMS1           | сервис  | владеет пользователями, ролями, JWT                 |
| OMS2           | сервис  | владеет Person и профилем исполнителя               |
| OMS3           | сервис  | владеет отчётами и problem events                   |
| OMS4           | сервис  | владеет email-доставкой и problem events            |
| OMS5           | сервис  | владеет клиентами, сменами, предложениями, табелями |

Сценарий не проверяет код, а фиксирует наблюдаемое поведение. Если ожидание в документе расходится с фактическим ответом, это дефект или известное ограничение из раздела 5.

## 4. Предусловия

### 4.1. Кластер и инструменты

Нужны:

- Windows 11, PowerShell 7 (`pwsh`);
- `kubectl` с контекстом `kind-oms-cluster`;
- `curl.exe`;
- Postman;
- доступ к api.oms.test и ops.oms.test через Gateway;
- свободные локальные порты для port-forward, если они понадобятся.

Проверка контекста и подов:

```powershell
kubectl config current-context
kubectl -n oms get deploy,statefulset
kubectl -n oms get pods
```

Ожидается `kind-oms-cluster` и все workload в состоянии `Ready`. Обязательны:

```text
oms1, oms1-postgres
oms2, oms2-postgres, oms2-outbox-worker, oms2-operations-consumer
oms3, oms3-postgres, oms3-problem-event-worker, oms3-problem-event-relay, oms3-audit-relay
oms4, oms4-postgres, oms4-email-worker, oms4-problem-event-worker, oms4-problem-event-relay, oms4-audit-relay
oms5, oms5-postgres
kafka, rabbitmq, mailhog, audit-consumer
```

Проверка Gateway:

```powershell
curl.exe -s -o NUL -w "%{http_code}`n" http://ops.oms.test/oms1/health/
curl.exe -s -o NUL -w "%{http_code}`n" http://ops.oms.test/oms2/health/
curl.exe -s -o NUL -w "%{http_code}`n" http://ops.oms.test/oms3/health/
curl.exe -s -o NUL -w "%{http_code}`n" http://ops.oms.test/oms4/health/
curl.exe -s -o NUL -w "%{http_code}`n" http://ops.oms.test/oms5/health/
```

Все пять запросов должны вернуть 200. Если имена не разрешаются, добавьте в hosts строки 127.0.0.1 api.oms.test и 127.0.0.1 ops.oms.test или передайте Host при curl к localhost.

### 4.2. Секреты

Секреты не хранятся в Git и не печатаются в отчёт. Получите их в переменные PowerShell:

```powershell
$oms2ServiceSecretB64 = kubectl -n oms get secret oms1-secret -o jsonpath='{.data.OMS2_SERVICE_SECRET}'
$oms2ServiceSecret = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($oms2ServiceSecretB64))
$adminPassword = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String((kubectl -n oms get secret oms1-secret -o jsonpath='{.data.ADMIN_INITIAL_PASSWORD}')))
```

`$oms2ServiceSecret` — общий секрет OMS2. Он нужен для заголовка `X-Service-Token` в двух внутренних endpoint-ах OMS5 и в публичном чтении проекции исполнителя. Это не JWT из `/auth/service-token`.

`$adminPassword` нужен только как резервный доступ, если QA-операторы отсутствуют. Основной сценарий использует `qa.operator.1`.

### 4.3. Настройка OMS5: `OMS2_SERVICE_SECRET`

Развертывание по `platform/docs/K8S_FULL_SETUP.md`, раздел 3.8, создает `oms5-secret` с ключом `OMS2_SERVICE_SECRET`. На стенде, развернутом по этой инструкции, отдельная настройка не нужна.

Если в `oms5-secret` нет ключа `OMS2_SERVICE_SECRET`, переменная окружения OMS5 пустая, поэтому `POST /internal/performers/sync` и `GET /internal/performers/by-person/{personId}` возвращают `401 service_token_required` даже с правильным секретом.

Проверка:

```powershell
kubectl -n oms exec deploy/oms5 -- python -c 'from app.settings import settings; print(len(settings.oms2_service_secret or []))'
```

Ожидается ненулевая длина. Если получено `0`, выполните исправление ниже.

Исправление перед прогоном:

```powershell
$b64 = kubectl -n oms get secret oms1-secret -o jsonpath='{.data.OMS2_SERVICE_SECRET}'
$patch = '{"data":{"OMS2_SERVICE_SECRET":"' + $b64 + '"}}'
kubectl -n oms patch secret oms5-secret --type merge -p $patch
kubectl -n oms rollout restart deploy/oms5
kubectl -n oms rollout status deploy/oms5
```

Повторная проверка:

```powershell
kubectl -n oms exec deploy/oms5 -- python -c 'from app.settings import settings; print(len(settings.oms2_service_secret or []))'
# Внутренние performer endpoints не опубликованы на api.oms.test.
# В отдельном терминале запустите port-forward и оставьте его открытым:
kubectl -n oms port-forward deploy/oms5 8005:80
```

В другом терминале выполните проверочный запрос:

```powershell
curl.exe -s -o NUL -w "%{http_code}\n" -H "X-Service-Token: $oms2ServiceSecret" http://127.0.0.1:8005/internal/performers/by-person/1
```

Ожидается ненулевая длина и `200` (person `1` существует после импорта из `OMS5-INT-0003`). Если `person 1` отсутствует, возьмите любой `person_id` из OMS2.

Без этого шага два запроса `OPS-09` и `OPS-22` не проходят положительный сценарий.

### 4.4. Internal token OMS3 → OMS5

OMS3 читает смены для отчёта через `GET /internal/shifts` в OMS5. Endpoint защищён заголовком `X-Service-Token`, значение берётся из `OMS5_INTERNAL_SERVICE_SECRET`. Секрет должен совпадать в `oms3-secret` и `oms5-secret`.

Развертывание по `platform/docs/K8S_FULL_SETUP.md`, раздел 3.8, создает `OMS5_INTERNAL_SERVICE_SECRET` в обоих Secret. На стенде, развернутом по этой инструкции, отдельная настройка не нужна. Для существующего кластера используйте `platform/docs/K8S_FULL_SETUP.md`, раздел 4.5, и скрипт `platform/scripts/ensure-oms5-internal-secret.ps1`. Блок ниже применяется только к старому стенду.

Сначала сравните существующие значения. Если они совпадают, переиспользуйте их, задайте internalB64 и декодируйте internalSecret, затем пропустите блок генерации и patch. Запускайте следующий блок только если оба секрета отсутствуют и стенд изолирован. При разных или частично отсутствующих значениях остановитесь и согласуйте исправление с владельцем стенда:

```powershell
$secret3B64 = kubectl -n oms get secret oms3-secret -o jsonpath='{.data.OMS5_INTERNAL_SERVICE_SECRET}'
$secret5B64 = kubectl -n oms get secret oms5-secret -o jsonpath='{.data.OMS5_INTERNAL_SERVICE_SECRET}'

if ($secret3B64 -and $secret5B64 -and $secret3B64 -eq $secret5B64) {
  $internalB64 = $secret3B64
} elseif (-not $secret3B64 -and -not $secret5B64) {
  $internalSecret = -join (1..64 | ForEach-Object { '{0:x}' -f (Get-Random -Maximum 16) })
  $internalB64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($internalSecret))
  kubectl -n oms patch secret oms5-secret --type merge -p ('{"data":{"OMS5_INTERNAL_SERVICE_SECRET":"' + $internalB64 + '"}}')
  kubectl -n oms patch secret oms3-secret --type merge -p ('{"data":{"OMS5_INTERNAL_SERVICE_SECRET":"' + $internalB64 + '"}}')
  kubectl -n oms rollout restart deploy/oms5 deploy/oms3
  kubectl -n oms rollout status deploy/oms5
  kubectl -n oms rollout status deploy/oms3
} else {
  throw 'OMS3 and OMS5 secrets differ or only one is set. Stop and ask the environment owner.'
}

$internalSecret = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($internalB64))
```

Проверка (нужен открытый port-forward OMS5 из раздела 4.3):

```powershell
curl.exe -s -o NUL -w "without=%{http_code}`n" "http://127.0.0.1:8005/internal/shifts?startsAtFrom=2026-11-01T00:00:00Z&startsAtTo=2026-11-30T23:59:59Z"
curl.exe -s -o NUL -w "with=%{http_code}`n" -H "X-Service-Token: $internalSecret" "http://127.0.0.1:8005/internal/shifts?startsAtFrom=2026-11-01T00:00:00Z&startsAtTo=2026-11-30T23:59:59Z"
```

Ожидается `without=401`, `with=200`. Без этого шага задача `RPT-04` для `reportType=shifts` завершится ошибкой, потому что OMS3 не сможет прочитать смены.

### 4.5. Данные стенда

ВНИМАНИЕ. Reset удаляет схемы OMS1, OMS2 и OMS5, а также пересоздаёт Kafka topic-и. Выполняйте его только на изолированном Kind dev-контуре после проверки kubectl context. На общем стенде используйте режим текущих данных и уникальные QA ID.

Рекомендуемый режим — чистый детерминированный прогон по `OMS5-INT-0003`:

1. Сброс OMS1, OMS2, OMS5 и topic-ов Kafka.
2. Импорт 5 операторов OMS1.
3. Импорт 20 исполнителей OMS2, 70 клиентов и 780 смен OMS5 за ноябрь 2026.
4. Ожидание проекции 20 исполнителей в OMS5.

После этого проверьте базовые счётчики:

```powershell
kubectl -n oms exec deploy/oms1-postgres -- psql -U oms1 -d oms1 -c "select username from users order by username;"
kubectl -n oms exec deploy/oms2-postgres -- psql -U oms2 -d oms2 -c "select count(*) from employees_employeepersinfo;"
kubectl -n oms exec deploy/oms5-postgres -- psql -U oms5 -d oms5 -c "select client_type_code, count(*) from clients group by 1 order by 1;"
kubectl -n oms exec deploy/oms5-postgres -- psql -U oms5 -d oms5 -c "select count(*) from shifts;"
kubectl -n oms exec deploy/oms5-postgres -- psql -U oms5 -d oms5 -c "select funnel_stage, count(*) from performers group by 1 order by 1;"
```

Ожидается:

| Проверка          | Значение                                      |
| ----------------- | --------------------------------------------- |
| Пользователи OMS1 | `admin`, `qa.operator.1` … `qa.operator.5`    |
| Person в OMS2     | не меньше 20                                  |
| Клиенты OMS5      | 11 `head`, 33 `division`, 26 `object`         |
| Смены OMS5        | 780 за ноябрь 2026                            |
| Исполнители OMS5  | не меньше 20, есть стадии `PERFORMER_READY_*` |

Если полный reset недоступен, используйте текущие данные и создайте собственные сущности через API. Подставляйте уникальный суффикс прогона в телефоны, email, номера документов и идентификаторов, `personnel_number` и `external_id`; берите реальные ID из ответов и SQL.

Для текущего прогона 2026-12-05 ноябрьский отчётный период закрывается 2026-12-10 в 23:59:59 UTC. Смены для API-сценариев создавайте в открытом периоде декабря; ноябрьский импорт оставьте baseline для RPT-04/OPS-20. После даты закрытия обновите даты новых смен и baseline, не создавайте смены в закрытом периоде.

### 4.6. Учётные записи

| Username        | Пароль            | Роль            | Назначение                                         |
| --------------- | ----------------- | --------------- | -------------------------------------------------- |
| `qa.operator.1` | `QaOperator!2026` | `administrator` | основной администратор сценария, OMS2 и OMS1 admin |
| `qa.operator.2` | `QaOperator!2026` | `manager`       | негативные проверки RBAC, оператор OMS5            |
| `qa.operator.3` | `QaOperator!2026` | `supervisor`    | резерв                                             |
| `qa.operator.4` | `QaOperator!2026` | `manager`       | жизненный цикл периода найма и роли                |
| `qa.operator.5` | `QaOperator!2026` | `supervisor`    | резерв                                             |
| `qa.external.1` | `QaExternal!2026` | `external_user` | внешний пользователь OMS5, создаётся в разделе 7.3 |

Пароль QA-операторов задаётся `QA_OPERATOR_PASSWORD` при импорте, по умолчанию `QaOperator!2026`.

## 5. Ограничения и расхождения, влияющие на ожидания

Ниже перечислены известные расхождения и ограничения текущего стенда. Их не нужно исправлять в рамках прогона: зафиксируйте наблюдаемое поведение в дефект-логе и продолжите сценарий.

| Область | Наблюдаемое поведение | Что делать в прогоне |
| --- | --- | --- |
| Публичная ссылка на оффер | Контракт и Gateway публикуют `GET /v1/shift-offers/{token}`, а OMS5 в поле `public_url` возвращает backend-путь `/public/shift-offers/{token}` | Проверять оффер по публичному пути `/v1/shift-offers/{token}`; расхождение `public_url` фиксировать в S7 |
| Отзыв JWT | OMS2–OMS5 проверяют подпись и срок JWT локально и не сверяют `auth_version` с OMS1 на каждом запросе | После отзыва роли, периода или membership проверять старый токен в OMS1 через AUTH-06, а на downstream endpoint-ах записывать фактический код; немедленный отказ не гарантирован |
| OMS4 readiness | `/health/ready` не проверяет RabbitMQ и SMTP | Отдельно проверять `NTF-04`: при недоступном RabbitMQ ожидается `503 Email command queue is unavailable` |
| OPS-17 | `auto-close-unfilled` закрывает все подходящие смены `A20_SOURCING`, а не одну выбранную | Запускать только на изолированном наборе данных после проверки кандидатов |
| Идемпотентность RPT-04 | OMS3 возвращает существующую задачу по тому же `Idempotency-Key`, но не сравнивает тело запроса | Не ожидать `409` при повторном ключе с другим body; отличие от OMS2 зафиксировать в S9 |
| OPS-09 без `person_id` | Запрос отклоняется Pydantic до обработчика, поэтому ответ имеет стандартную форму `422`, а не `detail.code=validation_error` | Сверять `type=missing`, `loc=["body","person_id"]`, `msg=Field required` |
| `X-Operational-Role` | Заголовок работает только при `OPS_AUTH_MODE=local_header` и `APP_ENV=local`; стенд использует `oms1_jwt`, ops API требует Bearer оператора | Не отправлять заголовок на стенде; ожидать `401` без Bearer и `403` без роли оператора. В локальных тестах заголовок остаётся допустимым |
| Health probes | Публичный API host не обслуживает `/omsN/health`; health routes опубликованы только на `ops.oms.test` | Выполнять health-проверки через `ops.oms.test/omsN/health*` |

Старый baseline `3.0.0` и коллекция `postman_oms_microservices_collection.json` относятся к прежнему единому API. Текущий прогон использует public/ops контракты и маршруты из разделов 2 и 9; legacy-пути и поля из baseline не проверяются.


## 6. Настройка Postman

### 6.1. Импорт

1. Откройте Postman.
2. Импортируйте public и ops коллекции из раздела 2.
3. Установите `api_base_url=http://api.oms.test` и `ops_base_url=http://ops.oms.test`.
4. Откройте Variables коллекции. До первого запроса задайте адреса и секреты; остальные значения заполняйте по мере получения согласно таблице 6.2.

Схемы тел запросов хранятся в `openapi_oms_public.json` и `openapi_oms_ops.json`; коллекции содержат только примеры. Проверка через Postman v12 и её ограничения описаны в [workflow Postman/OpenAPI](../POSTMAN_OPENAPI_WORKFLOW.md#что-проверяет-postman-v12). Для ручного прогона используйте исходные коллекции из раздела 2.

Секреты и ID удобнее держать в локальном окружении Postman, которое не коммитится в Git. Имя окружения выберите самостоятельно; файл окружения в репозитории не нужен.

### 6.2. Переменные коллекции

Статические переменные задайте до первого запроса; токены и ID заполните на этапе их получения.

| Переменная | Значение | Как получить |
| --- | --- | --- |
| `api_base_url`, `ops_base_url` | `http://api.oms.test`, `http://ops.oms.test` | адреса текущих коллекций |
| `service_token` | сырой `OMS2_SERVICE_SECRET` для `X-Service-Token` | раздел 4.2 |
| `internal_service_token` | сырой `OMS5_INTERNAL_SERVICE_SECRET` | раздел 4.4; прямые внутренние вызовы |
| `access_token` | JWT `qa.operator.1` | токен из 7.1 или ответ AUTH-04; переключайте для нужного пользователя |
| `oms2_service_jwt` | JWT OMS2 из AUTH-05 для AUTH-06; не используйте как `X-Service-Token` | `AUTH-05` |
| `user_id_admin` | `user_id` из `AUTH-06` для `qa.operator.1` | `AUTH-06` |
| `user_id_manager` | `user_id` для `qa.operator.2` | `AUTH-06` |
| `user_id_rbac` | `user_id` для `qa.operator.4` | SQL из 7.2 или `AUTH-06` |
| `user_id_external` | `user_id` для `qa.external.1` | `AUTH-06` |
| `report_from`, `report_to` | `2026-11-01T00:00:00Z`, `2026-11-30T23:59:59Z` | подставьте в URL `RPT-04` вручную или создайте локальные переменные |
| `internal_shifts_from`, `internal_shifts_to` | тот же период | подставьте в URL `OPS-20` вручную |

Текущие URL содержат именованные Path Variables в фигурных скобках. В Postman заполняйте их в Path Variables конкретного запроса; ID сущностей сохраняйте в локальном окружении для повторного использования.

Текущие коллекции не содержат тел запросов и скриптов для сохранения JWT. Копируйте payload из раздела 8 и вручную переносите `access_token` из ответа `oms1UserToken` в переменную.

Соответствие path-переменных коллекции и переменных окружения:

| Placeholder в URL | Что подставить |
| --- | --- |
| `{userId}` | `user_id_rbac` для `AUTH-07` и `AUTH-09`, `user_id_external` для `AUTH-11`, `user_id_admin` для `AUTH-13` |
| `{assignmentId}` | `role_assignment_id` |
| `{periodId}` | `operator_period_id` или id существующего периода из SQL |
| `{membershipId}` | `membership_id` из `AUTH-11` |
| `{personId}` | `person_id_ready` для OMS2; `person_id_1` и `person_id_2` для импортированных исполнителей |
| `{duplicatePersonId}` | `person_id_merge_duplicate` |
| `{documentId}` | `document_id_passport`, `document_id_passport_2` или `document_id_name_change` |
| `{identifierId}` | `identifier_id_inn` или `identifier_id_snils` |
| `{workPeriodId}` | `work_period_id_ready` или `work_period_id_terminate` |
| `{addressId}` | `address_id_work` |
| `{shiftId}` | `shift_id_main`, `shift_id_failure`, `shift_id_decline`, `shift_id_expire` или `shift_id_autoclose` |
| `{token}` | `offer_token_1`, `offer_token_2`, `offer_token_decline` или `offer_token_expire` |
| `{performerId}` | `performer_id_1` или `performer_id_2`, UUID из OMS5 |
| `{taskId}` | `report_task_id_shifts` или `report_task_id_generic` |
| `{problemEventId}` | `problem_event_id_oms3` или `problem_event_id_oms4` |

Перед каждым запросом проверяйте, что placeholder указывает на нужную сущность. Одна переменная `{personId}` используется в нескольких запросах, поэтому после смены персоны её нужно обновить.

### 6.3. Заголовки и идемпотентность

- Защищённые public и ops запросы используют Bearer JWT из `access_token`. `AUTH-04` и `OPS-13..16` не требуют Bearer.
- `oms5GetPerformer` удалён из public API по `INFRA-SEC-0002`. Публичного маршрута `GET /v1/performers/{performerId}` нет: Gateway возвращает `404`. `service_token` в коллекциях остаётся сырым `OMS2_SERVICE_SECRET` для внутренних вызовов.
- OMS5 `/internal/performers/sync` и `/internal/performers/by-person` требуют сырой `OMS2_SERVICE_SECRET`. `/internal/shifts` и `/internal/shifts/auto-close-unfilled` требуют `OMS5_INTERNAL_SERVICE_SECRET`.
- Ops problem events используют Bearer оператора. Не отправляйте `X-Operational-Role`: это локальный режим, не текущий контракт.
- `Idempotency-Key` в формате UUID обязателен только для `EMP-07`, `EMP-08`, `EMP-11`, `EMP-13` и `EMP-14`. Сгенерированные коллекции добавляют его автоматически со значением `{{$guid}}`: Postman подставляет новый UUID при каждом Send. Для проверки повтора замените значение на фиксированный UUID. Остальные изменяющие OMS2-запросы заголовок не требуют. `RPT-04` принимает необязательный `Idempotency-Key`; генератор его не добавляет.
- `traceparent` для problem events необязателен. Формат: `00-<32 hex>-<16 hex>-01`.

После изменения роли, периода найма, membership или performer link выпустите токен заново для изменённого пользователя. Старый токен проверяйте через `AUTH-06` в OMS1.

### 6.4. Порядок выполнения

Запросы можно выполнять вручную в Postman по ID шагов. Точное имя запроса для поиска указано в блоке кода перед шагом. В поиске Postman нажмите Enter и выберите фильтр `Requests`. Сквозной порядок:

```text
S1  Health и Gateway                 AUTH-01..03, EMP-01..03, RPT-01..03, NTF-01..03, OPS-01..06
S2  Аутентификация                   AUTH-04..06
S3  OMS1 operator employment и roles AUTH-07..10
S4  OMS2 Person и документы          EMP-07..14
S5  OMS2 профиль и readiness         EMP-15..22
S6  OMS5 clients, membership, sourcing AUTH-11, OPS-07..11
S7  OMS5 offers и performer link AUTH-13, OPS-12..16
S8  OMS5 timesheet, completion, internal AUTH-12, OPS-17..23
S9  OMS3 отчёты                      RPT-04..07
S10 Problem events                   RPT-08..13, NTF-05..10
S11 OMS4 email                       NTF-04
S12 Сквозные интеграции              SQL, Kafka, повторные запросы
```

После изменения роли, membership или performer link выпустите токен заново для изменённого пользователя. AUTH-11 выполняйте после создания внешнего head-клиента. В S3 порядок внутри блока: AUTH-09 (негативная проверка активного периода), AUTH-10, AUTH-09 (создание периода), AUTH-07, AUTH-08. В S6 переведите основную смену только в A20_SOURCING; после accept в S7 продолжите FSM в S8. S9 зависит от внутреннего OMS5 shifts endpoint-а и секрета из 4.4.

## 7. Подготовка тестовых данных

### 7.1. Получение токенов

```powershell
function Get-QaToken {
    param([string]$Username, [string]$Password)
    $body = @{ username = $Username; password = $Password } | ConvertTo-Json -Compress
    (Invoke-RestMethod -Method Post -Uri 'http://api.oms.test/v1/auth/token' -ContentType 'application/json' -Body $body).access_token
}

$tokenAdmin   = Get-QaToken 'qa.operator.1' 'QaOperator!2026'
$tokenManager = Get-QaToken 'qa.operator.2' 'QaOperator!2026'
```

Для прямых вызовов OMS1 откройте port-forward в отдельном терминале:

```powershell
kubectl -n oms port-forward service/oms1 8001:80
```

Проверка:

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:8001/auth/verify' -Headers @{ Authorization = "Bearer $tokenAdmin" } |
    Select-Object active, type, subject, user_id, person_id, roles, organization_id, auth_version
```

Скопируйте `$tokenAdmin` в Postman в `access_token` и сохраните `user_id` из ответа как `user_id_admin`. Для `user_id_manager` выполните проверку тем же `AUTH-06`, заменив Bearer на `$tokenManager`, затем верните в Postman `$tokenAdmin`. Для `qa.operator.1` ожидается `roles = ["administrator"]`, `scopes = ["operations"]`, `person_id = null` до шага AUTH-13 в S7. `oms2_service_jwt` получите позднее через AUTH-05 в S2.

### 7.2. SQL-хелперы

```powershell
function Invoke-OmsSql {
    param([ValidateSet('oms1','oms2','oms3','oms4','oms5')][string]$Service, [string]$Sql)
    $Sql | kubectl -n oms exec -i "deploy/$Service-postgres" -- psql -U $Service -d $Service -t -A
}
```

Примеры:

```powershell
Invoke-OmsSql oms1 "select id from users where username='qa.operator.4';"
Invoke-OmsSql oms5 "select id from clients where external_id='QA-STORE-RF-01-01';"
Invoke-OmsSql oms5 "select id, person_id from performers where funnel_stage='PERFORMER_READY_NON_MEDICAL' and status='active' order by person_id limit 3;"
Invoke-OmsSql oms5 "select id, person_id from performers where funnel_stage='PERFORMER_PROFILE' order by person_id limit 1;"
```

Для OPS-09 возьмите decimal person_id_manual_sync, которого нет в performers OMS5. Можно получить max(id)+10000 из OMS2 и проверить отсутствие такого person_id в OMS5; не используйте person_id_ready, который проверяется через outbox в S12.

### 7.3. Внешний пользователь

OMS1 не имеет API создания пользователя. Для проверки `external_user` создайте отдельную учётную запись одноразовым SQL-скриптом. Пароль хешируется внутри пода OMS1, чтобы не устанавливать `bcrypt` на хост.

```powershell
$externalHash = kubectl -n oms exec deploy/oms1 -- python -c "from app.main import password_context; print(password_context.hash('QaExternal!2026'))"
$externalId = [guid]::NewGuid().ToString()

$template = @'
INSERT INTO users (
    id, username, password_hash, display_name, name_version, is_active,
    merged_into_user_id, scopes, auth_version, created_at, updated_at
) VALUES (
    '__ID__', 'qa.external.1', '__HASH__', 'QA External', 0, true,
    NULL, '["operations"]'::json, 1, now(), now()
)
ON CONFLICT (username) DO UPDATE SET password_hash = EXCLUDED.password_hash
RETURNING id;
'@

$sql = $template.Replace('__ID__', $externalId).Replace('__HASH__', $externalHash)
$sql | kubectl -n oms exec -i deploy/oms1-postgres -- psql -U oms1 -d oms1 -t -A
```

Проверьте вход:

```powershell
$tokenExternal = Get-QaToken 'qa.external.1' 'QaExternal!2026'
```

Выполните `AUTH-06` с `$tokenExternal` и сохраните `user_id` как `user_id_external`. До выдачи членства и роли токен должен содержать `roles = []`, `organization_id = null`. Это ожидаемо.

Создание membership и внешней роли выполняйте только в S6, после создания `external_org_client_id`. До этого вход `qa.external.1` должен возвращать `roles=[]` и `organization_id=null`.

### 7.4. Готовые исполнители OMS5

Для предложений нужны исполнители, у которых одновременно:

```text
funnel_stage in (
  'PERFORMER_READY_NON_MEDICAL',
  'PERFORMER_READY_NON_FOOD',
  'PERFORMER_READY_FOOD'
)
and engagement_type_validation_status = 'verified'
and status = 'active'
and merged_into_performer_id is null
```

Возьмите два таких `id` и заполните `performer_id_1`, `performer_id_2`. Их `person_id` заполните в `person_id_1`, `person_id_2`: они нужны для `AUTH-13` и сквозных проверок OMS5 → OMS2.

Для негативной проверки `performer_not_ready` возьмите исполнителя со стадией `PERFORMER_PROFILE` и заполните `performer_id_not_ready`.

### 7.5. Клиенты OMS5

Для сценария нужны семь клиентов:

| Переменная | Тип | Родитель |
| --- | --- | --- |
| `head_client_id` | `head` | нет |
| `division_client_id` | `division` | `head_client_id` |
| `object_client_id` | `object` | `division_client_id` |
| `autonomous_object_client_id` | `object` | нет |
| `external_org_client_id` | `head` | нет |
| `external_division_client_id` | `division` | `external_org_client_id` |
| `external_object_client_id` | `object` | `external_division_client_id` |

Их создаёт S6 через `OPS-07`. Можно также использовать импортированные клиенты, но собственные проще сопоставить с переменными.

## 8. Шаги сценария

Точное имя запроса для поиска в Postman указано в блоке кода перед шагом.

### S1. Health и Gateway

Health probes не входят в public/ops Postman-коллекции. Они опубликованы только на `ops.oms.test`, потому что public host обслуживает прикладные маршруты. Для OMS1 дополнительно проверяется публичный `GET http://api.oms.test/health`.

| ID | URL |
| --- | --- |
| `AUTH-01` | `GET http://ops.oms.test/oms1/health` |
| `AUTH-02` | `GET http://ops.oms.test/oms1/health/live` |
| `AUTH-03` | `GET http://ops.oms.test/oms1/health/ready` |
| `EMP-01..03` | `GET http://ops.oms.test/oms2/health/`, `/health/live/`, `/health/ready/` |
| `RPT-01..03` | `GET http://ops.oms.test/oms3/health/`, `/health/live/`, `/health/ready/` |
| `NTF-01..03` | `GET http://ops.oms.test/oms4/health/`, `/health/live/`, `/health/ready/` |
| `OPS-01..03` | `GET http://ops.oms.test/oms5/health`, `/health/live`, `/health/ready` |
| `OPS-04..06` | те же URL OMS5 со trailing slash |

Массовая проверка:

```powershell
foreach ($service in 2..5) {
  foreach ($probe in @('health', 'health/live', 'health/ready')) {
    curl.exe -s -o NUL -w "oms$service/$probe=%{http_code}`n" "http://ops.oms.test/oms$service/$probe/"
  }
}
```

Для OMS1:

```powershell
curl.exe -s -o NUL -w "%{http_code}`n" http://ops.oms.test/oms1/health
curl.exe -s -o NUL -w "%{http_code}`n" http://ops.oms.test/oms1/health/live
curl.exe -s -o NUL -w "%{http_code}`n" http://ops.oms.test/oms1/health/ready

# AUTH-01..03: варианты с завершающим слэшем
curl.exe -s -o NUL -w "%{http_code}\n" http://ops.oms.test/oms1/health/
curl.exe -s -o NUL -w "%{http_code}\n" http://ops.oms.test/oms1/health/live/
curl.exe -s -o NUL -w "%{http_code}\n" http://ops.oms.test/oms1/health/ready/

# OPS-01..03: OMS5 без завершающего слэша
curl.exe -s -o NUL -w "%{http_code}\n" http://ops.oms.test/oms5/health
curl.exe -s -o NUL -w "%{http_code}\n" http://ops.oms.test/oms5/health/live
curl.exe -s -o NUL -w "%{http_code}\n" http://ops.oms.test/oms5/health/ready

# Публичный health-маршрут OMS1
curl.exe -s -o NUL -w "%{http_code}\n" http://api.oms.test/health
```

Ожидается:

| Запрос | Код | Примечание |
| --- | --- | --- |
| `AUTH-01..03` | `200` | обе формы каждого пути, со слэшем и без; без редиректа |
| Публичный health OMS1 | `200` | `GET http://api.oms.test/health` |
| `EMP-01..03` | `200` | тело `{"status":"ok","service":"OMS2"}` |
| `RPT-01..03` | `200` | — |
| `NTF-01..03` | `200` | — |
| `OPS-01..03` | `200` | без слэша |
| `OPS-04..06` | `200` | со слэшем |

Заголовки `x-envoy-*` не гарантируются: на текущем стенде Envoy их не возвращает. Прохождение через Gateway проверяйте по ожидаемому коду и телу ответа.

Дополнительно:

1. Проверьте CORS:

```powershell
curl.exe -i -X OPTIONS -H "Host: api.oms.test" -H "Origin: http://localhost:8088" `
  -H "Access-Control-Request-Method: POST" http://localhost/health
```

Ожидается `access-control-allow-origin: http://localhost:8088`.

Swagger-документация сервисов не публикуется через Gateway. Используйте уже открытые port-forward из разделов 4.3 (OMS5, порт 8005) и 7.1 (OMS1, порт 8001), затем откройте `http://localhost:8001/docs` и `http://localhost:8005/docs`. Не запускайте повторный port-forward на занятый локальный порт.

Негативные проверки:

| Проверка | Действие | Ожидание |
| --- | --- | --- |
| Readiness при недоступной БД | остановите `oms1-postgres` на 30 секунд | `AUTH-03` возвращает `503`, liveness остаётся `200`; верните pod |
| RabbitMQ недоступен | остановите RabbitMQ | `NTF-03` остаётся `200`; `NTF-04` возвращает `503`; восстановите RabbitMQ |
| Неверный путь | `GET http://ops.oms.test/oms1/health/unknown` | `404` |

Остановка DB и RabbitMQ меняет общий dev-контур. Проводите эти проверки только после остальных сценариев, на изолированном стенде, и сразу восстанавливайте workload.

### S2. Аутентификация OMS1

Запросы: `AUTH-04..06`.

#### AUTH-04. Пользовательский токен

```text
oms1UserToken
```

Положительный сценарий:

```json
{"username":"qa.operator.1","password":"QaOperator!2026"}
```

Ожидается `200`:

```json
{
  "access_token": "<jwt>",
  "token_type": "bearer",
  "expires_at": "<timestamp>"
}
```

После ответа oms1UserToken скопируйте access_token вручную в локальное окружение Postman.

Негативные проверки:

| Вариант                                    | Ожидание            |
| ------------------------------------------ | ------------------- |
| Неверный пароль                            | `401 invalid_token` |
| Неизвестный пользователь                   | `401 invalid_token` |
| Пустой `password`                          | `422`               |
| Лишнее поле в теле                         | `422`               |
| Вход по телефону без verified login method | `401`               |

#### AUTH-05. Сервисный токен

Прямой вызов OMS1 использует port-forward `8001`, открытый в разделе 7.1. Запрос `OMS1 service token` есть только в `platform/contracts/postman_oms_microservices_collection.json`: в public/ops bundles внутренний endpoint `/auth/service-token` не попадает.

```text
POST http://127.0.0.1:8001/auth/service-token (direct, port-forward)
```

Тело:

```json
{"client_id":"OMS2","client_secret":"{{service_token}}"}
```

Ожидается `200` с service JWT. Скрипт запроса сохраняет JWT в `oms2_service_jwt`; `service_token` оставьте сырым `OMS2_SERVICE_SECRET`.

Негативные проверки:

| Вариант | Ожидание |
| --- | --- |
| Неверный секрет | `401 invalid_token` |
| Неизвестный `client_id` | `401 invalid_token` |
| Пустой `client_secret` | `422` |

#### AUTH-06. Проверка токена

```text
GET http://127.0.0.1:8001/auth/verify (direct, port-forward)
```

С токеном `qa.operator.1` ожидается `200`:

```json
{
  "active": true,
  "subject": "qa.operator.1",
  "type": "user",
  "scopes": ["operations"],
  "user_id": "<uuid>",
  "person_id": null,
  "display_name": "<имя>",
  "roles": ["administrator"],
  "organization_id": null,
  "auth_version": 1
}
```

С oms2_service_jwt ожидается 200, type=service, без user_id и roles.

Негативные проверки:

| Вариант                      | Ожидание                                                |
| ---------------------------- | ------------------------------------------------------- |
| Без заголовка                | `401 invalid_token`                                     |
| Испорченная подпись          | `401 invalid_token`                                     |
| Истёкший токен               | `401 invalid_token`                                     |
| Токен после отзыва роли | `401 token_revoked` |
| Токен после `performer-link` | `401 token_revoked`, потому что меняется `auth_version`; проверяется в S7 после AUTH-13 |

### S3. OMS1: operator employment и roles

Запросы: `AUTH-07..10`. `AUTH-11`, `AUTH-12` и `AUTH-13` выполняются позже по зависимостям. Порядок внутри S3: `AUTH-09` (негативная проверка) → `AUTH-10` → `AUTH-09` (создание периода) → `AUTH-07` → `AUTH-08`.

Используйте `qa.operator.4` для жизненного цикла периода и роли, чтобы не менять основной токен `qa.operator.1` раньше времени. Перед шагом получите `user_id_rbac`:

```powershell
$userRbac = Invoke-OmsSql oms1 "select id from users where username='qa.operator.4';"
$periodRbac = Invoke-OmsSql oms1 "select id from operator_employment_periods where user_id='$userRbac' and status='active';"
```

#### AUTH-09. Период найма

**AUTH-09**
```text
oms1CreateOperatorEmploymentPeriod
```

**AUTH-10**
```text
oms1TerminateOperatorEmploymentPeriod
```

На стенде у `qa.operator.4` уже есть активный период `QA-OPS-004`, поэтому первый вызов `AUTH-09` — негативная проверка: `409 operator_employment_already_active` ожидаем. Новый период создаётся на шаге 5, после `AUTH-10`.

1. Отправьте `AUTH-09` для `qa.operator.4` при уже активном периоде с телом из шага 5.
   Ожидается `409 operator_employment_already_active`.
2. Отправьте `AUTH-10` для `$periodRbac`:

```json
{"effective_at":"<now+1h>","reason":"QA full flow: terminate imported period"}
```

Ожидается 200, status=terminated, роль manager отозвана, auth_version пользователя увеличен.

3. Повторите `AUTH-10` с теми же значениями. Ожидается `200` (идемпотентно).
4. Повторите `AUTH-10` с другим `reason`. Ожидается `409 operator_employment_period_conflict`.
5. Отправьте `AUTH-09`:

```json
{
  "starts_at": "<now-1m>",
  "position_code": "operator_software",
  "personnel_number": "QA-OPS-401",
  "reason": "QA full flow: new period"
}
```

Ожидается `201`, в ответе есть `operator_employment_period_id` и `position_assignment.operator_position_assignment_id`. Заполните `operator_period_id` и `operator_assignment_id`.

Негативные проверки:

| Вариант                                          | Ожидание                                 |
| ------------------------------------------------ | ---------------------------------------- |
| `position_code = unknown`                        | `422 invalid_position_code`              |
| `starts_at` больше 90 дней в прошлом или будущем | `422 invalid_period`                     |
| `personnel_number` уже занят                     | `422 validation_error`                   |
| Неизвестный `userId`                             | `404`                                    |
| Повторный активный период                        | `409 operator_employment_already_active` |

#### AUTH-07. Выдача роли

```text
oms1CreateRoleAssignment
```

Перед запросом установите `userId = user_id_rbac` и заполните `operator_period_id`/`operator_assignment_id` из ответа `AUTH-09`.

Тело:

```json
{
  "role_code": "manager",
  "operator_employment_period_id": "{{operator_period_id}}",
  "operator_position_assignment_id": "{{operator_assignment_id}}",
  "valid_from": "<now>",
  "reason": "QA full flow: assign manager"
}
```

Ожидается `201`, `assignment_id` и `status=active`. Заполните `role_assignment_id`.

Негативные проверки:

| Вариант                                          | Ожидание                             |
| ------------------------------------------------ | ------------------------------------ |
| Повторная активная роль в том же контексте       | `409 role_assignment_already_active` |
| `role_code = external_user` без `membership_id`  | `422 invalid_role_context`           |
| `role_code = manager` без периода или назначения | `422 invalid_role_context`           |
| `role_code = manager` с `membership_id`          | `422 invalid_role_context`           |
| `role_code = unknown`                            | `422 invalid_role_context`           |
| Период не активен на `valid_from`                | `409 role_context_not_active`        |
| Лишнее поле `organization_id`                    | `422 invalid_role_context`           |

AUTH-07 увеличивает `auth_version` пользователя `qa.operator.4`, поэтому ранее выпущенный токен возвращает `401 token_revoked`. Для проверок роли выпустите новый manager-токен; AUTH-08 отзовёт роль и сделает этот токен недействительным.

#### AUTH-08. Отзыв роли

```text
oms1RevokeRoleAssignment
```

Перед запросом установите `assignmentId = role_assignment_id`.

Тело:

```json
{"effective_at":"<now+2h>","reason":"QA full flow: revoke manager"}
```

Ожидается `200`, `status=revoked`. Повторный запрос возвращает `200`, потому что assignment уже отозван; значения `effective_at` и `reason` при этом не сравниваются. Это отличается от `AUTH-10` и `AUTH-12`, где повтор с другими значениями даёт `409`.

После отзыва проверьте `AUTH-06` со старым токеном `qa.operator.4`. Ожидается `401 token_revoked`.

Проверка `last_administrator` требует стенда с одним администратором. На текущем стенде администраторов два (`admin` и `qa.operator.1`), поэтому отзыв не блокируется. Не отзывайте роль `qa.operator.1` в общем прогоне: вы потеряете доступ к admin API.

`AUTH-11` выполняется в S6 после создания `external_org_client_id`; `AUTH-13` выполняется в S7 до основной offer campaign.

### S4. OMS2: Person, документы, идентификаторы, имя, merge

Запросы: `EMP-07..14`.

Через public Gateway используйте user Bearer JWT. Создание и изменения требуют administrator; чтение профиля и адресов допускает manager, supervisor или administrator. `service_token` хранит сырой OMS2 secret, а не service JWT.

В `EMP-07` создайте `person_id_ready`. Используйте эту персону для документов, профиля и потока OMS2 → OMS5. Для merge-сценариев создайте отдельные персоны.

#### EMP-07. Создание Person

```text
oms2CreatePerson
```

Тело:

```json
{
  "surname": "Флоу",
  "firstname": "Иван",
  "patronymic": "Тестович",
  "gender": "M",
  "contacts": [
    {"type": "phone", "value": "+79161234567", "is_primary": true},
    {"type": "email", "value": "qa.flow@example.com", "is_primary": true}
  ]
}
```

`Idempotency-Key` — UUID. Ожидается `201`:

```json
{
  "person_id": "<id>",
  "identity_status": "provisional",
  "created_at": "<timestamp>",
  "possible_duplicates": []
}
```

Заполните `personId` и `person_id_ready`.

Идемпотентность:

1. Замените `Idempotency-Key` на фиксированный UUID, отправьте тот же запрос дважды.
   Ожидается тот же `person_id`, второй ответ `201` из сохранённого результата.
2. Отправьте другой body с тем же ключом.
   Ожидается `409 idempotency_key_reused`.
3. Удалите `Idempotency-Key`.
   Ожидается `422 idempotency_key_required`.

Негативные проверки:

| Вариант                          | Ожидание                |
| -------------------------------- | ----------------------- |
| `gender="X"`                     | `422`                   |
| Пустая `surname`                 | `422`                   |
| Телефон не в E.164               | `422 invalid_contact`   |
| Два primary контакта одного типа | `422`                   |
| Дублирующийся контакт в запросе  | `422 duplicate_contact` |

#### EMP-08 и EMP-09. Паспорт

**EMP-08**
```text
oms2CreatePersonDocument
```

**EMP-09**
```text
oms2VerifyPersonDocument
```

1. `EMP-08` для `personId`:

```json
{
  "document_type": "passport",
  "passport_kind": "national",
  "issuing_country_code": "RU",
  "document_number": "QA4510123456",
  "issued_at": "2020-05-14",
  "valid_from": "2020-05-14",
  "valid_to": "2030-05-14",
  "is_primary": true
}
```

Ожидается `201`, `verification_status=pending`, `status=pending_verification`. Заполните `documentId` и `document_id_passport`.

2. `EMP-09`:

```json
{"decision":"verified","reason":"QA full flow: passport verified"}
```

Ожидается `200`, `verification_status=verified`, `status=active`. Повтор с тем же решением — `200`. Повтор с `rejected` — `409 document_not_verified`.

3. Создайте второй паспорт `QA4510123457` с `is_primary=false` и подтвердите его. Заполните `document_id_passport_2`.

Негативные проверки `EMP-08`:

| Вариант                                         | Ожидание                     |
| ----------------------------------------------- | ---------------------------- |
| Паспорт без `valid_from`                        | `422 invalid_document`       |
| `passport_kind` отсутствует у паспорта          | `422 invalid_document`       |
| `name_change_certificate` с `passport_kind`     | `422 invalid_document`       |
| `valid_to < valid_from`                         | `422 invalid_document`       |
| Неизвестный `personId`                          | `404 person_not_found`       |
| Повтор с тем же `Idempotency-Key` и другим body | `409 idempotency_key_reused` |
| Запрос без `Idempotency-Key` | `422 idempotency_key_required` |

#### EMP-10. Замена паспорта

```text
oms2ReplacePersonDocument
```

Тело:

```json
{
  "replacement_document_id": "{{document_id_passport_2}}",
  "effective_at": "<now+1d>",
  "reason_code": "damaged"
}
```

Ожидается `200`, `old_status=replaced`, `new_status=active`. Если старый паспорт был primary, новый становится primary.

Негативные проверки:

| Вариант                                             | Ожидание                           |
| --------------------------------------------------- | ---------------------------------- |
| Повторная замена того же паспорта                   | `409 replacement_document_invalid` |
| Замена на непроверенный паспорт                     | `409 replacement_document_invalid` |
| `effective_at` раньше `valid_from` старого паспорта | `422 replacement_document_invalid` |
| Неизвестный `documentId`                            | `404 person_document_not_found`    |
| `replacement_document_id = "abc"`                   | `422`                              |

#### EMP-11 и EMP-12. ИНН и СНИЛС

**EMP-11**
```text
oms2CreatePersonIdentifier
```

**EMP-12**
```text
oms2VerifyPersonIdentifier
```

1. `EMP-11` для ИНН:

```json
{"identifier_type":"inn","country_code":"RU","identifier_value":"500100732259"}
```

Ожидается `201`, `verification_status=pending`. Заполните `identifierId` и `identifier_id_inn`.

2. `EMP-11` для СНИЛС:

```json
{"identifier_type":"snils","country_code":"RU","identifier_value":"11223344595"}
```

Ожидается `201`. Заполните `identifier_id_snils`.

3. `EMP-12` для ИНН и СНИЛС:

```json
{"decision":"verified","verification_method":"official_source","reason":"QA full flow: identifier verified"}
```

Ожидается `200`, `verification_status=verified`, `resolution=new_identifier`.

Негативные проверки:

| Вариант                               | Ожидание                                     |
| ------------------------------------- | -------------------------------------------- |
| ИНН `500100732260`                    | `422 invalid_identifier` (контрольная сумма) |
| СНИЛС `11223344596`                   | `422 invalid_identifier`                     |
| `country_code="BY"`                   | `422 invalid_identifier`                     |
| `identifier_type="passport"`          | `422 invalid_identifier`                     |
| Повтор с другим решением после verify | `409 identifier_identity_conflict`           |
| Неизвестный `identifierId`            | `404 person_identifier_not_found`            |

Ветка автоматического merge: создайте второго Person, добавьте ему тот же ИНН `500100732259` и verify. Ожидается `200`, `resolution=linked_existing_person`, `merged_from_person_id` указывает на второго Person. Второй Person становится merged. Это проверяет дедупликацию по идентификатору.

#### EMP-13. Смена имени

```text
oms2ChangeLegalName
```

1. Создайте свидетельство о смене имени через `EMP-08`:

```json
{
  "document_type": "name_change_certificate",
  "issuing_country_code": "RU",
  "document_number": "QA-NC-001",
  "issued_at": "<today>"
}
```

`passport_kind` не указывайте. Ожидается `201`. Заполните `document_id_name_change`.

2. Verify документ через `EMP-09` с `decision="verified"`.
3. `EMP-13`:

```json
{
  "surname": "Новая",
  "firstname": "Иван",
  "patronymic": "Тестович",
  "effective_at": "<now+1d>",
  "reason_code": "marriage",
  "source_document_id": "{{document_id_name_change}}"
}
```

Ожидается `200`, `name_version=2`, новые фамилия и имя.

Негативные проверки:

| Вариант                                    | Ожидание                        |
| ------------------------------------------ | ------------------------------- |
| `marriage` без `source_document_id`        | `422 source_document_required`  |
| `source_document_id` от другого Person     | `404 person_document_not_found` |
| `effective_at` раньше текущей версии имени | `409 name_history_conflict`     |
| `reason_code="unknown"`                    | `422 validation_error`          |
| Неизвестный `personId`                     | `404 person_not_found`          |

#### EMP-14. Merge

```text
oms2MergePeople
```

Создайте три Person: `P-CANON`, `P-DUP`, `P-THIRD`. Заполните `person_id_merge_canonical`, `person_id_merge_duplicate`, `person_id_merge_third`.

1. `EMP-14` для `P-DUP`:

```json
{"canonical_person_id":"{{person_id_merge_canonical}}","reason_code":"manual_review"}
```

Ожидается `200`, `merge_status=merged`.
2. `EMP-16` из S5 для `P-DUP`. Ожидается `404 person_not_found`.
3. `EMP-15` из S5 для `P-DUP` с любым валидным body. Ожидается `409 person_already_merged`.
4. Повторите merge `P-DUP` в тот же canonical. Ожидается `200` (идемпотентно).
5. Merge `P-DUP` в `P-THIRD`. Ожидается `409 person_already_merged`.
6. Merge `P-CANON` в `P-CANON`. Ожидается `409 person_merge_conflict`.
7. Merge с `reason_code="verified_identifier"` без совпадения идентификаторов. Ожидается `409 person_merge_conflict`.
8. Merge с неизвестным duplicate. Ожидается `404 person_not_found`.
9. Смержите `person_id_2` в `person_id_1` из импортированных ready-исполнителей. У обоих есть активные периоды работы, поэтому ожидается `409 person_merge_conflict`. Убедитесь, что merge не произошёл, и сохраните обе персоны для предложений в S7.

### S5. OMS2: профиль, readiness, периоды работы, адреса

Запросы: `EMP-15..22`.

Используйте `person_id_ready`, созданный в S4. Не завершайте его work period: он нужен для readiness и интеграции OMS2 → OMS5.

#### EMP-15 и EMP-16. Профиль

**EMP-15**
```text
oms2UpsertPerformerProfile
```

**EMP-16**
```text
oms2GetPerformerProfile
```

1. `EMP-15` для `person_id_ready`:

```json
{
  "profile_status": "active",
  "engagement_type": "self_employed",
  "medical_book_status": "food",
  "change_reason": "QA full flow: create profile"
}
```

Ожидается `201`, `engagement_type_validation_status=pending`, `funnel_stage=PERFORMER_PROFILE`.

2. `EMP-16` для `person_id_ready`. Ожидается `200` и массивы `work_periods`, `addresses`, `documents`, `identifiers`.
3. До подтверждения engagement и активного work period не меняйте medical_book_status. Варианты food, non_food и none проверьте после достижения readiness.

Негативные проверки:

| Вариант                          | Ожидание                                      |
| -------------------------------- | --------------------------------------------- |
| Создание без `engagement_type`   | `422 engagement_type_not_selected`            |
| `profile_status="deleted"`       | `422 validation_error`                        |
| `engagement_type="contract"`     | `422 invalid_engagement_type`                 |
| Поле `funnel_stage` в body       | `422 validation_error` (управляется сервисом) |
| `EMP-16` для неизвестного Person | `404 person_not_found`                        |
| `EMP-16` без профиля             | `404 performer_profile_not_found`             |

#### EMP-17. Подтверждение типа оформления

```text
oms2VerifyEngagementType
```

```json
{"decision":"verified","reason":"QA full flow: engagement verified"}
```

Ожидается `200`, `engagement_type_validation_status=verified`.

Негативные проверки:

| Вариант                  | Ожидание                                |
| ------------------------ | --------------------------------------- |
| `decision="approved"`    | `422 validation_error`                  |
| Пустой `reason`          | `422`                                   |
| Профиль отсутствует      | `404 performer_profile_not_found`       |
| Повтор с другим решением | `409 engagement_type_already_validated` |

Для EMP-19 создайте отдельную person_id_period через EMP-07. Создайте для неё профиль через EMP-15 с engagement_type=gph, подтвердите его через EMP-17, затем создайте активный период через EMP-18 с уникальным personnel_number. Не используйте person_id_ready: он остаётся активным для OMS2-to-OMS5.

#### EMP-18 и EMP-19. Период работы

**EMP-18**
```text
oms2CreatePerformerWorkPeriod
```

**EMP-19**
```text
oms2TerminatePerformerWorkPeriod
```

1. `EMP-18` для `person_id_ready`:

```json
{
  "starts_at": "<now>",
  "engagement_type": "self_employed",
  "personnel_number": "QA-FLOW-READY-001",
  "reason": "QA full flow: work period"
}
```

Ожидается `201`, `status=active`. Заполните `workPeriodId` (для ready-персоны сохраните отдельно, чтобы не перезаписать).
После EMP-18 профиль person_id_ready должен стать PERFORMER_READY_FOOD. Проверьте это через EMP-16.
Затем повторите EMP-15 с тем же profile_status и engagement_type, меняя medical_book_status на non_food и none; после каждого вызова проверьте стадию через EMP-16.
Верните `medical_book_status=food` и проверьте `PERFORMER_READY_FOOD` через `EMP-16`. `EMP-15` не требует `Idempotency-Key`: это upsert, повтор с тем же телом возвращает `200` и не меняет результат.

2. EMP-19 для work_period_id_terminate на person_id_period:

```json
{"effective_at":"<now+2d>","reason":"QA full flow: terminate"}
```

Перед успешным EMP-19 отправьте effective_at не позже starts_at и проверьте 422. Затем завершите work_period_id_terminate с effective_at позже starts_at; одинаковый повтор даёт 200, другой reason даёт 409.

Негативные проверки:

| Вариант                                   | Ожидание                         |
| ----------------------------------------- | -------------------------------- |
| `engagement_type` не совпадает с профилем | `422 engagement_type_mismatch`   |
| Второй активный период                    | `409 active_work_period_exists`  |
| Повторный `personnel_number`              | `409 work_period_conflict`       |
| `starts_at` больше 90 дней от сейчас      | `422 validation_error`           |
| Нет профиля                               | `409 performer_profile_required` |
| `effective_at <= starts_at`               | `422 validation_error`           |
| Неизвестный workPeriodId | 404 work_period_not_found |
#### EMP-20, EMP-21, EMP-22. Адреса

**EMP-20**
```text
oms2CreatePersonAddress
```

**EMP-21**
```text
oms2ListPersonAddresses
```

**EMP-22**
```text
oms2SetPrimaryPersonAddress
```

1. `EMP-20` для `person_id_ready`, регистрация:

```json
{
  "address_type": "registration",
  "is_primary": false,
  "country_code": "RU",
  "region": "Москва",
  "city": "Москва",
  "street": "Тверская",
  "house": "1",
  "flat": "1",
  "postal_code": "125009",
  "lat": 55.76,
  "lon": 37.62
}
```

Ожидается `201`.

2. `EMP-20` для `person_id_ready`, адрес поиска работы:

```json
{
  "address_type": "work_search",
  "is_primary": true,
  "country_code": "RU",
  "region": "Москва",
  "city": "Москва",
  "street": "Тверская",
  "house": "2",
  "postal_code": "125009",
  "lat": 55.77,
  "lon": 37.60
}
```

Ожидается `201`. Заполните `addressId` и `address_id_work`.

3. `EMP-21` → `200`, адреса отсортированы: регистрация, primary work search, остальные work search по `created_at`.
4. `EMP-22` с `{"is_primary":true}` → `200`.
5. `EMP-22` для регистрационного адреса → `422 invalid_address_type`.

Негативные проверки `EMP-20`:

| Вариант                         | Ожидание                          |
| ------------------------------- | --------------------------------- |
| Второй регистрационный адрес    | `409 registration_address_exists` |
| Второй primary work search      | `409 primary_work_address_exists` |
| Регистрация с `is_primary=true` | `422 invalid_address_type`        |
| `lat` без `lon`                 | `422 validation_error`            |
| `lat=91`                        | `422 validation_error`            |
| `country_code="RUS"`            | `422 validation_error`            |
| Person уже merged               | `409 person_already_merged`       |
| Неизвестный `addressId`         | `404 person_address_not_found`    |

#### Проверка readiness

После паспорта, ИНН, СНИЛС, подтверждения типа оформления и активного периода `EMP-16` для `person_id_ready` должен вернуть `funnel_stage=PERFORMER_READY_FOOD` (медкнижка `food`). Если медкнижка `non_food`, стадия `PERFORMER_READY_NON_FOOD`; если `none`, `PERFORMER_READY_NON_MEDICAL`.

Проверка в БД:

```sql
SELECT person_id, funnel_stage, engagement_type_validation_status, completed_shifts_count
FROM employees_performerprofile
WHERE person_id = <person_id_ready>;
```

### S6. OMS5: клиенты, membership и смены

Запросы: `AUTH-11`, `OPS-07..11`.

Порядок внутри S6: `OPS-07` → `AUTH-11` → `OPS-08` → `OPS-09` → `OPS-10` → `OPS-11`.

Авторизация:

- `OPS-07`, `OPS-08` и `OPS-10` требуют пользовательский JWT с ролью `manager`, `supervisor` или `administrator`.
- `OPS-08` также принимает `external_user` в пределах своей организации.
- `OPS-09` вызывается напрямую с `X-Service-Token` из `OMS2_SERVICE_SECRET`.
- `OPS-11` не требует токена.

#### OPS-07. Клиенты

```text
oms5CreateClient
```

Создайте иерархию:

1. Head:

```json
{"name":"QA Head","external_id":"QA-HEAD-<run>","client_type_code":"head","country_code":"RU","timezone":"Europe/Moscow"}
```

Ожидается `201`, `id`. Заполните `head_client_id`.

2. Division:

```json
{"name":"QA Division","external_id":"QA-DIV-<run>","client_type_code":"division","parent_client_id":"{{head_client_id}}"}
```

Заполните `division_client_id`.

3. Object:

```json
{"name":"QA Object","external_id":"QA-OBJ-<run>","client_type_code":"object","parent_client_id":"{{division_client_id}}","address":"Москва, Тверская 1","country_code":"RU","timezone":"Europe/Moscow","lon":37.6,"lat":55.76}
```

Заполните `object_client_id`.

4. Autonomous object:

```json
{"name":"QA Autonomous","external_id":"QA-AUTO-<run>","client_type_code":"object","country_code":"RU"}
```

Заполните `autonomous_object_client_id`.

5. External organization head. Создайте его в S6 перед AUTH-11.

```json
{"name":"QA External Org","external_id":"QA-EXT-<run>","client_type_code":"head","country_code":"RU"}
```

Заполните `external_org_client_id`.

6. Division внешней организации:

```json
{"name":"QA External Division","external_id":"QA-EXT-DIV-<run>","client_type_code":"division","parent_client_id":"{{external_org_client_id}}"}
```

Заполните `external_division_client_id`.

7. Object внешней организации:

```json
{"name":"QA External Object","external_id":"QA-EXT-OBJ-<run>","client_type_code":"object","parent_client_id":"{{external_division_client_id}}","address":"Москва, Арбат 1","country_code":"RU","timezone":"Europe/Moscow"}
```

Заполните `external_object_client_id`. Этот объект используется в `OPS-21` для смены внутри организации внешнего пользователя.

Негативные проверки:

| Вариант                           | Ожидание                     |
| --------------------------------- | ---------------------------- |
| Без Bearer                        | `401 invalid_token`          |
| Bearer без operator-роли          | `403 operator_role_required` |
| `division` без parent             | `422 invalid_parent_type`    |
| `division` с parent типа `object` | `422 invalid_parent_type`    |
| `object` с parent типа `head`     | `422 invalid_parent_type`    |
| `head` с parent                   | `422 invalid_parent_type`    |
| Четвёртый уровень вложенности     | `422 invalid_parent_type`    |
| Неизвестный `parent_client_id`    | `404 client_not_found`       |
| `client_type_code="store"`        | `422`                        |
| `country_code="RUS"`              | `422`                        |
| `lat=91`                          | `422`                        |

#### AUTH-11. Внешнее членство и роль

**AUTH-11**
```text
oms1CreateExternalMembership
```

1. Негативная проверка периода: отправьте `AUTH-11` с `valid_to`, равным `valid_from`. Ожидается `422 invalid_period`.
2. Создайте membership:

```json
{
  "organization_id": "{{external_org_client_id}}",
  "valid_from": "<now-1m>",
  "valid_to": null
}
```

Ожидается `201`; сохраните `membership_id` и заполните `membershipId`.

3. Повторите запрос для той же организации. Ожидается `409 external_membership_already_active`.
4. Выдайте роль `external_user` через `oms1CreateRoleAssignment` для `user_id_external`:

```json
{
  "role_code": "external_user",
  "membership_id": "{{membershipId}}",
  "valid_from": "<now>",
  "reason": "QA full flow: external role"
}
```

Ожидается `201`. После выдачи membership и роли войдите `qa.external.1` заново и сохраните новый токен для `OPS-21`.

#### OPS-08. Создание смены

```text
oms5CreateShift
```

Тело:

```json
{
  "client_id": "{{object_client_id}}",
  "starts_at": "<shift_date>T09:00:00Z",
  "ends_at": "<shift_date>T18:00:00Z",
  "location": "Москва, Тверская 1",
  "required_performers_count": 1
}
```

Ожидается `201`, `status=A00_DRAFT`, `assigned_performer_id=null`, `created_by_user_id`, `created_by_person_id`, `created_by_display_name`. Заполните `shiftId` и `shift_id_main`.

Используйте даты в открытом отчётном периоде и задавайте уникальные значения `starts_at` для каждой смены с тем же `client_id`: OMS5 ограничивает пару `client_id` и `starts_at` уникальным индексом. Для `OPS-17` используйте созданный в этом прогоне `object_client_id`, а не импортированный объект. Для смены в декабре 2026 отчётный период закрывается 10 января 2027. Смена за октябрь 2026 уже закрыта и должна отклоняться.

Негативные проверки:

| Вариант                                        | Ожидание                           |
| ---------------------------------------------- | ---------------------------------- |
| Без Bearer                                     | `401 invalid_token`                |
| Токен `external_user` вне своей организации    | `403 organization_scope_violation` |
| `client_id` неизвестен                         | `404 client_not_found`             |
| `client_id` указывает на `head` или `division` | `422 invalid_client_type`          |
| `ends_at <= starts_at`                         | `422`                              |
| `required_performers_count=2`                  | `422`                              |
| Лишнее поле                                    | `422`                              |
| `starts_at` в закрытом периоде                 | `409 reporting_period_closed`      |

#### OPS-09. Синхронизация проекции

```text
POST http://127.0.0.1:8005/internal/performers/sync (direct, port-forward)
```

Используйте `person_id_manual_sync` и уникальный `source_version`.

```json
{
  "person_id": "{{person_id_manual_sync}}",
  "display_name": "QA Ready Performer",
  "email": "ready@example.com",
  "phone": "+79160000000",
  "status": "active",
  "engagement_type": "self_employed",
  "engagement_type_validation_status": "verified",
  "funnel_stage": "PERFORMER_READY_FOOD",
  "medical_book_status": "food",
  "completed_shifts_count": 0,
  "source_version": 1
}
```

Ожидается `200`, проекция создана. Заполните `performer_id_manual_sync`.

Проверки:

1. Повтор с тем же `source_version` возвращает существующую проекцию без изменений.
2. Повтор с меньшим `source_version` не откатывает данные.
3. Повтор с большим `source_version` обновляет поля.
4. `person_id` отсутствует → `422` со стандартной ошибкой Pydantic: `type = missing`, `loc = ["body", "person_id"]`, `msg = Field required`. Кастомный `detail.code = validation_error` не возвращается: запрос не доходит до обработчика.
5. `person_id="abc"` → `422 validation_error`.
6. `person_id=0` → `422 validation_error`.
7. Лишнее поле `employee_id` игнорируется, проекция строится по `person_id`; `409 person_id_conflict` не возвращается.
8. Без `X-Service-Token` → `401 service_token_required`.

#### OPS-10. Переходы статусов

```text
oms5TransitionShift
```

Основная смена: выполните в S6 только переходы A00_DRAFT → A10_CONFIRM → A20_SOURCING. После accept в S7 и timesheet в S8 завершите FSM.

| Шаг | `new_status`    | Дополнительно                        | Ожидание                                   |
| --- | --------------- | ------------------------------------ | ------------------------------------------ |
| 1   | `A10_CONFIRM`   | `reason`                             | `200`, history `A00_DRAFT->A10_CONFIRM`    |
| 2   | `A20_SOURCING`  | `reason`                             | `200`, history `A10_CONFIRM->A20_SOURCING` |
| 3..9 | A30_CHOICE до A90_ARCHIVE | После offer accept и OPS-18 | Выполняйте в S8, не в S6 |

Негативные проверки:

| Вариант                         | Ожидание                       |
| ------------------------------- | ------------------------------ |
| `A00_DRAFT -> A20_SOURCING`     | `409 invalid_shift_transition` |
| `A80_CLOSED -> A00_DRAFT`       | `409 invalid_shift_transition` |
| `A80_CLOSED` без `close_reason` | `422`                          |
| `close_reason="unknown"`        | `422`                          |
| Неизвестный `shiftId`           | `404`                          |
| Без Bearer                      | `401`                          |
| Bearer без operator-роли        | `403 operator_role_required`   |

Для отдельной смены создайте её через `OPS-08` и переведите `A00_DRAFT → A10_CONFIRM → A20_SOURCING`. Сохраните ID как `shift_id_failure`. Затем проверьте закрытие этой смены из `A20_SOURCING`:

```json
{"new_status":"A80_CLOSED","close_reason":"failed","failure_reason":"no_performer_found","reason":"QA full flow: no performer"}
```

Ожидается `200`, `failure_reason=no_performer_found`.

#### OPS-11. История

```text
oms5GetShiftHistory
```

`OPS-11` для `shift_id_main` с Bearer-токеном оператора. Ожидается `200` и массив переходов в порядке выполнения. Проверьте `from_status`, `to_status`, `transition_code`, `reason`, `actor_user_id`, `correlation_id`.

Негативные проверки: без токена → `401`; неизвестный `shiftId` с токеном → `404`.

### S7. OMS5: предложения и first accepted wins

Запросы: `AUTH-13`, `OPS-12..16`.

Порядок внутри S7: `AUTH-13` (self-assignment) → `OPS-12` → `OPS-13` → `OPS-14` → `OPS-15` → `OPS-16` → проверка истечения.

Предусловия:

- смена `shift_id_main` в `A20_SOURCING`;
- два готовых исполнителя `performer_id_1`, `performer_id_2`;
- `performer_id_not_ready` со стадией `PERFORMER_PROFILE`;
- отдельная смена для `OPS-16`, созданная через `OPS-08` и переведённая в `A20_SOURCING`.

#### AUTH-13. Performer link и self-assignment

**AUTH-13**
```text
oms1SetPerformerLink
```

1. Проверьте `person_id` у `qa.operator.1` через `AUTH-06`. Если поле не `null`, сначала отвяжите пользователя запросом `person_id=null` и выпустите новый токен.
2. Привяжите `qa.operator.1` к `person_id_1`:

```json
{"person_id": "{{person_id_1}}"}
```

Ожидается `200`. Старый токен после этого возвращает `401 token_revoked` на `AUTH-06`; выпустите новый токен.
3. С новым токеном отправьте `oms5CreateOfferCampaign` для `shift_id_main` только с `performer_id_1`. Ожидается `409 self_assignment_not_allowed`. Кампания не должна создаться.
4. Привяжите `person_id_1` к `user_id_manager` (`qa.operator.2`). Ожидается `409 person_account_conflict`, потому что персона уже связана с `qa.operator.1`.
5. Отвяжите `qa.operator.1` запросом:

```json
{"person_id": null}
```

Выпустите новый токен. Проверьте `AUTH-13` с `person_id="abc"`: ожидается `422 validation_error`. Этот же токен используйте для основной кампании в `OPS-12`.

#### OPS-12. Кампания

```text
oms5CreateOfferCampaign
```

```json
{"performer_ids":["{{performer_id_1}}","{{performer_id_2}}"]}
```

Ожидается `200`:

```json
{
  "campaign": {"id":"...","status":"sent"},
  "offers": [
    {"id":"...","performer_id":"...","status":"sent","expires_at":"<shift.starts_at>","token":"<token1>","public_url":"/public/shift-offers/<token1>"},
    {"id":"...","performer_id":"...","status":"sent","expires_at":"<shift.starts_at>","token":"<token2>","public_url":"/public/shift-offers/<token2>"}
  ]
}
```

Заполните `offer_token_1`, `offer_token_2`.

Для пользовательского просмотра используйте публичный alias GET api.oms.test/v1/shift-offers/{token} из oms5GetShiftOffer. В текущем коде поле public_url содержит backend path /public/shift-offers; зафиксируйте отличие от контракта.

```text
http://api.oms.test/v1/shift-offers/<token>
```

Негативные проверки:

| Вариант                   | Ожидание                              |
| ------------------------- | ------------------------------------- |
| Смена не в `A20_SOURCING` | `409 shift_not_sourcing`              |
| Неизвестный `shiftId`     | `404 shift_not_found`                 |
| Неизвестный performer     | `404 performers_not_found`            |
| Пустой `performer_ids`    | `422`                                 |
| Дубли в `performer_ids`   | `422`                                 |
| Неготовый исполнитель     | `409 performer_not_ready` + `reasons` |
| `status != active`        | `409 performer_inactive`              |
| merged-исполнитель        | `409 performer_merged`                |
| Свой `person_id`          | `409 self_assignment_not_allowed`     |


#### OPS-13. Публичный просмотр

```text
oms5GetShiftOffer
```

`OPS-13` с `offer_token_1`. Ожидается `200`:

```json
{
  "offer": {"status":"sent", "...":"..."},
  "shift": {"status":"A20_SOURCING", "...":"..."},
  "performer": {"display_name":"...", "...":"..."},
  "available": true,
  "reason": null
}
```

Проверьте, что в публичном ответе нет `token_hash`, `responded_at`, `funnel_stage`, `source_version`, `engagement_type_validation_status`.

Негативные проверки: неизвестный token → `404 offer_token_not_found`; после accept → `available=false`, `reason=shift_already_assigned`.

#### OPS-14. Просмотр

```text
oms5MarkShiftOfferViewed
```

`OPS-14` с `offer_token_1`. Ожидается `200`:

```json
{"status":"logged","offerStatus":"viewed","shiftStatus":"A20_SOURCING","available":true,"reason":null}
```

Повторный вызов логирует ещё один просмотр. Проверка в БД:

```sql
SELECT count(*) FROM shift_offer_views WHERE offer_id = '<offer_id>';
```

После accept повторный viewed возвращает `200`, но `available=false`.

#### OPS-15. Принятие

```text
oms5AcceptShiftOffer
```

`OPS-15` с `offer_token_1`. Ожидается `200`:

- `offer.status=won`;
- `assignment.status=assigned`;
- `assignment.engagement_type` заполнен;
- `shift.status=A30_CHOICE`;
- `shift.assigned_performer_id` и `assigned_performer_person_id` заполнены.

Проверьте в БД:

```sql
SELECT status, assigned_performer_id FROM shifts WHERE id = '<shift_id>';
SELECT status, performer_id, offer_id FROM shift_assignments WHERE shift_id = '<shift_id>';
SELECT status FROM shift_offers WHERE shift_id = '<shift_id>' ORDER BY sent_at;
```

Ожидается: одна `won`, вторая `lost`.

Второй accept с `offer_token_2` → `409 offer_lost`.

Другие негативные ветки:

| Вариант                           | Ожидание                    |
| --------------------------------- | --------------------------- |
| Неизвестный token                 | `404 offer_token_not_found` |
| Истёкший token                    | `409 token_expired`         |
| Смена уже назначена               | `409 offer_lost`            |
| Смена не в `A20_SOURCING`         | `409 shift_not_sourcing`    |
| Исполнитель без `engagement_type` | `409 performer_not_ready`   |

#### OPS-16. Отказ

```text
oms5DeclineShiftOffer
```

Создайте отдельную смену через `OPS-08`, сохраните ID как `shift_id_decline` и переведите её в `A20_SOURCING`. Создайте кампанию с одним исполнителем, сохраните токен оффера как `offer_token_decline` и вызовите `OPS-16` с ним.

Ожидается `200`, `offer.status=declined`. Повторный decline возвращает `200` без изменения статуса. Неизвестный token → `404`.

#### Проверка истечения

1. Создайте смену со `starts_at` через 3-5 минут и сохраните ID как `shift_id_expire`.
2. Переведите в `A20_SOURCING`.
3. Создайте кампанию и сохраните токен оффера как `offer_token_expire`; `expires_at` должен совпасть с `starts_at`.
4. Дождитесь `starts_at`.
5. `OPS-13` → `available=false`, `reason=token_expired`.
6. `OPS-15` → `409 token_expired`.

### S8. OMS5: табели, internal API, авто-закрытие, сводка, внешняя статистика

Запросы: `AUTH-12`, `OPS-17..22`, а также повторный `OPS-10` для завершения FSM.

Порядок внутри S8: `OPS-18` → `OPS-10` (`A40`…`A90`) → `OPS-20` → `OPS-17` → `OPS-19` → `OPS-21` → `AUTH-12` → `OPS-22`.

#### OPS-18. Табель

```text
oms5CreateTimesheet
```

```json
{
  "performer_id": "{{performer_id_1}}",
  "shift_id": "{{shift_id_main}}",
  "work_date": "<shift date, YYYY-MM-DD>",
  "hours": 8
}
```

Ожидается `200`, `status=submitted`, `id`. Для табеля сохраните `id` в отчёте.

Негативные проверки:

| Вариант                    | Ожидание                     |
| -------------------------- | ---------------------------- |
| Без Bearer                 | `401 invalid_token`          |
| Bearer без operator-роли   | `403 operator_role_required` |
| Неизвестный `shift_id`     | `404 Shift not found`        |
| Неизвестный `performer_id` | `404 Performer not found`    |
| `hours=0`                  | `422`                        |
| `hours=25`                 | `422`                        |
| `work_date="2026-13-01"`   | `422`                        |

#### OPS-10. Завершение основной FSM

После accept в S7 основная смена находится в `A30_CHOICE`. Сначала сохраните табель через `OPS-18`, затем продолжите `oms5TransitionShift` по порядку. Не переходите в `A60_SETTLE` до создания табеля: OMS5 включает его данные в completion fact.

| Новый статус | Дополнительно | Ожидание |
| --- | --- | --- |
| `A40_EXECUTION` | `reason` | `200` |
| `A50_VERIFY` | `reason` | `200` |
| `A60_SETTLE` | `reason` | `200`, completion fact публикуется |
| `A70_CONFIRM` | `reason` | `200` |
| `A80_CLOSED` | `close_reason=paid` | `200`, `operations.shift.closed` |
| `A90_ARCHIVE` | `reason` | `200` |

После `A90` вызовите `oms5GetShiftHistory` и проверьте все переходы от `A00_DRAFT` до `A90_ARCHIVE`. Недопустимые переходы из `OPS-10` проверяйте на этой смене после закрытия.

#### OPS-20. Internal shifts

```text
GET http://127.0.0.1:8005/internal/shifts (direct, port-forward)
```

Вызовите endpoint с параметрами `startsAtFrom`/`startsAtTo` и заголовком `X-Service-Token` из `internal_service_token`.

Проверки:

- без `X-Service-Token` → `401 internal_service_token_required`;
- количество совпадает с числом смен OMS5 за период;
- поля соответствуют схеме `InternalShift`;
- endpoint не публикует Kafka-события;
- `startsAtTo < startsAtFrom` → `422 invalid_period`;
- период больше 366 дней → `422 period_too_large`;
- отсутствует параметр → `422`.

#### OPS-17. Авто-закрытие

```text
POST http://127.0.0.1:8005/internal/shifts/auto-close-unfilled (direct, port-forward)
```

Штатный вызов:

```powershell
$internalSecret = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String((kubectl -n oms get secret oms5-secret -o jsonpath='{.data.OMS5_INTERNAL_SERVICE_SECRET}')))
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8005/internal/shifts/auto-close-unfilled' `
  -Headers @{ 'X-Service-Token' = $internalSecret }
```

Ожидается `200`, `{"closed":[...],"count":N}`. Без заголовка — `401 internal_service_token_required`.

`OPS-17` закрывает все смены в `A20_SOURCING` без назначения, у которых отчётный период уже закрыт. Проверьте кандидатов заранее и запускайте это только на изолированном наборе данных. Чтобы проверить фактическое закрытие, создайте смену, сохраните ID как `shift_id_autoclose`, затем переведите её в `A20_SOURCING`, затем перенесите её в закрытый отчётный период SQL-фикстурой:

```sql
UPDATE shifts
SET starts_at = '2026-10-05T09:00:00Z',
    ends_at = '2026-10-05T18:00:00Z',
    updated_at = now()
WHERE id = '<shift_id_autoclose>';
```

Вызовите `OPS-17`. Ожидается `count >= 1`, смена в `A80_CLOSED`, `close_reason=failed`, `failure_reason=no_performer_found`, `auto_closed=true`, `auto_close_reason=reporting_period_expired`. История содержит `A20_SOURCING->A80_CLOSED`.

Повторный вызов не должен закрывать её снова.

#### OPS-19. Сводка

```text
oms5OperationsSummary
```

`OPS-19` с Bearer-токеном оператора. Ожидается `200`; без токена — `401`, с токеном без operator-роли — `403 operator_role_required`. Для чистого импорта из раздела 4.5 ожидаются абсолютные значения после стандартного сценария до OPS-19:

```json
{
  "clients": 77,
  "performers": 23,
  "shifts": 785,
  "offerCampaigns": 3,
  "offers": 4,
  "assignments": 1,
  "timesheets": 1
}
```

Счётчики включают baseline: 70 клиентов, 20 исполнителей и 780 смен. Стандартный сценарий до OPS-19 добавляет 7 клиентов, 3 исполнителей, 5 смен, 3 кампании, 4 предложения, 1 назначение и 1 табель. Два исполнителя поступают из OMS2 (`person_id_ready` и `person_id_period`), ещё один создаётся ручной синхронизацией OPS-09. Перед проверкой дождитесь, пока обе новые персоны с профилями появятся в OMS5: проекция асинхронна. Дополнительные негативные сценарии могут увеличить счётчики. На существующих данных сохраните baseline перед прогоном и сверяйте приращение; внешняя смена из OPS-21 создаётся позже и в этих значениях не учтена.

#### OPS-21. Внешняя статистика

```text
GET http://127.0.0.1:8005/external/assignment-stats (direct, port-forward)
```

Сначала вызовите `OPS-21` с токеном `qa.external.1` до создания смены. Если в организации ещё нет смен, ожидается `200`:

```json
{
  "organization_id": "<external_org_client_id>",
  "generated_at": "<timestamp>",
  "total_shifts": 0,
  "assigned_shifts": 0,
  "unassigned_shifts": 0
}
```

Для `OPS-21` используйте `Authorization: Bearer` с токеном `qa.external.1`; endpoint не использует `X-Service-Token`. С этим же внешним токеном создайте смену для `external_object_client_id` в открытом периоде; ожидается `201`. Попытка создать смену для `object_client_id` вне организации должна вернуть `403 organization_scope_violation`. Повторите `OPS-21` с токеном `qa.external.1`: `total_shifts` увеличивается на 1. После проверки верните в `access_token` токен администратора.

Негативные проверки:

| Вариант | Ожидание |
| --- | --- |
| Без токена | `401` |
| Токен оператора | `403 external_user_scope_required` |
| Токен external_user без `organization_id` | `403 external_user_scope_required` |

#### AUTH-12. Отзыв внешнего членства

```text
oms1RevokeExternalMembership
```

Выполняется после `OPS-21`, когда проверки внешнего доступа завершены.

```json
{"effective_at":"<now+3h>","reason":"QA full flow: revoke membership"}
```

Ожидается `200`, `status=revoked`, роль `external_user` отозвана. Повтор с теми же значениями — `200`; с другими — `409 external_membership_conflict`.

После отзыва AUTH-06 в OMS1 возвращает 401 token_revoked. Запросите OPS-21 со старым токеном и запишите статус: OMS5 проверяет JWT локально и может принять его до истечения срока.

#### OPS-22. Чтение проекции

```text
GET http://127.0.0.1:8005/internal/performers/by-person/{personId} (direct, port-forward)
```

`OPS-22` вызывается напрямую с `X-Service-Token`.

После исправления из 4.3:

- `OPS-22` с `personId` и `X-Service-Token` → `200`, проекция.
- `OPS-22` с `personId="abc"` → `422 validation_error`.
- `OPS-22` с неизвестным person → `404 performer_not_found`.
- Без `X-Service-Token` → `401 service_token_required`.
- С JWT из `/auth/service-token` вместо сырого секрета → `401 service_token_required`. JWT здесь не принимается.

Публичный маршрут `GET /v1/performers/{performerId}` удалён по `INFRA-SEC-0002`. Проверка через Gateway: `GET http://api.oms.test/v1/performers/{performerId}` с JWT и `X-Service-Token` → `404`.

### S9. OMS3: отчёты

Запросы: `RPT-04..07`.

Все четыре endpoint-а требуют `Authorization: Bearer <user token>`; без токена возвращается `401 invalid_token`, с сервисным токеном — `401` (нужен human user). Для `reportType=shifts` OMS3 дополнительно читает OMS5 `/internal/shifts` с `X-Service-Token` из `OMS5_INTERNAL_SERVICE_SECRET` (раздел 4.4).

#### RPT-04. Отчёт shifts/XLSX

```text
oms3StartReportTask
```

```json
{
  "reportType": "shifts",
  "filter": {
    "startsAtFrom": "2026-11-01T00:00:00Z",
    "startsAtTo": "2026-11-30T23:59:59Z"
  },
  "format": "xlsx"
}
```

Idempotency-Key необязателен. Для проверки повторов укажите UUID вручную. Ожидается 202, Location и Retry-After: 5, тело с taskId/statusUrl.

```json
{"taskId":"tsk_...","status":"queued","statusUrl":"/v1/report-tasks/tsk_...","createdAt":"..."}
```

Заполните `taskId` и `report_task_id_shifts`.

#### RPT-05. Статус

```text
oms3GetReportTaskStatus
```

Опрашивайте `RPT-05` до `status=completed`. Пока `queued` или `running`, ответ содержит `Retry-After: 5`. Ожидается:

```json
{
  "taskId": "tsk_...",
  "status": "completed",
  "progress": 100,
  "result": {
    "fileName": "shifts-tsk_...-20261101-20261130.xlsx",
    "downloadUrl": "/v1/report-tasks/tsk_.../download",
    "expiresAt": "...",
    "sizeBytes": 12345
  }
}
```

Проверка в БД:

```sql
SELECT task_id, status, progress, parameters, result, completed_at
FROM report_tasks WHERE task_id = '<taskId>';
```

#### RPT-07. Скачивание

```text
oms3DownloadReport
```

Ожидается `200`, MIME:

```text
application/vnd.openxmlformats-officedocument.spreadsheetml.sheet
```

Проверьте, что файл открывается и содержит лист смен. Число строк данных равно числу смен OMS5 за период (780 для ноября 2026 при чистом импорте). Проверка на хосте:

```powershell
# если установлен openpyxl
python -c "import openpyxl; wb=openpyxl.load_workbook(r'C:\Temp\shifts.xlsx'); ws=wb.active; print(ws.max_row-1)"
```

Негативные проверки:

| Вариант                              | Ожидание                  |
| ------------------------------------ | ------------------------- |
| Неизвестный `taskId`                 | `404`                     |
| `RPT-07` до завершения               | `409 Report is not ready` |
| Файл удалён из `/tmp/oms3-reports`   | `410 Report file expired` |
| `RPT-04` с `format="csv"` для shifts | `422`                     |
| `RPT-04` с `format="pdf"` для shifts | `422`                     |
| Нет `startsAtFrom` или `startsAtTo`  | `422`                     |
| `startsAtTo < startsAtFrom`          | `422`                     |
| Период больше 366 дней               | `422`                     |

#### RPT-06. Отмена

```text
oms3CancelReportTask
```

1. Создайте отчёт `reportType="orders"`, `format="xlsx"` (симуляция, файл не создаётся).
2. Сразу вызовите `RPT-06`. Ожидается `204`.
3. `RPT-05` → `status=cancelled`.
4. `RPT-07` → `409 Report is not ready`.
5. Повторная отмена → `409 Report task cannot be cancelled`.
6. Отмена завершённого shifts-отчёта → `409 Completed report task cannot be cancelled`.
7. Неизвестный `taskId` → `404`.

#### Идемпотентность RPT-04

1. Фиксированный `Idempotency-Key`, одинаковый body, два вызова.
   Ожидается тот же `taskId`, второй ответ `202`.
2. Тот же ключ, другой body.
   Ожидается тот же `taskId`; OMS3 не проверяет совпадение body. Зафиксируйте это как отличие от OMS2.

#### Симуляция generic-отчёта

`reportType="orders"` без фильтра, `format="xlsx"`. Через 15 секунд `RPT-05` возвращает `completed`, `result.downloadUrl` и фиктивный `result.fileName`. `RPT-07` возвращает JSON с `downloadUrl`, а не файл.

### S10. Problem events в OMS3 и OMS4

Запросы: `RPT-08..13`, `NTF-05..10`.

Углублённые проверки находятся в `OMS-ADMIN-0001-0003_INFRA-OPS-0005_QA_problem_events_end_to_end.md`. Здесь сценарий проверяет все шесть endpoint-ов на обоих сервисах.

#### Создание событий

Функция публикует событие в Kafka. OMS3 и OMS4 читают один topic разными consumer group, поэтому на одно событие появляются две строки.

```powershell
function Send-QaShiftEvent {
    param([ValidateSet('business','contract','technical')][string]$Kind)

    $event = [ordered]@{
        event_id = [guid]::NewGuid().ToString()
        event_type = 'operations.shift.status_changed'
        schema_version = 1
        occurred_at = (Get-Date).ToUniversalTime().ToString('o')
        correlation_id = [guid]::NewGuid().ToString()
        producer = 'OMS5'
        shift_id = "qa-shift-$([guid]::NewGuid())"
        previous_status = 'A20_SOURCING'
        new_status = 'A30_CHOICE'
        reason = 'qa_full_flow'
    }
    switch ($Kind) {
        'business'  { $event.external_store_id = 'missing' }
        'contract'  { $event.schema_version = 999 }
        'technical' { $event.reason = 'force_technical_error' }
    }

    $json = $event | ConvertTo-Json -Compress
    $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json))
    kubectl -n oms exec statefulset/kafka -- sh -c "echo $b64 | base64 -d | /opt/kafka/bin/kafka-console-producer.sh --bootstrap-server kafka.oms.svc.cluster.local:9092 --topic operations.shift.status_changed"
    Write-Host "[$Kind] event_id=$($event.event_id) shift_id=$($event.shift_id)"
}

Send-QaShiftEvent business
Send-QaShiftEvent contract
Send-QaShiftEvent technical
```

Подождите 10–15 секунд.

| Тип                                          | Ожидаемый статус в OMS3/OMS4 |
| -------------------------------------------- | ---------------------------- |
| `business` (`external_store_id=missing`)     | `pending`                    |
| `contract` (`schema_version=999`)            | `dlq`                        |
| `technical` (`reason=force_technical_error`) | `retry_scheduled`            |

#### RPT-08 / NTF-05. Список

**RPT-08**
```text
oms3ListReportProblemEvents
```

**NTF-05**
```text
oms4ListNotificationProblemEvents
```

Используйте ops requests oms3ListReportProblemEvents и oms4ListNotificationProblemEvents с Bearer access_token оператора. Не отправляйте X-Operational-Role; этот заголовок относится к local_header mode, не к текущему контракту.

Проверки:

- без Bearer: 401 invalid_token; с user JWT без operator-role: 403 operator_role_required;
- `limit=0` → `422`;
- `limit=201` → `422`;
- `status=unknown` → `422`;
- `error_type=unknown` → `422`;
- `cursor=zzz` → `422 invalid_cursor`;
- фильтр `status=pending`, `error_type=business`, `error_code=store_not_found` возвращает business-событие;
- фильтр `event_type=operations.shift.status_changed` работает;
- `updated_since` в будущем возвращает пустой массив.

#### RPT-09 / NTF-06. Карточка

**RPT-09**
```text
oms3GetReportProblemEvent
```

**NTF-06**
```text
oms4GetNotificationProblemEvent
```

С `problemEventId` из списка. Для OMS3 используется `GET /v1/reports/problem-events/{problemEventId}`, для OMS4 — `GET /v1/notifications/problem-events/{problemEventId}`. Ожидается `200` и поля `event_id`, `payload`, `error_type`, `error_code`, `status`, `attempt_count`, `consumer_service`, `manual_actions`.

Негативные проверки: неизвестный id возвращает 404; без Bearer ожидается 401; с валидным user JWT без operator-role ожидается 403.

#### RPT-10..13 / NTF-07..10. Действия

**RPT-10**
```text
oms3ReprocessReportProblemEvent
```

**RPT-11**
```text
oms3IgnoreReportProblemEvent
```

**RPT-12**
```text
oms3ManualReviewReportProblemEvent
```

**RPT-13**
```text
oms3DlqReportProblemEvent
```

**NTF-07**
```text
oms4ReprocessNotificationProblemEvent
```

**NTF-08**
```text
oms4IgnoreNotificationProblemEvent
```

**NTF-09**
```text
oms4ManualReviewNotificationProblemEvent
```

**NTF-10**
```text
oms4MoveNotificationProblemEventToDlq
```

Таблица допустимых действий:

| Статус            | reprocess | ignore | manual-review | dlq |
| ----------------- | --------- | ------ | ------------- | --- |
| `pending`         | да        | да     | да            | да  |
| `retry_scheduled` | нет       | да     | да            | да  |
| `retrying`        | да        | да     | нет           | да  |
| `manual_review`   | да        | да     | нет           | да  |
| `dlq`             | нет       | да     | да            | нет |
| `ignored`         | нет       | нет    | да            | да  |
| `resolved`        | нет       | нет    | нет           | нет |

Для каждого действия:

1. OMS3: `POST /v1/reports/problem-events/{problemEventId}/<action>`; OMS4: `POST /v1/notifications/problem-events/{problemEventId}/<action>`.
2. Отправьте запрос с `{"comment":"QA full flow: <action>"}`.
3. Ожидается `200` и обновлённый `status`.
4. Повторите действие из недопустимого статуса. Ожидается `409` с кодом `problem_event_not_reprocessable`, `problem_event_not_ignorable`, `problem_event_not_reviewable` или `problem_event_not_dlqable`.
5. Отправьте пустой `comment`, пробельный `comment` и `comment` длиной 1001 символ. Ожидается `422 comment_required` или `422 comment_too_long`.
6. Отправьте неизвестный id. Ожидается `404`.
7. Проверьте авторизацию без Bearer и с user JWT без operator-role: ожидаются 401 и 403 соответственно.

Для успешного `reprocess` нужна строка, у которой причина ошибки устранена. Штатное `store_not_found` снова падает. Создайте событие SQL-фикстурой (функция из `OMS-ADMIN-0001-0003…`, раздел 5.2) со статусом `pending` и payload без `external_store_id=missing`. После `reprocess` статус проходит `retrying` → `resolved`. Проверьте `manual_actions` и audit.

`traceparent`: отправьте валидный `00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01` и проверьте, что trace-id сохранён в `problem_event_actions` и audit-событии. Некорректный заголовок не отклоняет запрос, а генерирует новый trace-id.

### S11. OMS4: email

Запрос: `NTF-04`.

**NTF-04**
```text
oms4SendEmailNotification
```

Требуется `Authorization: Bearer <user token>`. Без токена — `401 invalid_token`, с сервисным токеном — `401` (нужен human user).

#### Положительный сценарий

Валидатор OMS4 использует `EmailStr` и отклоняет special-use домены (`example.test`, `.invalid`, `.localhost`) с `422`. Для проверки используйте `example.com`.

```json
{
  "to": "qa.flow@example.com",
  "subject": "OMS QA full flow",
  "body": "Email from QA full flow scenario."
}
```

Ожидается `200`:

```json
{
  "notification_id": "<uuid>",
  "channel": "email",
  "to": "qa.flow@example.com",
  "status": "queued",
  "created_at": "<timestamp>"
}
```

Заполните `notification_id`.

Проверки:

1. MailHog UI `http://mailhog.oms.local` или `http://localhost:8025` после port-forward. Письмо должно появиться в течение 30 секунд.
2. `notification_deliveries`:

```sql
SELECT notification_id, status, retry_count, error_message, created_at, updated_at, sent_at
FROM notification_deliveries WHERE notification_id = '<notification_id>';
```

Ожидается `sent`.
3. Kafka `notification.email_status` содержит `queued`, затем `sent`.

#### Негативные проверки

| Вариант           | Ожидание            |
| ----------------- | ------------------- |
| `to="bad"`        | `422`               |
| Пустой `subject`  | `422`               |
| Пустой `body`     | `422`               |
| Лишнее поле       | `422`               |
| Без Authorization | `401 invalid_token` |

#### RabbitMQ недоступен

1. Остановите RabbitMQ:

```powershell
kubectl -n oms scale deploy/rabbitmq --replicas=0
kubectl -n oms wait --for=delete pod -l app=rabbitmq --timeout=120s
```

2. Отправьте `NTF-04`. Ожидается `503 Email command queue is unavailable`.
3. Проверьте `notification_deliveries`: запись создана со статусом `failed`.
4. Верните RabbitMQ:

```powershell
kubectl -n oms scale deploy/rabbitmq --replicas=1
kubectl -n oms rollout status deploy/rabbitmq
```

#### Retry и DLQ

1. Остановите MailHog.
2. Отправьте письмо.
3. Подождите 2–3 минуты. Worker выполнит 3 retry с задержкой 30 секунд и отправит команду в `oms4.email.send.dlq`.
4. Проверьте `notification_deliveries.status='dlq'` и очередь в RabbitMQ UI.
5. Верните MailHog.

### S12. Сквозные интеграции

Эти проверки связывают сервисы и подтверждают, что сценарий не ограничен отдельными API.

#### OMS2 → OMS5: проекция исполнителя

1. `person_id_ready` проходит S5 до `PERFORMER_READY_*`.
2. OMS2 outbox worker публикует `people.performer_profile.changed` в `people.performer.v1`.
3. OMS5 consumer обновляет `performers`.

Проверка:

Если port-forward из раздела 4.3 закрыт, запустите его в отдельном терминале и оставьте открытым:

```powershell
kubectl -n oms port-forward deploy/oms5 8005:80
```

В другом терминале выполните запрос:

```powershell
curl.exe -s -H "X-Service-Token: $oms2ServiceSecret" "http://127.0.0.1:8005/internal/performers/by-person/<person_id_ready>"
```

Ожидается `200`, `funnel_stage` совпадает с OMS2, `source_version` не меньше версии события.

SQL:

```sql
-- OMS2
SELECT person_id, funnel_stage, engagement_type_validation_status
FROM employees_performerprofile WHERE person_id = <person_id_ready>;

-- OMS5
SELECT person_id, funnel_stage, source_version, synced_at
FROM performers WHERE person_id = <person_id_ready>;
```

Проверьте `employees_integrationoutbox`: у события заполнен `published_at`.

#### OMS5 → OMS2: факты смен

1. Назначьте `performer_id_1` на смену через accept (S7).
2. OMS5 публикует `operations.shift.assigned` в `operations.performer.v1`.
3. OMS2 consumer обновляет `first_booked_at` и стадию `PERFORMER_BOOKED_SHIFT`.

Проверка `EMP-16` для соответствующего person:

- `first_booked_at` заполнен;
- `funnel_stage=PERFORMER_BOOKED_SHIFT`.
4. Переход основной смены в `A60_SETTLE` уже выполнен в S8. Не повторяйте его; проверьте публикацию OMS5 события `operations.shift.completed`.
5. OMS2 увеличивает `completed_shifts_count` до 1 и ставит `PERFORMER_FIRST_SHIFT_COMPLETED`.
6. Повторите с пятью сменами для стадии `PERFORMER_FIFTH_SHIFT_COMPLETED` (дорого, выполняется по желанию).

SQL:

```sql
SELECT person_id, fact_type, assignment_id, occurred_at
FROM employees_performershiftfact WHERE person_id = <person_id_1> ORDER BY occurred_at;

SELECT person_id, completed_shifts_count, first_booked_at, first_shift_completed_at,
       fifth_shift_completed_at, funnel_stage
FROM employees_performerprofile WHERE person_id = <person_id_1>;
```

#### OMS5 → OMS3/OMS4: `operations.shift.status_changed`

1. Выполните любой валидный переход (`OPS-10`).
2. OMS3 помечает report cache по `shift_id` как stale.
3. OMS4 принимает решение об уведомлении.
4. Audit consumer пишет событие в `oms-audit-*`.

Проверка Kafka:

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-console-consumer.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --topic operations.shift.status_changed --from-beginning --max-messages 3
```

Проверка consumer groups:

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-consumer-groups.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 --describe --group oms3.shift-status-cache
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-consumer-groups.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 --describe --group oms4.shift-status-notifications
```

Ожидается отсутствие роста lag после обработки.

Audit:

```powershell
kubectl -n oms port-forward svc/opensearch 9200:9200
# в другом терминале
curl.exe -s "http://localhost:9200/oms-audit-*/_search?q=shift_id:<shift_id>&size=5"
```

#### OMS1 → OMS2/OMS5: отзыв доступа

1. Отзовите роль (`AUTH-08`) или завершите период (`AUTH-10`).
2. Старый токен возвращает `401 token_revoked` на `AUTH-06`.
3. Проверьте старый токен на защищённых endpoint-ах OMS2 и OMS5 и запишите фактический статус; локальная проверка не гарантирует немедленный отказ после изменения auth_version.

Проверка:

```powershell
curl.exe -s -o NUL -w "%{http_code}`n" -H "Authorization: Bearer <old-token>" `
  http://api.oms.test/v1/people/<person_id_ready>/performer-profile
```

Запишите фактический код ответа. По текущей реализации downstream сервис может принять подписанный JWT до истечения срока действия, так как он не сверяет auth_version с OMS1.
#### OMS3 → OMS5: отчёт

`RPT-04` за ноябрь 2026 читает `GET /internal/shifts` OMS5. Если OMS5 недоступен, задача переходит в `failed` с ошибкой. Проверьте это, остановив OMS5 на время генерации (разрушительная проверка, выполняется отдельно).

## 9. Матрица покрытия запросов

Public-маршруты вызываются через `api_base_url`, ops-маршруты — через `ops_base_url`, прямые внутренние вызовы — через port-forward. В колонке «Запрос» указан operationId Postman; для health и прямых вызовов — метод и путь.

### 9.1. OMS1 Auth Service

| ID | Плоскость | Запрос | Положительно | Ветки и ошибки |
| --- | --- | --- | --- | --- |
| AUTH-01 | Ops | `GET /oms1/health` | `200` | — |
| AUTH-02 | Ops | `GET /oms1/health/live` | `200` | — |
| AUTH-03 | Ops | `GET /oms1/health/ready` | `200` | `503`, если недоступны БД, Kafka или JWT signing key |
| AUTH-04 | Public | `oms1UserToken` — `POST /v1/auth/token` | `200`, JWT | `401 invalid_token`; `422` пустые поля; вход по телефону без verified login method |
| AUTH-05 | Direct | `POST /auth/service-token` из `platform/contracts/postman_oms_microservices_collection.json` | `200`, service JWT | `401 invalid_token`; `422` пустой `client_secret` |
| AUTH-06 | Direct | `GET /auth/verify` | `200`, user или service claims | `401 invalid_token`; `401 token_revoked` |
| AUTH-07 | Ops | `oms1CreateRoleAssignment` — `POST /v1/users/{userId}/role-assignments` | `201`, `status=active` | `401`; `403` не admin; `404` user; `409 role_assignment_already_active`; `409 role_context_not_active`; `422 invalid_role_context` |
| AUTH-08 | Ops | `oms1RevokeRoleAssignment` — `POST /v1/role-assignments/{assignmentId}/revoke` | `200`, `status=revoked` | `401`; `403`; `404`; `409 last_administrator`; `422`; повтор возвращает `200` |
| AUTH-09 | Ops | `oms1CreateOperatorEmploymentPeriod` — `POST /v1/users/{userId}/operator-employment-periods` | `201`, период и назначение | `401`; `403`; `404`; `409 operator_employment_already_active`; `422 invalid_position_code`; `422 invalid_period`; `422 validation_error` |
| AUTH-10 | Ops | `oms1TerminateOperatorEmploymentPeriod` — `POST /v1/operator-employment-periods/{periodId}/terminate` | `200`, `status=terminated` | `401`; `403`; `404`; `409 operator_employment_period_conflict`; `422`; повтор с теми же значениями идемпотентен |
| AUTH-11 | Ops | `oms1CreateExternalMembership` — `POST /v1/users/{userId}/external-memberships` | `201`, `membership_id` | `401`; `403`; `404`; `409 external_membership_already_active`; `422 invalid_period` |
| AUTH-12 | Ops | `oms1RevokeExternalMembership` — `POST /v1/external-memberships/{membershipId}/revoke` | `200`, `status=revoked` | `401`; `403`; `404`; `409 external_membership_conflict`; `422`; повтор с теми же значениями возвращает `200` |
| AUTH-13 | Ops | `oms1SetPerformerLink` — `PUT /v1/users/{userId}/performer-link` | `200`, `person_id` | `401`; `403`; `404`; `409 person_account_conflict`; `422 validation_error`; старый токен после изменения возвращает `401 token_revoked` |

### 9.2. OMS2 Employee Service

| ID | Плоскость | Запрос | Положительно | Ветки и ошибки |
| --- | --- | --- | --- | --- |
| EMP-01 | Ops | `GET /oms2/health/` | `200` | — |
| EMP-02 | Ops | `GET /oms2/health/live/` | `200` | — |
| EMP-03 | Ops | `GET /oms2/health/ready/` | `200` | `503`, если БД, Kafka или `personal_data_keys` недоступны |
| EMP-07 | Public | `oms2CreatePerson` — `POST /v1/people` | `201`, `person_id` | `401`; `403`; `409 idempotency_key_reused`; `422` поля; `422 idempotency_key_required` |
| EMP-08 | Public | `oms2CreatePersonDocument` — `POST /v1/people/{personId}/documents` | `201`, `pending` | `401`; `403`; `404 person_not_found`; `422 invalid_document`; `409 idempotency_key_reused`; `422 idempotency_key_required` |
| EMP-09 | Public | `oms2VerifyPersonDocument` — `POST /v1/people/{personId}/documents/{documentId}/verify` | `200`, `verified` | `401`; `403`; `404`; `409 document_not_verified`; `409` identity conflict; `422` |
| EMP-10 | Public | `oms2ReplacePersonDocument` — `POST /v1/people/{personId}/documents/{documentId}/replace` | `200`, `replaced` | `401`; `403`; `404`; `409 replacement_document_invalid`; `422` |
| EMP-11 | Public | `oms2CreatePersonIdentifier` — `POST /v1/people/{personId}/identifiers` | `201`, `pending` | `401`; `403`; `404`; `422 invalid_identifier`; `409 idempotency_key_reused`; `422 idempotency_key_required` |
| EMP-12 | Public | `oms2VerifyPersonIdentifier` — `POST /v1/people/{personId}/identifiers/{identifierId}/verify` | `200`, `verified` | `401`; `403`; `404`; `409 identifier_identity_conflict`; `200 linked_existing_person` |
| EMP-13 | Public | `oms2ChangeLegalName` — `POST /v1/people/{personId}/legal-name-changes` | `200`, `name_version=2` | `401`; `403`; `404`; `409 name_history_conflict`; `422 source_document_required`; `422 validation_error`; `409 idempotency_key_reused`; `422 idempotency_key_required` |
| EMP-14 | Public | `oms2MergePeople` — `POST /v1/people/{duplicatePersonId}/merge` | `200`, `merged` | `401`; `403`; `404`; `409 person_already_merged`; `409 person_merge_conflict`; `422 validation_error`; `409 idempotency_key_reused`; `422 idempotency_key_required` |
| EMP-15 | Public | `oms2UpsertPerformerProfile` — `PUT /v1/people/{personId}/performer-profile` | `201` create, `200` update | `401`; `403`; `404`; `409 person_already_merged`; `422 engagement_type_not_selected`; `422 invalid_engagement_type` |
| EMP-16 | Public | `oms2GetPerformerProfile` — `GET /v1/people/{personId}/performer-profile` | `200`, массивы профиля | `401`; `403`; `404 person_not_found`; `404 performer_profile_not_found` |
| EMP-17 | Public | `oms2VerifyEngagementType` — `POST /v1/people/{personId}/performer-profile/engagement-type/verify` | `200`, `verified` | `401`; `403`; `404`; `409 engagement_type_already_validated`; `422` |
| EMP-18 | Public | `oms2CreatePerformerWorkPeriod` — `POST /v1/people/{personId}/work-periods` | `201`, `active` | `401`; `403`; `409 performer_profile_required`; `409 active_work_period_exists`; `409 work_period_conflict`; `422 engagement_type_mismatch`; `422` |
| EMP-19 | Public | `oms2TerminatePerformerWorkPeriod` — `POST /v1/work-periods/{workPeriodId}/terminate` | `200`, `terminated` | `401`; `403`; `404 work_period_not_found`; `409`; `422`; повтор с теми же значениями идемпотентен |
| EMP-20 | Public | `oms2CreatePersonAddress` — `POST /v1/people/{personId}/addresses` | `201` | `401`; `403`; `404`; `409 registration_address_exists`; `409 primary_work_address_exists`; `409 person_already_merged`; `422 invalid_address_type` |
| EMP-21 | Public | `oms2ListPersonAddresses` — `GET /v1/people/{personId}/addresses` | `200`, сортировка | `401`; `403`; `404` |
| EMP-22 | Public | `oms2SetPrimaryPersonAddress` — `POST /v1/people/{personId}/addresses/{addressId}/set-primary` | `200` | `401`; `403`; `404`; `422 invalid_address_type` |

### 9.3. OMS3 Report Service

| ID | Плоскость | Запрос | Положительно | Ветки и ошибки |
| --- | --- | --- | --- | --- |
| RPT-01 | Ops | `GET /oms3/health/` | `200` | — |
| RPT-02 | Ops | `GET /oms3/health/live/` | `200` | — |
| RPT-03 | Ops | `GET /oms3/health/ready/` | `200` | `503`, если БД или Kafka недоступны |
| RPT-04 | Public | `oms3StartReportTask` — `POST /v1/report-tasks` | `202`, `Location`, `Retry-After: 5` | `401`; `422` формат/даты/период; необязательный `Idempotency-Key` |
| RPT-05 | Public | `oms3GetReportTaskStatus` — `GET /v1/report-tasks/{taskId}` | `200`, `queued`/`running`/`completed` | `401`; `404`; `Retry-After` |
| RPT-06 | Public | `oms3CancelReportTask` — `DELETE /v1/report-tasks/{taskId}` | `204` | `401`; `404`; `409` completed/cancelled |
| RPT-07 | Public | `oms3DownloadReport` — `GET /v1/report-tasks/{taskId}/download` | `200`, XLSX | `401`; `404`; `409 Report is not ready`; `410 Report file expired` |
| RPT-08 | Ops | `oms3ListReportProblemEvents` — `GET /v1/reports/problem-events` | `200`, cursor | `401`; `403`; `422` фильтры/limit/cursor |
| RPT-09 | Ops | `oms3GetReportProblemEvent` — `GET /v1/reports/problem-events/{problemEventId}` | `200`, карточка | `401`; `403`; `404` |
| RPT-10 | Ops | `oms3ReprocessReportProblemEvent` — `POST /v1/reports/problem-events/{problemEventId}/reprocess` | `200`, `retrying`/`resolved` | `401`; `403`; `404`; `409 problem_event_not_reprocessable`; `422` comment |
| RPT-11 | Ops | `oms3IgnoreReportProblemEvent` — `POST /v1/reports/problem-events/{problemEventId}/ignore` | `200`, `ignored` | `401`; `403`; `404`; `409 problem_event_not_ignorable`; `422` comment |
| RPT-12 | Ops | `oms3ManualReviewReportProblemEvent` — `POST /v1/reports/problem-events/{problemEventId}/manual-review` | `200`, `manual_review` | `401`; `403`; `404`; `409 problem_event_not_reviewable`; `422` comment |
| RPT-13 | Ops | `oms3DlqReportProblemEvent` — `POST /v1/reports/problem-events/{problemEventId}/dlq` | `200`, `dlq` | `401`; `403`; `404`; `409 problem_event_not_dlqable`; `422` comment |

### 9.4. OMS4 Notification Service

| ID | Плоскость | Запрос | Положительно | Ветки и ошибки |
| --- | --- | --- | --- | --- |
| NTF-01 | Ops | `GET /oms4/health/` | `200` | — |
| NTF-02 | Ops | `GET /oms4/health/live/` | `200` | — |
| NTF-03 | Ops | `GET /oms4/health/ready/` | `200` | `503`, если БД или Kafka недоступны; RabbitMQ и SMTP не проверяются |
| NTF-04 | Public | `oms4SendEmailNotification` — `POST /v1/notifications/email` | `200`, `queued` | `401`; `422` email/поля; `503 Email command queue is unavailable`; retry/DLQ |
| NTF-05 | Ops | `oms4ListNotificationProblemEvents` — `GET /v1/notifications/problem-events` | `200`, cursor | `401`; `403`; `422` фильтры/limit/cursor |
| NTF-06 | Ops | `oms4GetNotificationProblemEvent` — `GET /v1/notifications/problem-events/{problemEventId}` | `200`, карточка | `401`; `403`; `404` |
| NTF-07 | Ops | `oms4ReprocessNotificationProblemEvent` — `POST /v1/notifications/problem-events/{problemEventId}/reprocess` | `200`, `retrying`/`resolved` | `401`; `403`; `404`; `409`; `422` comment |
| NTF-08 | Ops | `oms4IgnoreNotificationProblemEvent` — `POST /v1/notifications/problem-events/{problemEventId}/ignore` | `200`, `ignored` | `401`; `403`; `404`; `409`; `422` comment |
| NTF-09 | Ops | `oms4ManualReviewNotificationProblemEvent` — `POST /v1/notifications/problem-events/{problemEventId}/manual-review` | `200`, `manual_review` | `401`; `403`; `404`; `409`; `422` comment |
| NTF-10 | Ops | `oms4MoveNotificationProblemEventToDlq` — `POST /v1/notifications/problem-events/{problemEventId}/dlq` | `200`, `dlq` | `401`; `403`; `404`; `409`; `422` comment |

### 9.5. OMS5 Operations Service

| ID | Плоскость | Запрос | Положительно | Ветки и ошибки |
| --- | --- | --- | --- | --- |
| OPS-01 | Ops | `GET /oms5/health` | `200` | — |
| OPS-02 | Ops | `GET /oms5/health/live` | `200` | — |
| OPS-03 | Ops | `GET /oms5/health/ready` | `200` | `503`, если БД или Kafka недоступны |
| OPS-04 | Ops | `GET /oms5/health/` | `200` | — |
| OPS-05 | Ops | `GET /oms5/health/live/` | `200` | — |
| OPS-06 | Ops | `GET /oms5/health/ready/` | `200` | `503`, если БД или Kafka недоступны |
| OPS-07 | Public | `oms5CreateClient` — `POST /v1/clients` | `201` | `401`; `403 operator_role_required`; `404 client_not_found`; `422 invalid_parent_type`; `422` тип/координаты |
| OPS-08 | Public | `oms5CreateShift` — `POST /v1/shifts` | `201`, `A00_DRAFT` | `401`; `403 organization_scope_violation`; `404 client_not_found`; `422 invalid_client_type`; `422`; `409 reporting_period_closed` |
| OPS-09 | Direct | `POST /internal/performers/sync` | `200`, проекция | `401 service_token_required`; `422` person/version; поле `employee_id` игнорируется |
| OPS-10 | Public | `oms5TransitionShift` — `POST /v1/shifts/{shiftId}/transition` | `200`, shift и history | `401`; `403 operator_role_required`; `404`; `409 invalid_shift_transition`; `422` close_reason |
| OPS-11 | Public | `oms5GetShiftHistory` - `GET /v1/shifts/{shiftId}/history` | `200`, массив | `401` без Bearer; `404` |
| OPS-12 | Public | `oms5CreateOfferCampaign` — `POST /v1/shifts/{shiftId}/offer-campaigns` | `200`, campaign и offers | `401`; `403`; `404`; `409 shift_not_sourcing`; `409 performer_not_ready`; `409 performer_inactive`; `409 performer_merged`; `409 self_assignment_not_allowed`; `422`; расхождение `public_url` из раздела 5 |
| OPS-13 | Public | `oms5GetShiftOffer` — `GET /v1/shift-offers/{token}` | `200`, `available=true` | `404 offer_token_not_found`; `available=false` с `reason` |
| OPS-14 | Public | `oms5MarkShiftOfferViewed` — `POST /v1/shift-offers/{token}/viewed` | `200`, `logged` | `404`; повтор логирует ещё один просмотр |
| OPS-15 | Public | `oms5AcceptShiftOffer` — `POST /v1/shift-offers/{token}/accept` | `200`, `won` и assignment | `404`; `409 offer_lost`; `409 token_expired`; `409 shift_not_sourcing`; `409 performer_not_ready` |
| OPS-16 | Public | `oms5DeclineShiftOffer` — `POST /v1/shift-offers/{token}/decline` | `200`, `declined` | `404`; повтор идемпотентен |
| OPS-17 | Direct | `POST /internal/shifts/auto-close-unfilled` | `200`, `count` | `401` без `OMS5_INTERNAL_SERVICE_SECRET`; закрывает все подходящие `A20_SOURCING` |
| OPS-18 | Public | `oms5CreateTimesheet` — `POST /v1/timesheets` | `200`, `submitted` | `401`; `403 operator_role_required`; `404` shift/performer; `422` hours/date |
| OPS-19 | Ops | `oms5OperationsSummary` — `GET /v1/operations/summary` | `200`, counts | `401`; `403 operator_role_required` |
| OPS-20 | Direct | `GET /internal/shifts` | `200`, смены за период | `401 internal_service_token_required`; `422 invalid_period`; `422 period_too_large`; `422` без параметра |
| OPS-21 | Direct | `GET /external/assignment-stats` | `200`, counts | `401`; `403 external_user_scope_required` |
| OPS-22 | Direct | `GET /internal/performers/by-person/{personId}` | `200`, проекция | `401 service_token_required`; `404 performer_not_found`; `422 validation_error` |

### 9.6. Расширения контрактов OMS1, OMS2, OMS4 и OMS5

Запросы ниже входят в актуальные public и ops коллекции, но не входят в базовый сквозной сценарий S1–S12. Для ручной проверки найдите запрос в Postman по operationId; ожидаемые коды и схемы смотрите в соответствующем OpenAPI-бандле.

#### OMS1: регистрация, сессии и восстановление пароля

- `oms1StartRegistrationPhoneVerification` — `POST /v1/auth/registration/phone-verifications`, отправка OTP для регистрации исполнителя.

```text
oms1StartRegistrationPhoneVerification
```

- `oms1ConfirmRegistrationPhoneVerification` — `POST /v1/auth/registration/phone-verifications/{challengeId}/confirm`, подтверждение OTP.

```text
oms1ConfirmRegistrationPhoneVerification
```

- `oms1CompleteRegistration` — `POST /v1/auth/registration`, завершение регистрации исполнителя.

```text
oms1CompleteRegistration
```

- `oms1StartPasswordReset` — `POST /v1/auth/password-reset/requests`, запрос OTP для сброса пароля.

```text
oms1StartPasswordReset
```

- `oms1ConfirmPasswordReset` — `POST /v1/auth/password-reset/confirm`, подтверждение сброса пароля.

```text
oms1ConfirmPasswordReset
```

- `oms1GetCurrentUser` — `GET /v1/auth/me`, текущая учётная запись.

```text
oms1GetCurrentUser
```

- `oms1RefreshSession` — `POST /v1/auth/refresh`, ротация refresh-токена.

```text
oms1RefreshSession
```

- `oms1Logout` — `POST /v1/auth/logout`, отзыв текущей сессии.

```text
oms1Logout
```

#### OMS2: самостоятельный профиль исполнителя и рейтинг

- `oms2GetMePerformerProfile` — `GET /v1/me/performer-profile`, собственный профиль исполнителя.

```text
oms2GetMePerformerProfile
```

- `oms2CreateMeDocument` — `POST /v1/me/documents`, добавление собственного документа.

```text
oms2CreateMeDocument
```

- `oms2UpdateMeEngagementType` — `PUT /v1/me/performer-profile/engagement-type`, выбор или смена типа оформления.

```text
oms2UpdateMeEngagementType
```

- `oms2UpsertMeIdentifier` — `PUT /v1/me/identifiers/{identifierType}`, добавление или замена ИНН/СНИЛС.

```text
oms2UpsertMeIdentifier
```

- `oms2VerifyPersonContact` — `POST /v1/people/{personId}/contacts/{contactId}/verify`, подтверждение или отклонение email-контакта.

```text
oms2VerifyPersonContact
```

- `oms2UnblockPerformerRating` — `POST /v1/people/{personId}/performer-rating/unblock`, ручная разблокировка рейтинга исполнителя.

```text
oms2UnblockPerformerRating
```

#### OMS4: каналы уведомлений, Telegram и ссылки на офферы

- `oms4ListNotificationChannels` — `GET /v1/notification-channels`, каналы уведомлений исполнителя.

```text
oms4ListNotificationChannels
```

- `oms4UpdatePreferredNotificationChannel` — `PUT /v1/notification-channels/preferred`, выбор предпочитаемого канала.

```text
oms4UpdatePreferredNotificationChannel
```

- `oms4CreateTelegramLink` — `POST /v1/notification-channels/telegram/link`, одноразовая ссылка привязки Telegram.

```text
oms4CreateTelegramLink
```

- `oms4ConfirmTelegramLink` — `POST /v1/notification-channels/telegram/link/{link_id}/confirm`, подтверждение привязки из PWA.

```text
oms4ConfirmTelegramLink
```

- `oms4DeleteTelegramBinding` — `DELETE /v1/notification-channels/telegram`, отключение текущей привязки Telegram.

```text
oms4DeleteTelegramBinding
```

- `oms4TelegramWebhook` — `POST /v1/webhooks/telegram`, приём обновлений Telegram Bot API.

```text
oms4TelegramWebhook
```

- `oms4FollowOfferLink` — `GET /v1/offer-links/{token}`, переход по ссылке отслеживания оффера.

```text
oms4FollowOfferLink
```

- `oms4ConfirmOfferLink` — `POST /v1/offer-links/{token}/confirm`, подтверждение перехода со страницы оффера.

```text
oms4ConfirmOfferLink
```

#### OMS4 ops: настройки доставки уведомлений

- `oms4ListNotificationSettings` — `GET /v1/notification-settings`, эффективные значения настроек доставки: значение, default, источник, режим применения и ограничения.

```text
oms4ListNotificationSettings
```

- `oms4PatchNotificationSettings` — `PATCH /v1/notification-settings`, атомарное обновление overrides редактируемых настроек. Значение `null` удаляет override и возвращает default.

```text
oms4PatchNotificationSettings
```

Оба запроса требуют operator JWT в `Authorization: Bearer {{access_token}}`. `GET` разрешён ролям manager, supervisor и administrator, `PATCH` — только administrator. Read-only настройки, секреты и расписание CronJob изменить нельзя; неизвестный ключ или значение вне ограничений дают `422`. После `PATCH` проверьте audit-событие и повторите `GET`.

#### OMS5: каталог смен, бронирования и корректировки

- `oms5ListAvailableShifts` — `GET /v1/shifts/available`, каталог доступных смен.

```text
oms5ListAvailableShifts
```

- `oms5GetCatalogShift` — `GET /v1/shifts/{shiftId}`, детальная карточка смены.

```text
oms5GetCatalogShift
```

- `oms5UpdateShift` — `PATCH /v1/shifts/{shiftId}`, изменение оплаты и параметров публикации смены.

```text
oms5UpdateShift
```

- `oms5CreateShiftBooking` — `POST /v1/shifts/{shiftId}/bookings`, бронирование смены из каталога.

```text
oms5CreateShiftBooking
```

- `oms5ListBookings` — `GET /v1/bookings`, история бронирований исполнителя.

```text
oms5ListBookings
```

- `oms5GetBooking` — `GET /v1/bookings/{bookingId}`, деталь истории бронирования.

```text
oms5GetBooking
```

- `oms5CancelBooking` — `POST /v1/bookings/{bookingId}/cancel`, отмена бронирования.

```text
oms5CancelBooking
```

- `oms5DecideShiftAbsence` — `POST /v1/shifts/{shiftId}/absence-decisions`, подтверждение или отклонение неявки исполнителя.

```text
oms5DecideShiftAbsence
```

- `oms5CorrectShiftOutcome` — `POST /v1/shifts/{shiftId}/outcome-corrections`, корректировка результата закрытой смены.

```text
oms5CorrectShiftOutcome
```

#### OMS5 ops: тарифные карты и настройки операций

- `oms5CreateRateCard` — `POST /v1/operations/rate-cards`, создание черновика тарифной карты клиента.

```text
oms5CreateRateCard
```

- `oms5UpdateRateCard` — `PATCH /v1/operations/rate-cards/{cardId}`, изменение или активация тарифной карты.

```text
oms5UpdateRateCard
```

- `oms5UpsertRateCardLine` — `PUT /v1/operations/rate-cards/{cardId}/lines`, создание или обновление строки тарифной карты.

```text
oms5UpsertRateCardLine
```

- `oms5UpdateOperationsSettings` — `PATCH /v1/operations/settings`, изменение глобальных настроек операций.

```text
oms5UpdateOperationsSettings
```

## 10. Проверки в PostgreSQL и Kafka

### 10.1. OMS1

```sql
SELECT username, person_id, is_active, auth_version FROM users ORDER BY username;
SELECT user_id, role_code, status, valid_from, valid_to, operator_employment_period_id, membership_id
FROM access_role_assignments ORDER BY valid_from DESC;
SELECT id, user_id, status, starts_at, ends_at FROM operator_employment_periods;
SELECT id, user_id, organization_id, status, valid_from, valid_to FROM external_organization_memberships;
```

### 10.2. OMS2

```sql
SELECT id, surname, firstname, identity_status, name_version, merged_into_id
FROM employees_employeepersinfo ORDER BY id DESC LIMIT 10;

SELECT person_id, profile_status, engagement_type, engagement_type_validation_status,
       medical_book_status, funnel_stage, completed_shifts_count
FROM employees_performerprofile ORDER BY person_id DESC LIMIT 10;

SELECT person_id, document_type, verification_status, status, is_primary
FROM employees_persondocument ORDER BY id DESC LIMIT 10;

SELECT person_id, identifier_type, verification_status, status
FROM employees_personidentifier ORDER BY id DESC LIMIT 10;

SELECT person_id, status, starts_at, ends_at, personnel_number
FROM employees_performerworkperiod ORDER BY id DESC LIMIT 10;

SELECT person_id, address_type, is_primary, city
FROM employees_personaddress ORDER BY id DESC LIMIT 10;

SELECT id, event_type, published_at, created_at
FROM employees_integrationoutbox ORDER BY created_at DESC LIMIT 10;
```

### 10.3. OMS3

```sql
SELECT task_id, status, progress, parameters, result, error, created_at, completed_at
FROM report_tasks ORDER BY created_at DESC LIMIT 10;

SELECT id, event_id, status, error_type, error_code, consumer_service, attempt_count
FROM problem_events ORDER BY created_at DESC LIMIT 20;

SELECT problem_event_id, action, status, actor_id, trace_id, created_at
FROM problem_event_actions ORDER BY created_at DESC LIMIT 20;
```

### 10.4. OMS4

```sql
SELECT notification_id, status, retry_count, error_message, created_at, updated_at, sent_at
FROM notification_deliveries ORDER BY created_at DESC LIMIT 10;

SELECT id, event_id, status, error_type, error_code, consumer_service
FROM problem_events ORDER BY created_at DESC LIMIT 20;
```

### 10.5. OMS5

```sql
SELECT id, external_id, name, client_type_code, parent_client_id
FROM clients ORDER BY created_at DESC LIMIT 10;

SELECT id, client_id, status, assigned_performer_id, close_reason, failure_reason,
       auto_closed, starts_at, ends_at
FROM shifts ORDER BY created_at DESC LIMIT 10;

SELECT shift_id, from_status, to_status, transition_code, reason, occurred_at
FROM shift_status_history WHERE shift_id = '<shift_id>' ORDER BY occurred_at;

SELECT id, shift_id, performer_id, status, engagement_type, assigned_at
FROM shift_assignments WHERE shift_id = '<shift_id>';

SELECT id, shift_id, performer_id, status, expires_at, responded_at
FROM shift_offers WHERE shift_id = '<shift_id>' ORDER BY sent_at;

SELECT id, shift_id, status, created_by_user_id, created_by_person_id, created_at
FROM offer_campaigns WHERE shift_id = '<shift_id>';

SELECT offer_id, viewed_at, ip_address, user_agent
FROM shift_offer_views WHERE offer_id = '<offer_id>' ORDER BY viewed_at;

SELECT id, performer_id, shift_id, work_date, hours, status
FROM timesheets ORDER BY created_at DESC LIMIT 10;

SELECT person_id, funnel_stage, source_version, merged_into_performer_id
FROM performers ORDER BY synced_at DESC LIMIT 10;

SELECT id, event_type, published_at, created_at
FROM operations_outbox ORDER BY created_at DESC LIMIT 10;
```

### 10.6. Kafka

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-topics.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 --list

kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-consumer-groups.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 --list

kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-consumer-groups.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 --describe --group oms5.people.performer

kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-consumer-groups.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 --describe --group oms2.operations.performer
```

Ожидается отсутствие роста lag после обработки. Топики `people.performer.v1`, `people.access.v1`, `operations.performer.v1`, `operations.shift.status_changed` существуют.

## 11. Критерии приёмки

Прогон считается выполненным, если:

1. Выполнен положительный сценарий для 87 public/ops запросов, семи прямых внутренних endpoint-ов и всех health QA ID.
2. Для каждого public/ops запроса и внутреннего endpoint-а выполнены положительный сценарий и предусмотренные ветви; для health выполнены базовые и изолированные readiness-проверки.
3. Неожиданных `5xx` нет. Плановые `503` при остановке зависимостей зафиксированы и восстановлены.
4. Side effects подтверждены в PostgreSQL и Kafka для:
   - создания Person, документов, идентификаторов, профиля и периода работы;
   - создания клиента, смены, кампании, предложения, назначения и табеля;
   - переходов смены и истории;
   - отчёта shifts и скачивания XLSX;
   - email-доставки;
   - problem events и ручных действий.
5. Межсервисные проекции, факты и события проверены; отдельно записано фактическое распространение отзыва JWT.
6. Все расхождения записаны в дефект-лог с идентификатором запроса, временем, телом ответа и корреляцией.

## 12. Дефект-лог

```markdown
| ID | Запрос | Ожидание | Факт | Воспроизведение | Severity | Статус |
| --- | --- | --- | --- | --- | --- | --- |
```

Severity:

- `blocker` — endpoint недоступен или данные теряются;
- `critical` — неверный бизнес-результат, обход правила;
- `major` — неверный код/статус, отсутствует side effect;
- `minor` — расхождение контракта без влияния на сценарий;
- `info` — известное ограничение MVP.

## 13. Очистка и повторный прогон

Самый надёжный способ — повторить сброс по `OMS5-INT-0003`. Сброс удаляет схемы OMS1, OMS2, OMS5 и topic-и, но не трогает OMS3/OMS4. Problem events и отчёты OMS3/OMS4 сохраняются.

Если сброс недоступен, удалите только QA-сущности. Перед удалением проверьте, что идентификаторы принадлежат прогону (`QA-`, `qa.`). Не удаляйте данные других проверок.

```sql
-- OMS5: только клиенты, созданные этим сценарием.
-- Замените <run> своим суффиксом и проверьте список ID перед удалением; импорт QA-STORE-* сюда не входит.
CREATE TEMP TABLE qa_cleanup_clients AS
SELECT id FROM clients
WHERE external_id IN (
    'QA-HEAD-<run>',
    'QA-DIV-<run>',
    'QA-OBJ-<run>',
    'QA-AUTO-<run>',
    'QA-EXT-<run>',
    'QA-EXT-DIV-<run>',
    'QA-EXT-OBJ-<run>'
);
DELETE FROM shift_assignments WHERE shift_id IN (SELECT id FROM shifts WHERE client_id IN (SELECT id FROM qa_cleanup_clients));
DELETE FROM timesheets WHERE shift_id IN (SELECT id FROM shifts WHERE client_id IN (SELECT id FROM qa_cleanup_clients));
DELETE FROM shift_offer_views WHERE offer_id IN (SELECT id FROM shift_offers WHERE shift_id IN (SELECT id FROM shifts WHERE client_id IN (SELECT id FROM qa_cleanup_clients)));
DELETE FROM shift_offers WHERE shift_id IN (SELECT id FROM shifts WHERE client_id IN (SELECT id FROM qa_cleanup_clients));
DELETE FROM offer_campaigns WHERE shift_id IN (SELECT id FROM shifts WHERE client_id IN (SELECT id FROM qa_cleanup_clients));
DELETE FROM shift_status_history WHERE shift_id IN (SELECT id FROM shifts WHERE client_id IN (SELECT id FROM qa_cleanup_clients));
DELETE FROM shifts WHERE client_id IN (SELECT id FROM qa_cleanup_clients);
DELETE FROM clients WHERE id IN (SELECT id FROM qa_cleanup_clients);

-- OMS2: QA-персоны и дочерние строки
-- Выполняйте только для person_id, созданных в этом прогоне.
```

Удаление в OMS2 требует удаления дочерних таблиц (`employees_personaddress`, `employees_persondocument`, `employees_personidentifier`, `employees_personnamehistory`, `employees_performerworkperiod`, `employees_performerprofile`, `employees_personcontact`, `employees_personmerge`) и затем `employees_employeepersinfo`. Это разрушительная операция. Если нет уверенности в идентификаторах, используйте сброс.

После очистки восстановите:

- MailHog и RabbitMQ в 1 реплику;
- `qa.operator.1` без `person_id`;
- `qa.external.1` без активной роли и членства;
- смены, которые использовались для auto-close, не нужны.

## 14. Чек-лист подготовки и прогона

- [ ] `kubectl` на `kind-oms-cluster`.
- [ ] Все workload `Ready`.
- [ ] Gateway отвечает `200` на пяти health.
- [ ] `OMS2_SERVICE_SECRET` добавлен в `oms5-secret`, OMS5 перезапущен.
- [ ] `OMS5_INTERNAL_SERVICE_SECRET` добавлен в `oms3-secret` и `oms5-secret`, оба сервиса перезапущены.
- [ ] `service_token` и `internal_service_token` заполнены сырыми секретами OMS2 и OMS5.
- [ ] Public и ops коллекции импортированы; Path Variables заполняются по шагам.
- [ ] `qa.operator.1` и `qa.operator.2` получают токены.
- [ ] К нужным шагам сохранены `person_id_ready` и `person_id_period` (S4-S5), `person_id_manual_sync` (OPS-09) и два готовых `performer_id` (S7).
- [ ] Перед AUTH-11 и OPS-08 созданы все семь клиентов: `head_client_id`, `division_client_id`, `object_client_id`, `autonomous_object_client_id`, `external_org_client_id`, `external_division_client_id`, `external_object_client_id`.
- [ ] MailHog и RabbitMQ доступны.
- [ ] Kafka topic-и и consumer groups на месте.
- [ ] Записан baseline счётчиков OMS1/OMS2/OMS5.
- [ ] Записан baseline problem events OMS3/OMS4.