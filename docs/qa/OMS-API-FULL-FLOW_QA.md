# OMS API full-flow QA

Сквозной сценарий проверки пяти сервисов OMS по всем запросам Postman-коллекции. Документ покрывает предусловия, настройки окружения, порядок выполнения, положительные и отрицательные ветки, проверки side effects в PostgreSQL и Kafka.

## Быстрый старт

1. Проверьте кластер и Gateway по разделу 4.1.
2. Настройте `OMS2_SERVICE_SECRET` и `OMS5_INTERNAL_SERVICE_SECRET` по разделам 4.3 и 4.4.
3. Импортируйте `platform/contracts/postman_oms_microservices_collection.json`.
4. Заполните переменные коллекции: `access_token`, `oms2_service_secret`, `oms5_internal_service_secret`, path-параметры и ID сущностей.
5. Получите токены по разделу 7.1.
6. Выполняйте шаги S1–S12 по порядку. Для каждого запроса сверяйтесь с матрицей раздела 9.

Если стенд не сбрасывается, начните с текущих данных: раздел 4.5, режим «текущие данные».

## 1. Область проверки

| Сервис                    | Запросов в коллекции | Что проверяется                                                                                                                 |
| ------------------------- | --------------------:| ------------------------------------------------------------------------------------------------------------------------------- |
| OMS1 Auth Service         | 13                   | health, пользовательский и сервисный JWT, проверка токена, роли, периоды найма, внешние членства, связь user → person           |
| OMS2 Employee Service     | 19                   | health, Person, документы, ИНН/СНИЛС, смена имени, merge, профиль исполнителя, периоды работы, адреса                            |
| OMS3 Report Service       | 13                   | health, асинхронные отчёты, отмена, скачивание XLSX, problem events                                                             |
| OMS4 Notification Service | 10                   | health, постановка email в RabbitMQ, доставка через MailHog, problem events                                                     |
| OMS5 Operations Service   | 23                   | health, клиенты, смены, FSM, предложения, public offers, табели, internal API, сводка, внешняя статистика, проекция исполнителя |

Всего 78 запросов. Полный перечень с идентификаторами находится в разделе 9.

Сценарий проверяет не только HTTP-коды. Для каждой ключевой операции фиксируются записи в БД, события Kafka и изменения в связанном сервисе.

## 2. Артефакты

| Файл                                                                                  | Назначение                                                           |
| ------------------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| `platform/docs/qa/OMS-API-FULL-FLOW_QA.md`                                            | этот сценарий                                                        |
| `platform/contracts/openapi_oms_microservices.json`                                   | источник истины для API-контракта                                    |
| `platform/contracts/postman_oms_microservices_collection.json`                        | рабочая Postman-коллекция, собранная из OpenAPI                      |
| `platform/scripts/generate_postman_collection.py`                                     | генератор коллекции из OpenAPI                                       |
| `platform/docs/qa/OMS5-INT-0003_QA_shifts_import.md`                                  | сброс dev-контура и импорт операторов, исполнителей, клиентов и смен |
| `platform/docs/qa/OMS-ADMIN-0001-0003_INFRA-OPS-0005_QA_problem_events_end_to_end.md` | углублённая проверка problem events, retry, DLQ, audit               |
| `platform/docs/qa/OMS5-INT-0001_QA_shift_status_changed_kafka.md`                     | проверка Kafka-события `operations.shift.status_changed`             |
| `platform/docs/qa/OMS5-INT-0002_QA_problem_events_retry_pending_dlq.md`               | проверка retry, pending и DLQ                                        |

Коллекция генерируется из OpenAPI. Path-параметры в ней именованные (`{{personId}}`, `{{shiftId}}`, `{{documentId}}` и т.д.), service token берётся из `{{oms2_service_secret}}`, а internal token OMS5 — из `{{oms5_internal_service_secret}}`. Идентификаторы `AUTH-01`, `EMP-01` и далее в разделе 9 — метки шагов этого сценария. Имя запроса в Postman начинается с кода сервиса; точное имя для копирования указано в блоке кода перед соответствующим шагом.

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
- доступ к `http://api.oms.test` (Gateway);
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
curl.exe -s -o NUL -w "%{http_code}`n" http://api.oms.test/oms1/health/
curl.exe -s -o NUL -w "%{http_code}`n" http://api.oms.test/oms2/health/
curl.exe -s -o NUL -w "%{http_code}`n" http://api.oms.test/oms3/health/
curl.exe -s -o NUL -w "%{http_code}`n" http://api.oms.test/oms4/health/
curl.exe -s -o NUL -w "%{http_code}`n" http://api.oms.test/oms5/health/
```

Все пять запросов должны вернуть `200`. Если `oms.local` не разрешается, добавьте в `C:\Windows\System32\drivers\etc\hosts` строку `127.0.0.1 oms.local` или используйте `curl.exe -H "Host: oms.local" http://localhost/...`.

### 4.2. Секреты

Секреты не хранятся в Git и не печатаются в отчёт. Получите их в переменные PowerShell:

```powershell
$oms2ServiceSecretB64 = kubectl -n oms get secret oms1-secret -o jsonpath='{.data.OMS2_SERVICE_SECRET}'
$oms2ServiceSecret = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($oms2ServiceSecretB64))
$adminPassword = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String((kubectl -n oms get secret oms1-secret -o jsonpath='{.data.ADMIN_INITIAL_PASSWORD}')))
```

`$oms2ServiceSecret` — общий секрет OMS2. Он нужен для заголовка `X-Service-Token` в двух внутренних endpoint-ах OMS5 и в публичном чтении проекции исполнителя. Это не JWT из `/v1/auth/service-token`.

`$adminPassword` нужен только как резервный доступ, если QA-операторы отсутствуют. Основной сценарий использует `qa.operator.1`.

### 4.3. Настройка OMS5: `OMS2_SERVICE_SECRET`

Если в `oms5-secret` нет ключа `OMS2_SERVICE_SECRET`, переменная окружения OMS5 пустая, поэтому `POST /internal/performers/sync`, `GET /internal/performers/by-person/{personId}` и `GET /v1/performers/{performerId}` возвращают `401 service_token_required` даже с правильным секретом.

Проверка:

```powershell
kubectl -n oms exec deploy/oms5 -- python -c "from app.settings import settings; print(len(settings.oms2_service_secret or ''))"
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
kubectl -n oms exec deploy/oms5 -- python -c "from app.settings import settings; print(len(settings.oms2_service_secret or ''))"
# Внутренние performer endpoints не публикуются на api.oms.test.
# port-forward запускается в отдельном терминале.
kubectl -n oms port-forward deploy/oms5 8000:80
curl.exe -s -o NUL -w "%{http_code}`n" -H "X-Service-Token: $oms2ServiceSecret" http://127.0.0.1:8000/internal/performers/by-person/1
```

Ожидается ненулевая длина и `200` (person `1` существует после импорта из `OMS5-INT-0003`). Если `person 1` отсутствует, возьмите любой `person_id` из OMS2.

Без этого шага три запроса `OPS-09`, `OPS-22`, `OPS-23` не проходят положительный сценарий.

### 4.4. Internal token OMS3 → OMS5

OMS3 читает смены для отчёта через `GET /v1/internal/shifts` в OMS5. Endpoint защищён заголовком `X-Service-Token`, значение берётся из `OMS5_INTERNAL_SERVICE_SECRET`. Секрет должен совпадать в `oms3-secret` и `oms5-secret`.

Сгенерируйте значение и запишите его в оба секрета:

```powershell
$internalSecret = -join (1..64 | ForEach-Object { '{0:x}' -f (Get-Random -Maximum 16) })
$internalB64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($internalSecret))

kubectl -n oms patch secret oms5-secret --type merge -p ('{"data":{"OMS5_INTERNAL_SERVICE_SECRET":"' + $internalB64 + '"}}')
kubectl -n oms patch secret oms3-secret --type merge -p ('{"data":{"OMS5_INTERNAL_SERVICE_SECRET":"' + $internalB64 + '"}}')

kubectl -n oms rollout restart deploy/oms5 deploy/oms3
kubectl -n oms rollout status deploy/oms5
kubectl -n oms rollout status deploy/oms3
```

Проверка:

```powershell
curl.exe -s -o NUL -w "without=%{http_code}`n" "http://api.oms.test/v1/internal/shifts?startsAtFrom=2026-11-01T00:00:00Z&startsAtTo=2026-11-30T23:59:59Z"
curl.exe -s -o NUL -w "with=%{http_code}`n" -H "X-Service-Token: $internalSecret" "http://api.oms.test/v1/internal/shifts?startsAtFrom=2026-11-01T00:00:00Z&startsAtTo=2026-11-30T23:59:59Z"
```

Ожидается `without=401`, `with=200`. Без этого шага задача `RPT-04` для `reportType=shifts` завершится ошибкой, потому что OMS3 не сможет прочитать смены.

### 4.5. Данные стенда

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

Если стенд не сбрасывается, используйте текущие данные и создавайте собственные сущности через API. Идентификаторы в этом случае отличаются от примеров; все они берутся из ответов и SQL-запросов раздела 7.2.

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

Открытых расхождений нет. Контракт и код обновлены в одном breaking-релизе `3.0.0`: legacy-пути `/api/employees/*`, поле `personnel_number` в `EmployeeCreate` и поле `employee_id` в `PerformerSync` удалены. При повторной проверке убедитесь, что стенд обновлён.

Если стенд снова откроют наружу без Gateway, это уже вопрос сетевой политики, а не контракта API.

## 6. Настройка Postman

### 6.1. Импорт

1. Откройте Postman.
2. Импортируйте `platform/contracts/postman_oms_microservices_collection.json`.
3. Откройте Variables коллекции и заполните значения из таблицы 6.2.
4. Убедитесь, что все base URL (`oms1_base_url`–`oms5_base_url`) указывают на `http://api.oms.test`.

Секреты и ID удобнее держать в локальном окружении Postman, которое не коммитится в Git. Имя окружения выберите самостоятельно; файл окружения в репозитории не нужен.

Если установлен Postman CLI, отдельный запрос можно выполнить командой:

```powershell
postman collection run platform/contracts/postman_oms_microservices_collection.json `
  -i "OMS1 user token (username or verified phone)"
```

`-i` принимает полное имя запроса.

### 6.2. Переменные коллекции

Заполните переменные до первого запроса.

| Переменная                                   | Значение                                       | Как получить                                                        |
| -------------------------------------------- | ---------------------------------------------- | ------------------------------------------------------------------- |
| `oms1_base_url` … `oms5_base_url`            | `http://api.oms.test`                             | уже заполнено                                                       |
| `oms2_service_secret`                        | сырой секрет OMS2                              | раздел 4.2                                                          |
| `oms5_internal_service_secret`               | секрет OMS3 → OMS5                             | раздел 4.4                                                          |
| `access_token`                               | JWT `qa.operator.1`                            | `AUTH-04`, скрипт запроса сохранит автоматически                    |
| `service_token`                              | JWT сервиса OMS2                               | `AUTH-05`, скрипт сохранит автоматически                            |
| `user_id_admin`                              | `user_id` из `AUTH-06` для `qa.operator.1`     | `AUTH-06`                                                           |
| `user_id_manager`                            | `user_id` для `qa.operator.2`                  | `AUTH-06`                                                           |
| `user_id_rbac`                               | `user_id` для `qa.operator.4`                  | `AUTH-06`                                                           |
| `user_id_external`                           | `user_id` для `qa.external.1`                  | `AUTH-06`                                                           |
| `report_from`, `report_to`                   | `2026-11-01T00:00:00Z`, `2026-11-30T23:59:59Z` | подставьте в URL `RPT-04` вручную или создайте локальные переменные |
| `internal_shifts_from`, `internal_shifts_to` | тот же период                                  | подставьте в URL `OPS-20` вручную                                   |

Идентификаторы сущностей заполняются по ходу сценария. В коллекции уже есть пустые переменные для path-параметров; значения задаются перед соответствующим запросом.

Body examples в контрактной коллекции берутся из OpenAPI и не содержат QA-учётных данных. Для `AUTH-04`, `AUTH-05`, `OPS-07`, `OPS-08`, `OPS-12` и других запросов подставьте тело из соответствующего шага раздела 8.

Соответствие path-переменных коллекции и переменных окружения:

| Placeholder в URL       | Что подставить                                                                                          |
| ----------------------- | ------------------------------------------------------------------------------------------------------- |
| `{{userId}}`            | `user_id_rbac` для `AUTH-07`/`AUTH-09`, `user_id_external` для `AUTH-11`, `user_id_admin` для `AUTH-13` |
| `{{assignmentId}}`      | `role_assignment_id`                                                                                    |
| `{{periodId}}`          | `operator_period_id` или id существующего периода из SQL                                                |
| `{{membershipId}}`      | `membershipId`                                                                                          |
| `{{personId}}`          | `personId` (основная QA-персона)                                                                        |
| `{{duplicatePersonId}}` | `person_id_merge_duplicate`                                                                             |
| `{{documentId}}`        | `document_id_passport`, `document_id_passport_2` или `document_id_name_change`                          |
| `{{identifierId}}`      | `identifier_id_inn` или `identifier_id_snils`                                                           |
| `{{workPeriodId}}`      | `workPeriodId`                                                                                          |
| `{{addressId}}`         | `address_id_work`                                                                                       |
| `{{shiftId}}`           | `shift_id_main`, `shift_id_offer_lost`, `shift_id_expire` или `shift_id_autoclose`                      |
| `{{token}}`             | `offer_token_1` или `offer_token_2`                                                                     |
| `{{performerId}}`       | `performerId`                                                                                           |
| `{{taskId}}`            | `report_task_id_shifts` или `report_task_id_generic`                                                    |
| `{{problemEventId}}`    | `problem_event_id_oms3` или `problem_event_id_oms4`                                                     |

Перед каждым запросом проверяйте, что placeholder указывает на нужную сущность. Одна переменная `{{personId}}` используется в нескольких запросах, поэтому после смены персоны её нужно обновить.

### 6.3. Заголовки и идемпотентность

- Пользовательские запросы OMS5 используют `Authorization: Bearer {{access_token}}`.
- Запросы OMS5 к проекции исполнителя используют `X-Service-Token: {{oms2_service_secret}}`.
- Запросы OMS5 `/v1/internal/*` используют `X-Service-Token: {{oms5_internal_service_secret}}`.
- Problem events используют `X-Operational-Role: operations`.
- OMS2 использует `Idempotency-Key` с `{{$guid}}`. Для проверки идемпотентности замените значение на фиксированный UUID и отправьте запрос дважды.
- `traceparent` в problem events опционален. Валидный формат: `00-<32 hex>-<16 hex>-01`.

### 6.4. Порядок выполнения

Запросы можно выполнять вручную в Postman по ID шагов. Точное имя запроса для поиска указано в блоке кода перед шагом. В поиске Postman нажмите Enter и выберите фильтр `Requests`. Сквозной порядок:

```text
S1  Health и Gateway                 AUTH-01..03, EMP-01..03, RPT-01..03, NTF-01..03, OPS-01..06
S2  Аутентификация                   AUTH-04..06
S3  OMS1 RBAC и Employment           AUTH-07..11, AUTH-13 (AUTH-12 — в S8)
S4  OMS2 Person и документы          EMP-07..14
S5  OMS2 профиль и readiness         EMP-15..22
S6  OMS5 клиенты и смены             OPS-07..11
S7  OMS5 предложения                 OPS-12..16
S8  OMS5 табели и internal API       OPS-17..21, AUTH-12
S9  OMS3 отчёты                      RPT-04..07
S10 Problem events                   RPT-08..13, NTF-05..10
S11 OMS4 email                       NTF-04
S12 Сквозные интеграции              SQL, Kafka, повторные запросы
```

S3 меняет роли и `auth_version` пользователей. После каждого изменения доступа выпускайте новый токен. S7 зависит от S6 и от готовых исполнителей. S9 зависит от S6 и OMS5 internal API. S10 не зависит от остальных шагов, но требует Kafka и RabbitMQ.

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

Проверка:

```powershell
Invoke-RestMethod -Uri 'http://api.oms.test/v1/auth/verify' -Headers @{ Authorization = "Bearer $tokenAdmin" } |
    Select-Object active, type, subject, user_id, person_id, roles, organization_id, auth_version
```

Сохраните `access_token` в Postman. Для `qa.operator.1` ожидается `roles = ["administrator"]`, `scopes = ["operations"]`, `person_id = null` до шага S3.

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

До выдачи членства и роли токен содержит `roles = []`, `organization_id = null`. Это нормально.

Создайте членство и роль после того, как появится head-клиент OMS5 (шаг S6). Порядок:

1. `AUTH-11` создаёт membership с `organization_id = <head_client_id>`.
2. `AUTH-07` выдаёт `external_user` с `membership_id`.
3. Повторный вход `qa.external.1` даёт токен с `organization_id` и ролью.

### 7.4. Готовые исполнители OMS5

Для предложений нужны исполнители, у которых одновременно:

```sql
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

Для сценария нужны пять клиентов:

| Переменная                    | Тип        | Родитель             |
| ----------------------------- | ---------- | -------------------- |
| `head_client_id`              | `head`     | нет                  |
| `division_client_id`          | `division` | `head_client_id`     |
| `object_client_id`            | `object`   | `division_client_id` |
| `autonomous_object_client_id` | `object`   | нет                  |
| `external_org_client_id`      | `head`     | нет                  |

Их создаёт S6 через `OPS-07`. Можно также использовать импортированные клиенты, но собственные проще сопоставить с переменными.

## 8. Шаги сценария

Точное имя запроса для поиска в Postman указано в блоке кода перед шагом.

### S1. Health и Gateway

Публичный health — один набор запросов через Gateway (`AUTH-01..03`). Операционные проверки OMS2–OMS5 (`EMP-01..03`, `RPT-01..03`, `NTF-01..03`, `OPS-01..06`) выполняются по `/omsN/health*` и не входят в публичную Postman-коллекцию.

**AUTH-01**
```text
OMS1 Health check
```

**AUTH-02**
```text
OMS1 Liveness probe
```

**AUTH-03**
```text
OMS1 Readiness probe
```

**AUTH-01..03 (trailing slash)**
```text
OMS1 Health check with trailing slash
```

```text
OMS1 Liveness probe with trailing slash
```

```text
OMS1 Readiness probe with trailing slash
```

Операционные health-проверки сервисов:

| ID | URL |
| --- | --- |
| `EMP-01..03` | `/oms2/health/`, `/oms2/health/live/`, `/oms2/health/ready/` |
| `RPT-01..03` | `/oms3/health/`, `/oms3/health/live/`, `/oms3/health/ready/` |
| `NTF-01..03` | `/oms4/health/`, `/oms4/health/live/`, `/oms4/health/ready/` |
| `OPS-01..03` | `/oms5/health`, `/oms5/health/live`, `/oms5/health/ready` |
| `OPS-04..06` | те же URL со trailing slash |

```powershell
foreach ($service in 2..5) {
  foreach ($probe in @('health', 'health/live', 'health/ready')) {
    curl.exe -s -o NUL -w "oms$service/$probe=%{http_code}`n" "http://api.oms.test/oms$service/$probe/"
  }
}
```

Действия:

1. Выполните все health-запросы.
2. Для OMS5 выполните варианты без слэша и со слэшем.
3. Swagger-документация сервисов не публикуется через Gateway. Для проверки используйте port-forward, например `kubectl -n oms port-forward service/oms1 8001:80` и `kubectl -n oms port-forward service/oms5 8005:80`, затем откройте `http://localhost:8001/docs` и `http://localhost:8005/docs`.
4. Проверьте CORS:

```powershell
curl.exe -i -X OPTIONS -H "Host: oms.local" -H "Origin: http://localhost:8088" `
  -H "Access-Control-Request-Method: POST" http://localhost/oms1/health/
```

Ожидается:

| Запрос        | URL             | Код   | Примечание                              |
| ------------- | --------------- | ----- | --------------------------------------- |
| `AUTH-01..03` | `/oms1/health/` | `200` | оба варианта, со слэшем и без           |
| `EMP-01..03`  | `/oms2/health/` | `200` | тело `{"status":"ok","service":"OMS2"}` |
| `RPT-01..03`  | `/oms3/health/` | `200` | —                                       |
| `NTF-01..03`  | `/oms4/health/` | `200` | —                                       |
| `OPS-01..03`  | `/oms5/health`  | `200` | без слэша                               |
| `OPS-04..06`  | `/oms5/health/` | `200` | со слэшем                               |

Проверка OMS1:

```powershell
curl.exe -s -o NUL -w "%{http_code}`n" http://api.oms.test/oms1/health/
curl.exe -s -o NUL -w "%{http_code}`n" http://api.oms.test/oms1/health/live/
curl.exe -s -o NUL -w "%{http_code}`n" http://api.oms.test/oms1/health/ready/
```

Все три возвращают `200`, без редиректа. Заголовки `x-envoy-*` подтверждают прохождение через Gateway. CORS возвращает `access-control-allow-origin: http://localhost:8088`.

Негативные проверки:

| Проверка                                | Действие                                | Ожидание                                                         |
| --------------------------------------- | --------------------------------------- | ---------------------------------------------------------------- |
| Readiness при недоступной БД            | остановите `oms1-postgres` на 30 секунд | `AUTH-03` возвращает `503`, liveness остаётся `200`; верните pod |
| Readiness OMS4 при недоступном RabbitMQ | остановите RabbitMQ                     | `NTF-03` возвращает `503`; верните pod                           |
| Неверный путь                           | `GET /oms1/health/unknown`              | `404`                                                            |

Остановка БД и RabbitMQ — разрушительные действия для других проверок. Выполняйте их в отдельном окне и восстанавливайте workload сразу после проверки.

### S2. Аутентификация OMS1

Запросы: `AUTH-04..06`.

#### AUTH-04. Пользовательский токен

```text
OMS1 user token (username or verified phone)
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

Скрипт запроса сохраняет `access_token` в окружение.

Негативные проверки:

| Вариант                                    | Ожидание            |
| ------------------------------------------ | ------------------- |
| Неверный пароль                            | `401 invalid_token` |
| Неизвестный пользователь                   | `401 invalid_token` |
| Пустой `password`                          | `422`               |
| Лишнее поле в теле                         | `422`               |
| Вход по телефону без verified login method | `401`               |

#### AUTH-05. Сервисный токен

```text
OMS1 service token
```

Тело:

```json
{"client_id":"OMS2","client_secret":"{{oms2_service_secret}}"}
```

Ожидается `200`, JWT с `type=service` и scopes `["auth.verify","employees"]`. Скрипт сохраняет `service_token`.

Негативные проверки:

| Вариант                 | Ожидание            |
| ----------------------- | ------------------- |
| Неверный секрет         | `401 invalid_token` |
| Неизвестный `client_id` | `401 invalid_token` |
| Пустой `client_secret`  | `422`               |

#### AUTH-06. Проверка токена

```text
OMS1 verify JWT token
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

С сервисным токеном ожидается `200`, `type=service`, без `user_id` и `roles`.

Негативные проверки:

| Вариант                      | Ожидание                                                |
| ---------------------------- | ------------------------------------------------------- |
| Без заголовка                | `401 invalid_token`                                     |
| Испорченная подпись          | `401 invalid_token`                                     |
| Истёкший токен               | `401 invalid_token`                                     |
| Токен после отзыва роли      | `401 token_revoked`                                     |
| Токен после `performer-link` | `401 token_revoked`, потому что меняется `auth_version` |

### S3. OMS1: роли, периоды найма, членства, связь с person

Запросы: `AUTH-07..13`.

Используйте `qa.operator.4` для жизненного цикла периода и роли, чтобы не менять основной токен `qa.operator.1` раньше времени. Перед шагом получите `user_id_rbac`:

```powershell
$userRbac = Invoke-OmsSql oms1 "select id from users where username='qa.operator.4';"
$periodRbac = Invoke-OmsSql oms1 "select id from operator_employment_periods where user_id='$userRbac' and status='active';"
```

#### AUTH-09. Период найма

**AUTH-09**
```text
OMS1 create operator employment period
```

**AUTH-10**
```text
OMS1 terminate operator employment period
```

На стенде у `qa.operator.4` уже есть активный период `QA-OPS-004`, поэтому первый вызов `AUTH-09` — негативная проверка: `409 operator_employment_already_active` ожидаем. Новый период создаётся на шаге 5, после `AUTH-10`.

1. Отправьте `AUTH-09` для `qa.operator.4` при уже активном периоде.
   Ожидается `409 operator_employment_already_active`.
2. Отправьте `AUTH-10` для `$periodRbac`:

```json
{"effective_at":"<now+1h>","reason":"QA full flow: terminate imported period"}
```

Ожидается `200`, `status=terminated`, роль `manager` отозвана, `auth_version` пользователя увеличен.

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
OMS1 assign access role to user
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

После выдачи роли старый токен `qa.operator.4` может остаться валидным, потому что роль добавлена. После отзыва роли он станет невалидным.

#### AUTH-08. Отзыв роли

```text
OMS1 revoke access role assignment
```

Перед запросом установите `assignmentId = role_assignment_id`.

Тело:

```json
{"effective_at":"<now+2h>","reason":"QA full flow: revoke manager"}
```

Ожидается `200`, `status=revoked`. Повторный запрос возвращает `200`, потому что assignment уже отозван; значения `effective_at` и `reason` при этом не сравниваются. Это отличается от `AUTH-10` и `AUTH-12`, где повтор с другими значениями даёт `409`.

После отзыва проверьте `AUTH-06` со старым токеном `qa.operator.4`. Ожидается `401 token_revoked`.

Проверка `last_administrator` требует стенда с одним администратором. На текущем стенде администраторов два (`admin` и `qa.operator.1`), поэтому отзыв не блокируется. Не отзывайте роль `qa.operator.1` в общем прогоне: вы потеряете доступ к admin API.

#### AUTH-11. Внешнее членство

```text
OMS1 create external organization membership
```

`AUTH-12` (отзыв членства) выполняется в S8 после `OPS-21`. Если отозвать членство сейчас, внешний пользователь потеряет доступ к `OPS-21`.

1. Создайте head внешней организации через `OPS-07` с Bearer `qa.operator.1`, если его ещё нет:

```json
{"name":"QA External Org","external_id":"QA-EXT-<run>","client_type_code":"head","country_code":"RU"}
```

Заполните `external_org_client_id`. Division и object этой организации создаются в S6, шаги 6–7.

2. Получите `user_id_external` для `qa.external.1`.
3. `AUTH-11`:

```json
{"organization_id":"{{external_org_client_id}}","valid_from":"<now-1m>"}
```

Ожидается `201`, `membership_id`, `status=active`. Заполните `membershipId`.

4. Повторите `AUTH-11` для той же организации. Ожидается `409 external_membership_already_active`.
5. `AUTH-07` для `qa.external.1`:

```json
{
  "role_code": "external_user",
  "membership_id": "{{membershipId}}",
  "valid_from": "<now-1m>",
  "reason": "QA full flow: external user"
}
```

Ожидается `201`. Повторный вход `qa.external.1` даёт токен с `organization_id` и ролью `external_user`.

Отзыв членства и негативные проверки выполняются в S8, шаг `OPS-21`.

Негативные проверки:

| Вариант                               | Ожидание                            |
| ------------------------------------- | ----------------------------------- |
| `effective_at <= valid_from`          | `422 invalid_period`                |
| Неизвестный `membershipId`            | `404 external_membership_not_found` |
| `valid_to <= valid_from` при создании | `422 invalid_period`                |
| Неизвестный `userId`                  | `404`                               |

#### AUTH-13. Связь user → person

```text
OMS1 link user account to OMS2 performer
```

Используйте `qa.operator.1` и `person_id` готового исполнителя (например, `person_id_1`). Это изменит `auth_version`, поэтому сразу после шага выпустите новый токен.

1. `AUTH-13`:

```json
{"person_id":"{{person_id_1}}"}
```

Ожидается `200`, `user_id`, `person_id`. Повторный `AUTH-06` со старым токеном — `401 token_revoked`. Новый токен содержит `person_id`.

2. Попробуйте привязать тот же `person_id` к `qa.operator.2`. Ожидается `409 person_account_conflict`.
3. Отвяжите:

```json
{"person_id":null}
```

Ожидается `200`, `person_id=null`, очередное изменение `auth_version`. После отвязки снова выпустите токен `qa.operator.1` через `AUTH-04`.

4. `person_id="abc"` → `422 validation_error`.

Эта связь используется в S7 для проверки `self_assignment_not_allowed`.

### S4. OMS2: Person, документы, идентификаторы, имя, merge

Запросы: `EMP-07..14`.

Авторизация: чтение доступно ролям `manager`, `supervisor` и `administrator`, изменения — только `administrator`. Сервисный JWT `service_token` со scope `employees` проходит для чтения; изменения он не выполняет.

#### EMP-07. Создание Person

```text
OMS2 create canonical Person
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
    {"type": "email", "value": "qa.flow@example.test", "is_primary": true}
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

Заполните `personId` и `person_id_main`.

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
OMS2 add person document
```

**EMP-09**
```text
OMS2 verify person document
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

#### EMP-10. Замена паспорта

```text
OMS2 replace passport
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
OMS2 add INN or SNILS
```

**EMP-12**
```text
OMS2 verify INN or SNILS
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
OMS2 change legal name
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
OMS2 merge duplicate persons
```

Создайте три Person: `P-CANON`, `P-DUP`, `P-THIRD`. Заполните `person_id_merge_canonical`, `person_id_merge_duplicate`, `person_id_merge_third`.

1. `EMP-14` для `P-DUP`:

```json
{"canonical_person_id":"{{person_id_merge_canonical}}","reason_code":"manual_review"}
```

Ожидается `200`, `merge_status=merged`.
2. `EMP-16` для `P-DUP`. Ожидается `404 person_not_found`.
3. `EMP-15` для `P-DUP` с любым валидным body. Ожидается `409 person_already_merged`.
4. Повторите merge `P-DUP` в тот же canonical. Ожидается `200` (идемпотентно).
5. Merge `P-DUP` в `P-THIRD`. Ожидается `409 person_already_merged`.
6. Merge `P-CANON` в `P-CANON`. Ожидается `409 person_merge_conflict`.
7. Merge с `reason_code="verified_identifier"` без совпадения идентификаторов. Ожидается `409 person_merge_conflict`.
8. Merge с неизвестным duplicate. Ожидается `404 person_not_found`.
9. Merge двух Person с активными периодами работы. Ожидается `409 person_merge_conflict`.

### S5. OMS2: профиль, readiness, периоды работы, адреса

Запросы: `EMP-15..22`.

Создайте отдельного Person `person_id_ready`, который останется активным для сквозной интеграции с OMS5. Не используйте для этого `personId` из S4, если планируете terminate периода.

#### EMP-15 и EMP-16. Профиль

**EMP-15**
```text
OMS2 create or update performer profile
```

**EMP-16**
```text
OMS2 get performer profile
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
3. `EMP-15` повторно с `medical_book_status="none"` и `change_reason`. Ожидается `200`, профиль обновлён.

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
OMS2 verify or reject performer engagement type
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

#### EMP-18 и EMP-19. Период работы

**EMP-18**
```text
OMS2 create performer work period
```

**EMP-19**
```text
OMS2 terminate performer work period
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

2. `EMP-19` для периода main-персоны:

```json
{"effective_at":"<now+2d>","reason":"QA full flow: terminate"}
```

Ожидается `200`, `status=terminated`. Повтор с теми же значениями — `200`; с другими — `409 work_period_conflict`.

Негативные проверки:

| Вариант                                   | Ожидание                         |
| ----------------------------------------- | -------------------------------- |
| `engagement_type` не совпадает с профилем | `422 engagement_type_mismatch`   |
| Второй активный период                    | `409 active_work_period_exists`  |
| Повторный `personnel_number`              | `409 work_period_conflict`       |
| `starts_at` больше 90 дней от сейчас      | `422 validation_error`           |
| Нет профиля                               | `409 performer_profile_required` |
| `effective_at <= starts_at`               | `422 validation_error`           |
| Неизвестный `workPeriodId`                | `404 work_period_not_found`      |

#### EMP-20, EMP-21, EMP-22. Адреса

**EMP-20**
```text
OMS2 add person address
```

**EMP-21**
```text
OMS2 list person addresses
```

**EMP-22**
```text
OMS2 set primary work search address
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

### S6. OMS5: клиенты и смены

Запросы: `OPS-07..11`.

Авторизация:

- `OPS-07` требует пользовательский JWT с ролью `manager`, `supervisor` или `administrator`.
- `OPS-08`, `OPS-10`, `OPS-12` требуют пользовательский JWT с ролью `manager`, `supervisor` или `administrator`; `OPS-08` также принимает `external_user` в пределах своей организации.
- `OPS-11` без токена.

#### OPS-07. Клиенты

```text
OMS5 create client node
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

5. External organization head. Если он уже создан в S3 для `AUTH-11`, пропустите этот шаг.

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

#### OPS-08. Создание смены

```text
OMS5 create shift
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

Используйте даты в открытом отчётном периоде. Для смены в декабре 2026 отчётный период закрывается 10 января 2027. Смена за октябрь 2026 уже закрыта и должна отклоняться.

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
OMS5 sync performer projection from OMS2
```

Используйте `person_id_ready` и уникальный `source_version`.

```json
{
  "person_id": "{{person_id_ready}}",
  "display_name": "QA Ready Performer",
  "email": "ready@example.test",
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

Ожидается `200`, проекция создана. Заполните `performerId`.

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
OMS5 transition shift status
```

Последовательность для `shift_id_main`:

| Шаг | `new_status`    | Дополнительно                        | Ожидание                                   |
| --- | --------------- | ------------------------------------ | ------------------------------------------ |
| 1   | `A10_CONFIRM`   | `reason`                             | `200`, history `A00_DRAFT->A10_CONFIRM`    |
| 2   | `A20_SOURCING`  | `reason`                             | `200`, history `A10_CONFIRM->A20_SOURCING` |
| 3   | после accept    | `A30_CHOICE` создаётся автоматически | `200` у public accept                      |
| 4   | `A40_EXECUTION` | `reason`                             | `200`                                      |
| 5   | `A50_VERIFY`    | `reason`                             | `200`                                      |
| 6   | `A60_SETTLE`    | `reason`                             | `200`, completion fact                     |
| 7   | `A70_CONFIRM`   | `reason`                             | `200`                                      |
| 8   | `A80_CLOSED`    | `close_reason="paid"`                | `200`, `operations.shift.closed`           |
| 9   | `A90_ARCHIVE`   | `reason`                             | `200`                                      |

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

Для отдельной смены проверьте закрытие из `A20_SOURCING`:

```json
{"new_status":"A80_CLOSED","close_reason":"failed","failure_reason":"no_performer_found","reason":"QA full flow: no performer"}
```

Ожидается `200`, `failure_reason=no_performer_found`.

#### OPS-11. История

```text
OMS5 get shift status history
```

`OPS-11` для `shift_id_main`. Ожидается `200` и массив переходов в порядке выполнения. Проверьте `from_status`, `to_status`, `transition_code`, `reason`, `actor_user_id`, `correlation_id`.

Негативные проверки: неизвестный `shiftId` → `404`; без токена запрос выполняется (endpoint без авторизации).

### S7. OMS5: предложения и first accepted wins

Запросы: `OPS-12..16`.

Предусловия:

- смена в `A20_SOURCING`;
- два готовых исполнителя `performer_id_1`, `performer_id_2`;
- `performer_id_not_ready` со стадией `PERFORMER_PROFILE`;
- для основного accept `qa.operator.1` не привязан к этим исполнителям, иначе сработает self-assignment. Ветка self-assignment проверяется отдельно, после основного accept.

#### OPS-12. Кампания

```text
OMS5 create shift offer campaign
```

```json
{"performer_ids":["{{performer_id_1}}","{{performer_id_2}}"]}
```

Ожидается `200`:

```json
{
  "campaign": {"id":"...","status":"sent"},
  "offers": [
    {"id":"...","performer_id":"...","status":"sent","expires_at":"<shift.starts_at>","token":"<token1>","public_url":"/v1/public/shift-offers/<token1>"},
    {"id":"...","performer_id":"...","status":"sent","expires_at":"<shift.starts_at>","token":"<token2>","public_url":"/v1/public/shift-offers/<token2>"}
  ]
}
```

Заполните `offer_token_1`, `offer_token_2`.

Проверьте, что `public_url` содержит `/v1/public` и открывается без ручной правки:

```text
http://api.oms.test/v1/public/shift-offers/<token>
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

Для self-assignment: `AUTH-13` привязывает `qa.operator.1` к `person_id_1`, затем повторный вход и `OPS-12` с `performer_id_1`. После проверки отвяжите Person и выпустите новый токен.

#### OPS-13. Публичный просмотр

```text
OMS5 get public shift offer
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
OMS5 mark public shift offer viewed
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
OMS5 accept public shift offer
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
OMS5 decline public shift offer
```

Создайте отдельную смену, переведите в `A20_SOURCING`, создайте кампанию с одним исполнителем и вызовите `OPS-16`.

Ожидается `200`, `offer.status=declined`. Повторный decline возвращает `200` без изменения статуса. Неизвестный token → `404`.

#### Проверка истечения

1. Создайте смену со `starts_at` через 3–5 минут.
2. Переведите в `A20_SOURCING`.
3. Создайте кампанию. `expires_at` равен `starts_at`.
4. Дождитесь `starts_at`.
5. `OPS-13` → `available=false`, `reason=token_expired`.
6. `OPS-15` → `409 token_expired`.

### S8. OMS5: табели, internal API, авто-закрытие, сводка, внешняя статистика

Запросы: `OPS-17..21`.

#### OPS-18. Табель

```text
OMS5 create timesheet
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

#### OPS-20. Internal shifts

```text
OMS5 list shifts by starts_at for internal reports
```

`OPS-20` с `internal_shifts_from` и `internal_shifts_to` за ноябрь 2026 и заголовком `X-Service-Token: {{oms5_internal_service_secret}}`. Ожидается `200` и массив смен, отсортированный по `starts_at`, затем по `id`.

Проверки:

- без `X-Service-Token` → `401 internal_service_token_required`;
- количество совпадает с числом смен OMS5 за период;
- поля соответствуют схеме `InternalShift`;
- нет Kafka-событий от этого endpoint;
- `startsAtTo < startsAtFrom` → `422 invalid_period`;
- период больше 366 дней → `422 period_too_large`;
- отсутствует параметр → `422`.

#### OPS-17. Авто-закрытие

```text
OMS5 auto close unfilled shifts after reporting period
```

Штатный вызов:

```powershell
$internalSecret = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String((kubectl -n oms get secret oms5-secret -o jsonpath='{.data.OMS5_INTERNAL_SERVICE_SECRET}')))
Invoke-RestMethod -Method Post -Uri 'http://api.oms.test/v1/internal/shifts/auto-close-unfilled' `
  -Headers @{ 'X-Service-Token' = $internalSecret }
```

Ожидается `200`, `{"closed":[...],"count":N}`. Без заголовка — `401 internal_service_token_required`.

Чтобы проверить фактическое закрытие, создайте смену, переведите в `A20_SOURCING`, затем перенесите её в закрытый отчётный период SQL-фикстурой:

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
OMS5 operations summary
```

`OPS-19` с Bearer-токеном оператора. Ожидается `200`; без токена — `401`, с токеном без operator-роли — `403 operator_role_required`:

```json
{
  "clients": 5,
  "performers": 3,
  "shifts": 4,
  "offerCampaigns": 2,
  "offers": 3,
  "assignments": 1,
  "timesheets": 1
}
```

Значения зависят от прогона. Проверяйте приращение относительно baseline, а не абсолютные числа.

#### OPS-21. Внешняя статистика

```text
OMS5 assignment stats for external user organization
```

С токеном `qa.external.1` после выдачи членства и роли. Ожидается `200`:

```json
{
  "organization_id": "<external_org_client_id>",
  "generated_at": "<timestamp>",
  "total_shifts": 0,
  "assigned_shifts": 0,
  "unassigned_shifts": 0
}
```

Создайте смену от внешнего пользователя для `external_object_client_id` внутри его организации. Ожидается `201`. Смена для `object_client_id` вне организации → `403 organization_scope_violation`. После этого статистика увеличивает `total_shifts`.

Негативные проверки:

| Вариант                                   | Ожидание                           |
| ----------------------------------------- | ---------------------------------- |
| Без токена                                | `401`                              |
| Токен оператора                           | `403 external_user_scope_required` |
| Токен external_user без `organization_id` | `403 external_user_scope_required` |

#### AUTH-12. Отзыв внешнего членства

```text
OMS1 revoke external organization membership
```

Выполняется после `OPS-21`, когда проверки внешнего доступа завершены.

```json
{"effective_at":"<now+3h>","reason":"QA full flow: revoke membership"}
```

Ожидается `200`, `status=revoked`, роль `external_user` отозвана. Повтор с теми же значениями — `200`; с другими — `409 external_membership_conflict`.

После отзыва `auth_version` пользователя увеличивается. Старый токен `qa.external.1` возвращает `401 token_revoked` на `AUTH-06`; `OPS-21` с ним возвращает `401`. Это ожидаемо.

#### OPS-22 и OPS-23. Чтение проекции

**OPS-22**
```text
OMS5 get performer projection by person_id
```

**OPS-23**
```text
OMS5 get performer projection by performer_id
```

После исправления из 4.3:

- `OPS-22` с `personId` и `X-Service-Token` → `200`, проекция.
- `OPS-23` с `performerId` (UUID) → `200`, проекция.
- `OPS-22` с `personId="abc"` → `422 validation_error`.
- `OPS-22` с неизвестным person → `404 performer_not_found`.
- `OPS-23` с `performerId="abc"` → `422 invalid_uuid_format`.
- `OPS-23` с неизвестным UUID → `404 performer_not_found`.
- Без `X-Service-Token` → `401 service_token_required`.
- С JWT из `/v1/auth/service-token` вместо сырого секрета → `401 service_token_required`. JWT здесь не принимается.

### S9. OMS3: отчёты

Запросы: `RPT-04..07`.

Все четыре endpoint-а требуют `Authorization: Bearer <user token>`; без токена возвращается `401 invalid_token`, с сервисным токеном — `401` (нужен human user). Для `reportType=shifts` OMS3 дополнительно читает OMS5 `/v1/internal/shifts` с `X-Service-Token` из `OMS5_INTERNAL_SERVICE_SECRET` (раздел 4.4).

#### RPT-04. Отчёт shifts/XLSX

```text
OMS3 start async report generation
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

`Idempotency-Key` — UUID. Ожидается `202`, заголовки `Location` и `Retry-After: 5`, тело:

```json
{"taskId":"tsk_...","status":"queued","statusUrl":"/v1/report-tasks/tsk_...","createdAt":"..."}
```

Заполните `taskId` и `report_task_id_shifts`.

#### RPT-05. Статус

```text
OMS3 get report task status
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
OMS3 download report result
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
OMS3 cancel report task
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
OMS3 List problem Kafka events
```

**NTF-05**
```text
OMS4 List problem Kafka events
```

`GET /v1/reports/problem-events?limit=50` (OMS3) или `GET /v1/notifications/problem-events?limit=50` (OMS4) с `X-Operational-Role: operations`. Ожидается `200`, массив problem events. Если записей больше 50, заголовок `X-Next-Cursor` содержит курсор.

Проверки:

- без заголовка → `403 Operations role is required`;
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
OMS3 Get problem Kafka event
```

**NTF-06**
```text
OMS4 Get problem Kafka event
```

С `problemEventId` из списка. Для OMS3 используется `GET /v1/reports/problem-events/{problemEventId}`, для OMS4 — `GET /v1/notifications/problem-events/{problemEventId}`. Ожидается `200` и поля `event_id`, `payload`, `error_type`, `error_code`, `status`, `attempt_count`, `consumer_service`, `manual_actions`.

Негативные проверки: неизвестный id → `404 Problem event not found`; без заголовка → `403`.

#### RPT-10..13 / NTF-07..10. Действия

**RPT-10**
```text
OMS3 Reprocess problem Kafka event
```

**RPT-11**
```text
OMS3 Ignore problem Kafka event
```

**RPT-12**
```text
OMS3 Send problem Kafka event to manual review
```

**RPT-13**
```text
OMS3 Move problem Kafka event to DLQ
```

**NTF-07**
```text
OMS4 Reprocess problem Kafka event
```

**NTF-08**
```text
OMS4 Ignore problem Kafka event
```

**NTF-09**
```text
OMS4 Send problem Kafka event to manual review
```

**NTF-10**
```text
OMS4 Move problem Kafka event to DLQ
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
7. Отправьте запрос без `X-Operational-Role`. Ожидается `403`.

Для успешного `reprocess` нужна строка, у которой причина ошибки устранена. Штатное `store_not_found` снова падает. Создайте событие SQL-фикстурой (функция из `OMS-ADMIN-0001-0003…`, раздел 5.2) со статусом `pending` и payload без `external_store_id=missing`. После `reprocess` статус проходит `retrying` → `resolved`. Проверьте `manual_actions` и audit.

`traceparent`: отправьте валидный `00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01` и проверьте, что trace-id сохранён в `problem_event_actions` и audit-событии. Некорректный заголовок не отклоняет запрос, а генерирует новый trace-id.

### S11. OMS4: email

Запрос: `NTF-04`.

**NTF-04**
```text
OMS4 queue email notification
```

Требуется `Authorization: Bearer <user token>`. Без токена — `401 invalid_token`, с сервисным токеном — `401` (нужен human user).

#### Положительный сценарий

```json
{
  "to": "qa.flow@example.test",
  "subject": "OMS QA full flow",
  "body": "Email from QA full flow scenario."
}
```

Ожидается `200`:

```json
{
  "notification_id": "<uuid>",
  "channel": "email",
  "to": "qa.flow@example.test",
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

```powershell
# port-forward запускается в отдельном терминале.
kubectl -n oms port-forward deploy/oms5 8000:80
curl.exe -s -H "X-Service-Token: $oms2ServiceSecret" "http://127.0.0.1:8000/internal/performers/by-person/<person_id_ready>"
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
4. Переведите смену в `A60_SETTLE` (`OPS-10`). OMS5 публикует `operations.shift.completed`.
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
3. OMS2 и OMS5 отклоняют тот же токен через OMS1 `/v1/auth/verify`.

Проверка:

```powershell
curl.exe -s -o NUL -w "%{http_code}`n" -H "Authorization: Bearer <old-token>" `
  http://api.oms.test/v1/people/1/performer-profile
```

Ожидается `401 invalid_token`.

#### OMS3 → OMS5: отчёт

`RPT-04` за ноябрь 2026 читает `GET /v1/internal/shifts` OMS5. Если OMS5 недоступен, задача переходит в `failed` с ошибкой. Проверьте это, остановив OMS5 на время генерации (разрушительная проверка, выполняется отдельно).

## 9. Матрица покрытия запросов

Колонка «Положительно» — минимальный ожидаемый результат. Колонка «Ветки и ошибки» — что нужно выполнить дополнительно. Точные имена запросов для поиска в Postman — в блоках кода раздела 8.

### 9.1. OMS1 Auth Service

| ID      | Запрос                                                         | Положительно         | Ветки и ошибки                                                          |
| ------- | -------------------------------------------------------------- | -------------------- | ----------------------------------------------------------------------- |
| AUTH-01 | `GET /health/`                                                 | `200`                | `503` только для `/health/ready/`, если БД недоступна                   |
| AUTH-02 | `GET /health/live/`                                            | `200`                | —                                                                       |
| AUTH-03 | `GET /health/ready/`                                           | `200`                | `503`, если БД или Kafka недоступны                                     |
| AUTH-04 | `POST /v1/auth/token`                                             | `200`, JWT           | `401` неверный пароль/пользователь; `422` пустые поля; вход по телефону |
| AUTH-05 | `POST /v1/auth/service-token`                                     | `200`, service JWT   | `401` неверный секрет; `422` пустые поля                                |
| AUTH-06 | `GET /v1/auth/verify`                                             | `200`, роли и scopes | `401` без/битый/истёкший/отозванный токен; `200` для service            |
| AUTH-07 | `POST /v1/admin/users/{userId}/role-assignments`                  | `201`                | `401`; `403` не admin; `404` user; `409` дубль/context; `422` контекст  |
| AUTH-08 | `POST /v1/admin/role-assignments/{assignmentId}/revoke`           | `200`                | `404`; `409 last_administrator`; `422`; повтор возвращает `200`         |
| AUTH-09 | `POST /v1/admin/users/{userId}/operator-employment-periods`       | `201`                | `404`; `409` активный период; `422` позиция/даты/номер                  |
| AUTH-10 | `POST /v1/admin/operator-employment-periods/{periodId}/terminate` | `200`                | `404`; `409` другое значение; `422` дата; повтор идемпотентен           |
| AUTH-11 | `POST /v1/admin/users/{userId}/external-memberships`              | `201`                | `404`; `409` активное членство; `422` период                            |
| AUTH-12 | `POST /v1/admin/external-memberships/{membershipId}/revoke`       | `200`                | `404`; `409` другое значение; `422`; повтор идемпотентен                |
| AUTH-13 | `PUT /v1/admin/users/{userId}/performer-link`                     | `200`, `person_id`   | `409 person_account_conflict`; `422`; `401` старый токен после смены    |

### 9.2. OMS2 Employee Service

| ID     | Запрос                                                                    | Положительно                 | Ветки и ошибки                                                         |
| ------ | ------------------------------------------------------------------------- | ---------------------------- | ---------------------------------------------------------------------- |
| EMP-01 | `GET /health/`                                                            | `200`                        | —                                                                      |
| EMP-02 | `GET /health/live/`                                                       | `200`                        | —                                                                      |
| EMP-03 | `GET /health/ready/`                                                      | `200`                        | `503` при недоступной БД/PostGIS                                       |
| EMP-07 | `POST /v1/people`                                                     | `201`, `person_id`           | `422` поля; `409` idempotency reuse; `422` нет ключа                   |
| EMP-08 | `POST /v1/people/{personId}/documents`                                | `201`, pending               | `422` тип/даты/страна; `404` person; idempotency                       |
| EMP-09 | `POST /v1/people/{personId}/documents/{documentId}/verify`            | `200`, verified              | `404`; `409` другое решение; `409` identity conflict; `422`            |
| EMP-10 | `POST /v1/people/{personId}/documents/{documentId}/replace`           | `200`, replaced              | `404`; `409` не active/verified; `422` дата/документ                   |
| EMP-11 | `POST /v1/people/{personId}/identifiers`                              | `201`, pending               | `422` checksum/страна/тип; `404` person                                |
| EMP-12 | `POST /v1/people/{personId}/identifiers/{identifierId}/verify`        | `200`, verified              | `404`; `409` другое решение/конфликт; `200 linked_existing_person`     |
| EMP-13 | `POST /v1/people/{personId}/legal-name-changes`                       | `200`, `name_version=2`      | `422` source document; `404` source; `409` history; `422` reason       |
| EMP-14 | `POST /v1/people/{duplicatePersonId}/merge`                           | `200`, merged                | `404`; `409` already merged/self/conflict/active periods; `422` reason |
| EMP-15 | `PUT /v1/people/{personId}/performer-profile`                         | `201` create, `200` update   | `422` нет engagement_type/поля; `409` person merged                    |
| EMP-16 | `GET /v1/people/{personId}/performer-profile`                         | `200`, arrays                | `404`; `401`; `200` manager/supervisor                                 |
| EMP-17 | `POST /v1/people/{personId}/performer-profile/engagement-type/verify` | `200`, verified              | `404` profile; `409` already; `422` decision/reason                    |
| EMP-18 | `POST /v1/people/{personId}/work-periods`                             | `201`, active                | `409` profile/active period/personnel; `422` даты/тип                  |
| EMP-19 | `POST /v1/work-periods/{workPeriodId}/terminate`                      | `200`, terminated            | `404`; `409` другое значение; `422` дата                               |
| EMP-20 | `POST /v1/people/{personId}/addresses`                                | `201`                        | `409 registration/primary/merged`; `422` тип/координаты/страна; `404`  |
| EMP-21 | `GET /v1/people/{personId}/addresses`                                 | `200`, сортировка            | `404`; `401`; `200` manager/supervisor                                 |
| EMP-22 | `POST /v1/people/{personId}/addresses/{addressId}/set-primary`        | `200`                        | `404`; `422` registration; `422` is_primary                            |

### 9.3. OMS3 Report Service

| ID     | Запрос                                       | Положительно                     | Ветки и ошибки                                        |
| ------ | -------------------------------------------- | -------------------------------- | ----------------------------------------------------- |
| RPT-01 | `GET /health/`                               | `200`                            | —                                                     |
| RPT-02 | `GET /health/live/`                          | `200`                            | —                                                     |
| RPT-03 | `GET /health/ready/`                         | `200`                            | `503` при недоступной БД/Kafka                        |
| RPT-04 | `POST /v1/report-tasks`                  | `202`, `Location`, `Retry-After` | `401`; `422` format/даты/366 дней; idempotency        |
| RPT-05 | `GET /v1/report-tasks/{taskId}`          | `200`, queued/running/completed  | `401`; `404`; `Retry-After`                           |
| RPT-06 | `DELETE /v1/report-tasks/{taskId}`       | `204`                            | `401`; `404`; `409` completed/cancelled               |
| RPT-07 | `GET /v1/report-tasks/{taskId}/download` | `200` XLSX                       | `401`; `404`; `409` not ready; `410` expired          |
| RPT-08 | `GET /v1/reports/problem-events`                  | `200`, cursor                    | `403`; `422` фильтры/limit/cursor                     |
| RPT-09 | `GET /v1/reports/problem-events/{problemEventId}` | `200`, карточка                  | `403`; `404`                                          |
| RPT-10 | `POST .../reprocess`                         | `200`, retrying/resolved         | `403`; `404`; `409` статус/in progress; `422` comment |
| RPT-11 | `POST .../ignore`                            | `200`, ignored                   | `403`; `404`; `409`; `422` comment                    |
| RPT-12 | `POST .../manual-review`                     | `200`, manual_review             | `403`; `404`; `409`; `422` comment                    |
| RPT-13 | `POST .../dlq`                               | `200`, dlq                       | `403`; `404`; `409`; `422` comment                    |

### 9.4. OMS4 Notification Service

| ID     | Запрос                                       | Положительно    | Ветки и ошибки                                     |
| ------ | -------------------------------------------- | --------------- | -------------------------------------------------- |
| NTF-01 | `GET /health/`                               | `200`           | —                                                  |
| NTF-02 | `GET /health/live/`                          | `200`           | —                                                  |
| NTF-03 | `GET /health/ready/`                         | `200`           | `503` при недоступном RabbitMQ                     |
| NTF-04 | `POST /v1/notifications/email`                  | `200`, queued   | `401`; `422` email/поля; `503` RabbitMQ; retry/DLQ |
| NTF-05 | `GET /v1/notifications/problem-events`    | `200`, cursor   | `403`; `422` фильтры/limit/cursor                  |
| NTF-06 | `GET /v1/notifications/problem-events/{problemEventId}` | `200`, карточка | `403`; `404`                          |
| NTF-07 | `POST .../reprocess`                         | `200`           | `403`; `404`; `409`; `422` comment                 |
| NTF-08 | `POST .../ignore`                            | `200`           | `403`; `404`; `409`; `422` comment                 |
| NTF-09 | `POST .../manual-review`                     | `200`           | `403`; `404`; `409`; `422` comment                 |
| NTF-10 | `POST .../dlq`                               | `200`           | `403`; `404`; `409`; `422` comment                 |

### 9.5. OMS5 Operations Service

| ID     | Запрос                                      | Положительно           | Ветки и ошибки                                                                                            |
| ------ | ------------------------------------------- | ---------------------- | --------------------------------------------------------------------------------------------------------- |
| OPS-01 | `GET /health`                               | `200`                  | —                                                                                                         |
| OPS-02 | `GET /health/live`                          | `200`                  | —                                                                                                         |
| OPS-03 | `GET /health/ready`                         | `200`                  | `503` при недоступной БД                                                                                  |
| OPS-04 | `GET /health/`                              | `200`                  | —                                                                                                         |
| OPS-05 | `GET /health/live/`                         | `200`                  | —                                                                                                         |
| OPS-06 | `GET /health/ready/`                        | `200`                  | `503`                                                                                                     |
| OPS-07 | `POST /v1/clients`                             | `201`                  | `401`; `403` operator; `404` parent; `422` иерархия/тип/координаты                                        |
| OPS-08 | `POST /v1/shifts`                              | `201`, `A00_DRAFT`     | `401`; `403` scope; `404` client; `422` тип/интервал; `409` период                                        |
| OPS-09 | `POST /internal/performers/sync`               | `200`, проекция        | `401`; `422` person; версии; не публикуется на API host                                                   |
| OPS-10 | `POST /v1/shifts/{shiftId}/transition`         | `200`, shift+history   | `404`; `409` переход; `422` close_reason; `401/403`                                                       |
| OPS-11 | `GET /v1/shifts/{shiftId}/history`             | `200`, массив          | `404`                                                                                                     |
| OPS-12 | `POST /v1/shifts/{shiftId}/offer-campaigns`    | `200`, campaign+offers | `404` shift/performer; `409` sourcing/ready/merged/inactive/self; `422`; `public_url` содержит `/v1/public/` |
| OPS-13 | `GET /v1/public/shift-offers/{token}`          | `200`, available       | `404`; `available=false` с причиной                                                                       |
| OPS-14 | `POST /v1/public/shift-offers/{token}/viewed`  | `200`, logged          | `404`; повтор логирует                                                                                    |
| OPS-15 | `POST /v1/public/shift-offers/{token}/accept`  | `200`, won+assignment  | `404`; `409` lost/expired/not sourcing/not ready                                                          |
| OPS-16 | `POST /v1/public/shift-offers/{token}/decline` | `200`, declined        | `404`; повтор идемпотентен                                                                                |
| OPS-17 | `POST /v1/internal/shifts/auto-close-unfilled` | `200`, count           | `401` без `X-Service-Token`; закрывает только `A20` после периода                                         |
| OPS-18 | `POST /v1/timesheets`                          | `200`, submitted       | `401`; `403` operator; `404` shift/performer; `422` hours/date                                            |
| OPS-19 | `GET /v1/operations/summary`                   | `200`, counts          | `401`; `403` operator                                                                                     |
| OPS-20 | `GET /v1/internal/shifts`                      | `200`, сортировка      | `401` без `X-Service-Token`; `422` period/366/параметры                                                   |
| OPS-21 | `GET /v1/external/assignment-stats`            | `200`, counts          | `401`; `403` operator/no org                                                                              |
| OPS-22 | `GET /internal/performers/by-person/{personId}` | `200`, проекция       | `401`; `404`; `422`; не публикуется на API host                                                           |
| OPS-23 | `GET /v1/performers/{performerId}`             | `200`, проекция        | `401` без JWT или service token; `404`; `422` UUID                                                       |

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

1. Все 78 запросов из раздела 9 выполнены хотя бы в положительном сценарии.
2. Для каждого запроса выполнена хотя бы одна негативная или ветвевая проверка из колонки «Ветки и ошибки».
3. Нет неожиданных `5xx`. Плановые `503` при остановке зависимостей зафиксированы и восстановлены.
4. Side effects подтверждены в PostgreSQL и Kafka для:
   - создания Person, документов, идентификаторов, профиля, периода работы;
   - создания клиента, смены, кампании, предложения, назначения, табеля;
   - переходов смены и истории;
   - отчёта shifts и скачивания XLSX;
   - email-доставки;
   - problem events и ручных действий.
5. Сквозные проверки S12 прошли: проекция OMS2 → OMS5, факты OMS5 → OMS2, события OMS5 → OMS3/OMS4, отзыв доступа OMS1 → OMS2/OMS5.
6. Все расхождения записаны в дефект-лог с идентификатором запроса, временем, телом ответа и корреляцией.

## 12. Дефект-лог

```markdown
| ID | Запрос | Ожидание | Факт | Воспроизведение | Severity | Статус |
| --- | --- | --- | --- | --- | --- | --- |
| QA-001 | OPS-22 | 200 | 200 | 4.3, секрет добавлен и проверен | blocker | closed |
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
-- Импортированные клиенты QA-STORE-* сюда не входят.
CREATE TEMP TABLE qa_cleanup_clients AS
SELECT id FROM clients
WHERE external_id LIKE 'QA-HEAD-%'
   OR external_id LIKE 'QA-DIV-%'
   OR external_id LIKE 'QA-OBJ-%'
   OR external_id LIKE 'QA-AUTO-%'
   OR external_id LIKE 'QA-EXT-%';

DELETE FROM timesheets WHERE shift_id IN (SELECT id FROM shifts WHERE client_id IN (SELECT id FROM qa_cleanup_clients));
DELETE FROM shift_offers WHERE shift_id IN (SELECT id FROM shifts WHERE client_id IN (SELECT id FROM qa_cleanup_clients));
DELETE FROM shift_assignments WHERE shift_id IN (SELECT id FROM shifts WHERE client_id IN (SELECT id FROM qa_cleanup_clients));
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

## 14. Быстрый чек-лист перед стартом

- [ ] `kubectl` на `kind-oms-cluster`.
- [ ] Все workload `Ready`.
- [ ] Gateway отвечает `200` на пяти health.
- [ ] `OMS2_SERVICE_SECRET` добавлен в `oms5-secret`, OMS5 перезапущен.
- [ ] `OMS5_INTERNAL_SERVICE_SECRET` добавлен в `oms3-secret` и `oms5-secret`, оба сервиса перезапущены.
- [ ] `oms2_service_secret` и `oms5_internal_service_secret` заполнены в Postman.
- [ ] Контрактная коллекция импортирована, path-переменные заполняются по шагам.
- [ ] `qa.operator.1` и `qa.operator.2` получают токены.
- [ ] `person_id_ready` и два готовых `performer_id` известны.
- [ ] `head_client_id`, `division_client_id`, `object_client_id` созданы.
- [ ] MailHog и RabbitMQ доступны.
- [ ] Kafka topic-и и consumer groups на месте.
- [ ] Записан baseline счётчиков OMS1/OMS2/OMS5.
- [ ] Записан baseline problem events OMS3/OMS4.
