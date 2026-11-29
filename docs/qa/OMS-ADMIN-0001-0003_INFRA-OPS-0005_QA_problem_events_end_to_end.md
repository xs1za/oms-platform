# [OMS-ADMIN-0001/0002/0003, INFRA-OPS-0005] QA: Problem events end-to-end

## 1. Назначение

Документ описывает приёмочную проверку общего результата четырёх задач:

- `OMS-ADMIN-0001` — admin API problem events и ручные действия;
- `OMS-ADMIN-0002` — асинхронная обработка, lease, retry, reaper и audit-outbox;
- `OMS-ADMIN-0003` — операторская консоль Node-RED;
- `INFRA-OPS-0005` — Kafka topic `oms.audit.v1`, consumer и OpenSearch.

Проверяется совместная работа компонентов, а не внутреннее устройство каждой задачи по отдельности. Основной сценарий: оператор открывает событие в консоли, выполняет действие, API фиксирует состояние в PostgreSQL, worker обрабатывает задание из RabbitMQ, audit relay публикует события в Kafka, consumer индексирует их в OpenSearch, а оператор видит результат в консоли и в Dashboards.

## 2. Границы проверки

В проверку входят:

- admin API OMS3 и OMS4;
- PostgreSQL OMS3 и OMS4: `problem_events`, `problem_event_actions`, `problem_event_outbox`, `audit_outbox`;
- RabbitMQ: очереди reprocess, manual reprocess и retry;
- problem event worker, problem relay, audit relay, reaper;
- Kafka topic `oms.audit.v1` и DLQ `oms.audit.v1.dlq`;
- audit consumer и OpenSearch;
- консоль `http://localhost:1880/ops/problem-events`;
- Prometheus-правила audit pipeline.

В проверку не входят:

- изолированная приёмка каждой задачи по её собственным критериям;
- интеграция с OMS1 и реальная аутентификация оператора;
- production TLS, секреты, Alertmanager и маршрутизация уведомлений;
- ретенция PostgreSQL и импорт JSON-store как отдельные приёмочные процедуры. Для них в разделе 6.5 приведены только эксплуатационные smoke-проверки, потому что сквозной сценарий их не использует.

Соответствие задач и тест-кейсов:

| Задача | Основные тест-кейсы |
| --- | --- |
| `OMS-ADMIN-0001` | TC-A04, TC-A07–TC-A10, TC-B01–TC-B04 |
| `OMS-ADMIN-0002` | TC-C01–TC-C06, TC-E03 |
| `OMS-ADMIN-0003` | TC-A01–TC-A12, TC-B01–TC-B04 |
| `INFRA-OPS-0005` | TC-D01–TC-D10, TC-E01 |

## 3. Проверяемый результат

Сквозная цепочка:

```text
Node-RED console
  -> GET/POST /oms3|/oms4/admin/problem-events
  -> PostgreSQL: problem_events, problem_event_actions,
                 problem_event_outbox, audit_outbox
  -> problem relay -> RabbitMQ -> problem event worker
  -> audit relay -> Kafka oms.audit.v1
  -> consumer group platform.oms-audit
  -> OpenSearch oms-audit-YYYY.MM.DD
  -> OpenSearch Dashboards и Prometheus
```

Общий результат считается достигнутым, когда одновременно выполняются условия:

- консоль загружает все cursor-страницы OMS3 и OMS4, показывает полный счётчик и не теряет события при частичном отказе одного сервиса;
- API принимает действия только с ролью `operations`, сохраняет комментарий, автора, `trace_id` и переход статусов;
- Reprocess проходит этапы `queued`, `processing`, `finished` или `failed`, а событие получает `resolved`, `retry_scheduled` или `manual_review`;
- повторная доставка сообщения не меняет терминальное событие и не создаёт второе действие;
- lease и reaper восстанавливают событие после потери worker;
- каждое действие создаёт audit-события в `audit_outbox`, audit relay публикует их в Kafka, consumer индексирует их в OpenSearch;
- повторная публикация и replay не создают дублей по `audit_id`;
- некорректное audit-событие попадает в DLQ, а исправленное событие с тем же `audit_id` индексируется;
- topic, mapping, alias, ISM-политика 30 дней, Dashboards и алерты соответствуют требованиям;
- OMS3 и OMS4 ведут себя одинаково.

## 4. Предусловия

### 4.1. Стенд

Проверка выполняется на kind-кластере `oms-cluster`, namespace `oms`, с хоста, где доступны `kubectl`, `curl.exe`, PowerShell и Docker.

Обязательные компоненты:

```powershell
kubectl config use-context kind-oms-cluster

kubectl -n oms get deploy `
  oms3 oms3-problem-event-worker oms3-problem-event-relay oms3-audit-relay `
  oms4 oms4-problem-event-worker oms4-problem-event-relay oms4-audit-relay `
  audit-consumer rabbitmq kafka opensearch-dashboards prometheus

kubectl -n oms get statefulset opensearch
kubectl -n oms get pods
```

Все deployment и statefulset должны быть в состоянии `Ready`. Для стенда, на котором готовился документ, использовались:

- Gateway `http://oms.local`, OMS3 и OMS4 доступны по путям `/oms3` и `/oms4`;
- заголовок роли `X-Operational-Role: operations`;
- Node-RED в контейнере `mynodered`, консоль `http://localhost:1880/ops/problem-events`;
- Kafka `kafka.oms.svc.cluster.local:9092`, consumer group `platform.oms-audit`;
- RabbitMQ management `http://rabbitmq.oms.local`, пользователь `oms`, пароль `oms`;
- Prometheus `http://prometheus.oms.local` или port-forward;
- OpenSearch и Dashboards доступны только через port-forward.

### 4.2. Инструменты и доступ

Проверить, что с хоста открывается Gateway:

```powershell
curl.exe -s -o NUL -w "%{http_code}`n" `
  -H "X-Operational-Role: operations" `
  "http://oms.local/oms3/admin/problem-events?limit=1"
```

Ожидается `200`.

Проверить, что контейнер Node-RED видит Gateway:

```powershell
docker exec mynodered sh -c "wget -qO- --header='Host: oms.local' --header='X-Operational-Role: operations' 'http://172.18.0.2/oms3/admin/problem-events?limit=1' >/dev/null && echo OK"
```

Ожидается `OK`. Адрес `172.18.0.2` — внутренний адрес control-plane node, на котором опубликован Gateway. Если стенд использует другой адрес, проверить `kubectl get nodes -o wide`.

Команды с `curl.exe` рассчитаны на PowerShell 7. JSON в `-d` записывается в одинарных кавычках без обратных слэшей, например `-d '{"comment":"QA"}'`. В Windows PowerShell 5.1 используйте `Invoke-RestMethod` или `--data-binary` с файлом, чтобы не зависеть от разбора кавычек.

Команды `kubectl port-forward` запускаются в отдельном терминале и остаются активными до завершения проверки. Если порт уже занят, замените локальный порт, например `9201:9200`, и используйте его в запросах.

### 4.3. Исходные значения

Перед проверкой зафиксировать baseline, чтобы отличать новые записи от старых:

```powershell
function Get-ProblemEvents {
    param([ValidateSet('oms3', 'oms4')][string]$Service)

    $url = "http://oms.local/$Service/admin/problem-events?limit=200"
    $rows = @()
    do {
        $response = Invoke-WebRequest -Uri $url -Headers @{ 'X-Operational-Role' = 'operations' }
        $rows += @($response.Content | ConvertFrom-Json)
        $cursor = $response.Headers['X-Next-Cursor']
        if ($cursor) {
            $url = "http://oms.local/$Service/admin/problem-events?limit=200&cursor=$([uri]::EscapeDataString($cursor))"
        } else {
            $url = $null
        }
    } while ($url)

    return $rows
}

$oms3 = Get-ProblemEvents oms3
$oms4 = Get-ProblemEvents oms4

"OMS3={0} unique={1} OMS4={2} unique={3} total={4}" -f `
  $oms3.Count, @($oms3.id | Sort-Object -Unique).Count, `
  $oms4.Count, @($oms4.id | Sort-Object -Unique).Count, `
  ($oms3.Count + $oms4.Count)
```

На стенде, использованном для подготовки документа, получено `OMS3=89`, `OMS4=75`, `total=164`, консоль показывала `Всего: 164 · OMS3: 89 · OMS4: 75`. Конкретные числа зависят от накопленных данных. Проверяется совпадение чисел, а не конкретное значение.

## 5. Тестовые данные

### 5.1. События из Kafka

Штатный способ создать problem event — опубликовать событие смены в Kafka. OMS3 и OMS4 читают один topic разными consumer group, поэтому одно событие создаёт две строки: по одной в каждом сервисе. Это ожидаемое поведение, а не дубль.

| Сценарий | Изменение payload | Ожидаемый статус |
| --- | --- | --- |
| `business` | `external_store_id = "missing"` | `pending` |
| `contract` | `schema_version = 999` | `dlq` |
| `technical` | `reason = "force_technical_error"` | `retry_scheduled` |

Функция `Send-DemoShiftEvent` и коллекция `platform/docs/qa/postman_problem_event_demo_collection.json` описаны в `platform/docs/NODE_RED_PROBLEM_EVENTS_DASHBOARD.md`.

Проверка создания:

```powershell
Send-DemoShiftEvent business
Send-DemoShiftEvent contract
Send-DemoShiftEvent technical
```

Подождать 5–10 секунд и проверить, что события появились в обоих сервисах:

```powershell
curl.exe -s -H "X-Operational-Role: operations" `
  "http://oms.local/oms3/admin/problem-events?limit=5" |
  ConvertFrom-Json |
  Select-Object id, event_id, status, error_code, consumer_service
```

### 5.2. Подготовленные события для успешного reprocess и retry

Штатное событие `store_not_found` после Reprocess снова завершается бизнес-ошибкой, поэтому для проверки успешного завершения и управляемого retry используется прямая вставка в PostgreSQL. Событие создаётся в статусе `pending`, а payload не содержит `external_store_id = "missing"`; причина ошибки считается устранённой.

Функция создаёт событие в OMS3 или OMS4:

```powershell
function New-QaProblemEvent {
    param(
        [ValidateSet('oms3', 'oms4')][string]$Service,
        [ValidateSet('success', 'technical')][string]$Kind,
        [string]$Prefix = 'qa-e2e'
    )

    $suffix = (Get-Date).ToUniversalTime().ToString('yyyyMMddHHmmssfff')
    $problemEventId = [guid]::NewGuid().ToString()
    $eventId = "$Prefix-$Kind-$suffix"
    $correlationId = "qa-corr-$eventId"
    $shiftId = "qa-shift-$eventId"
    $reason = if ($Kind -eq 'technical') { 'force_technical_error' } else { 'qa_e2e_success' }

    $payload = [ordered]@{
        event_id = $eventId
        event_type = 'operations.shift.status_changed'
        schema_version = 1
        correlation_id = $correlationId
        producer = 'OMS5'
        shift_id = $shiftId
        previous_status = 'A20_SOURCING'
        new_status = 'A30_CHOICE'
        reason = $reason
    } | ConvertTo-Json -Compress

    $sqlTemplate = @'
INSERT INTO problem_events (
    id, event_id, event_type, schema_version, correlation_id, producer, shift_id, payload,
    error_type, error_code, error_message, status, attempt_count, max_attempts,
    first_failed_at, last_failed_at, consumer_service, created_at, updated_at
) VALUES (
    '__ID__', '__EVENT_ID__', 'operations.shift.status_changed', 1, '__CORRELATION_ID__', 'OMS5', '__SHIFT_ID__',
    $json$__PAYLOAD__$json$::jsonb,
    'business', 'store_not_found', 'Store is not registered in platform', 'pending', 0, 3,
    now(), now(), '__SERVICE__', now(), now()
)
ON CONFLICT (event_id) DO NOTHING
RETURNING id, event_id;
'@

    $sql = $sqlTemplate.
        Replace('__ID__', $problemEventId).
        Replace('__EVENT_ID__', $eventId).
        Replace('__CORRELATION_ID__', $correlationId).
        Replace('__SHIFT_ID__', $shiftId).
        Replace('__PAYLOAD__', $payload).
        Replace('__SERVICE__', $Service.ToUpper())

    $sql | kubectl -n oms exec -i "deployment/$Service-postgres" -- psql -U $Service -d $Service | Out-Host

    [pscustomobject]@{
        service          = $Service
        problem_event_id = $problemEventId
        event_id         = $eventId
        shift_id         = $shiftId
    }
}
```

Пример:

```powershell
$success = New-QaProblemEvent -Service oms3 -Kind success
$success | Format-List

$technical = New-QaProblemEvent -Service oms3 -Kind technical
$technical | Format-List
```

`success` завершается успешно, потому что payload валиден. `technical` завершается ошибкой `temporary_dependency_error` на каждой попытке, потому что содержит `reason = "force_technical_error"`.

Для OMS4 заменить `-Service oms3` на `-Service oms4`. Функция использует `deployment/oms4-postgres`, базу `oms4` и пользователя `oms4`.

### 5.3. Идентификаторы для проверок

Дальше в командах используются переменные:

```powershell
$id = "<problem_event_id>"
$eventId = "<event_id>"
$auditId = "<audit_id>"
$base3 = "http://oms.local/oms3"
$base4 = "http://oms.local/oms4"
$ops = @{ "X-Operational-Role" = "operations" }
```

## 6. Тест-кейсы

### 6.1. Блок A. Базовая линия и консоль

#### TC-A01. Консоль загружает все cursor-страницы и показывает полный счётчик

Шаги:

1. Выполнить обход API из раздела 4.3 и записать `N3`, `N4`, `N`.
2. Открыть `http://localhost:1880/ops/problem-events`.
3. Сравнить подпись `Всего`, счётчики OMS3 и OMS4 с `N3`, `N4`, `N`.
4. Выбрать в футере таблицы `Items per page: All`.
5. Проверить футер: он должен показывать диапазон `1-N of N`.
6. Проверить, что в таблице нет визуальных дублей, а по API нет повторяющихся пар `consumer_service + id`.

Ожидаемый результат:

- `Всего: N`, `OMS3: N3`, `OMS4: N4`;
- `All` показывает все `N` строк, а не только первые 50;
- количество строк в таблице совпадает с `N`;
- дублей по `service + id` нет;
- если `N=0`, консоль показывает `Событий нет`, счётчик равен 0 и ошибки нет;
- одинаковые `event_id` в OMS3 и OMS4 не считаются дублем, потому что это две независимые записи двух сервисов.

#### TC-A02. Пагинация таблицы выполняется на клиенте

Шаги:

1. Оставить открытой консоль со списком.
2. Открыть DevTools → Network и отфильтровать запросы по `problem-events`.
3. Переключить `Items per page` последовательно на 10, 25, 50, 100 и `All`.
4. Перейти на следующую и предыдущую страницу таблицы.
5. Нажать «Обновить» и проверить, что список загружается заново с начала.
6. Убедиться, что серверных кнопок «Вперёд» и «Назад» и подписи «Страница N» нет.

Ожидаемый результат:

- переключение размера страницы и переходы не создают новых запросов к API;
- «Обновить» очищает курсоры и накопленный список и загружает все страницы заново;
- таблица показывает выбранное количество строк из уже загруженного списка;
- счётчик `Всего` не меняется при переключении страниц;
- состояние списка хранится в flow context и теряется после redeploy или restart Node-RED — это известное ограничение, а не дефект.

#### TC-A03. Порядок списка совпадает с сортировкой API

Шаги:

1. Получить полный список API из раздела 4.3.
2. Построить ожидаемый порядок:

```powershell
$all = @($oms3 + $oms4)
$expected = @($all |
    Sort-Object `
        @{ Expression = { [datetime]$_.first_failed_at }; Descending = $true },
        @{ Expression = { $_.id }; Descending = $true })
```

3. Сравнить первую и последнюю строки таблицы с `$expected[0]` и `$expected[-1]`.
4. Проверить, что в таблице нет пары соседних строк, где следующая строка новее предыдущей.

Ожидаемый результат:

- сортировка `first_failed_at desc, id desc`;
- при равном `first_failed_at` порядок определяется `id` по убыванию;
- объединённый список OMS3 и OMS4 не перемешивает страницы одного сервиса.

#### TC-A04. Карточка события показывает полный контекст

Шаги:

1. Выбрать в таблице событие в статусе `pending` с непустым `payload`. Для проверки Kafka-метаданных используйте событие, созданное через Kafka (раздел 5.1), а не SQL-fixture: у fixture поля `source_topic`, `source_partition` и `source_offset` равны `null`.
2. Проверить заголовок карточки: `event_type`, `status`, `consumer_service`, `id`.
3. Проверить блок ошибки: `error_type`, `error_code`, `error_message`, `attempt_count`, `max_attempts`, `first_failed_at`, `last_failed_at`, `next_retry_at`.
4. Проверить блок ручного действия: `last_manual_action`, автор, время, комментарий, `manual_action_status`, `manual_action_result`, `processing_started_at`, `processing_worker_id`.
5. Проверить историю: не больше 20 записей, порядок `requested_at desc`.
6. Убедиться, что `payload` по умолчанию свёрнут и раскрывается по нажатию.
7. Проверить Kafka-метаданные: `source_topic`, `source_partition`, `source_offset`, `kafka_key`, `correlation_id`, `producer`, `schema_version`.
8. Выполнить `Ignore` с комментарием `<script>alert(1)</script>`, затем открыть карточку и проверить, что комментарий отображается как текст, а не выполняется.

Ожидаемый результат:

- все перечисленные поля отображаются;
- отсутствующие значения показаны как `-` или `Payload отсутствует`;
- HTML из комментария и payload экранируется;
- история не превышает 20 записей;
- карточка не делает запрос списка при открытии.

#### TC-A05. Частичный отказ OMS4 не скрывает события OMS3

Шаги:

1. Остановить API OMS4, не трогая worker и relay:

```powershell
kubectl -n oms scale deployment/oms4 --replicas=0
kubectl -n oms wait --for=delete pod -l app=oms4 --timeout=120s
```

2. Открыть консоль или нажать «Обновить».
3. Проверить баннер и список.
4. Запустить OMS4:

```powershell
kubectl -n oms scale deployment/oms4 --replicas=1
kubectl -n oms rollout status deployment/oms4 --timeout=180s
```

5. Нажать «Повторить» в баннере.
6. Проверить, что оба сервиса загрузились и дублей нет.

Ожидаемый результат:

- события OMS3 остаются на странице;
- баннер содержит `OMS4: HTTP 503` или текст ошибки Gateway;
- список помечен как неполный;
- кнопка «Повторить» перезагружает список с начала;
- после восстановления OMS4 баннер исчезает, счётчики совпадают с API, дублей нет.

#### TC-A06. Частичный отказ OMS3 симметричен

Повторить TC-A05 для OMS3:

```powershell
kubectl -n oms scale deployment/oms3 --replicas=0
kubectl -n oms wait --for=delete pod -l app=oms3 --timeout=120s
# открыть консоль
kubectl -n oms scale deployment/oms3 --replicas=1
kubectl -n oms rollout status deployment/oms3 --timeout=180s
```

Ожидаемый результат: события OMS4 остаются, баннер содержит `OMS3: HTTP 503`, после восстановления список полный.

#### TC-A07. Запрос без роли `operations` отклоняется

Шаги:

1. Выполнить запрос без заголовка роли:

```powershell
curl.exe -s -o - -w "`nHTTP %{http_code}`n" `
  "http://oms.local/oms3/admin/problem-events?limit=1"
```

2. Выполнить запрос с ролью `user`:

```powershell
curl.exe -s -o - -w "`nHTTP %{http_code}`n" `
  -H "X-Operational-Role: user" `
  "http://oms.local/oms3/admin/problem-events?limit=1"
```

Ожидаемый результат:

- оба запроса возвращают `403`;
- тело содержит `Operations role is required`;
- действие с ролью `user` также возвращает `403`;
- консоль при 403 показывает баннер с текстом ошибки и блокирует действия. Для проверки UI используется тестовая копия flow с изменённым заголовком; на основном flow заголовок задан как `operations`.

#### TC-A08. Карточка удалённого события даёт 404

Шаги:

1. Создать событие `success`, нажать «Обновить» и открыть его карточку в консоли:

```powershell
$fixture = New-QaProblemEvent -Service oms3 -Kind success
$id = $fixture.problem_event_id
```

2. Удалить событие из PostgreSQL:

```powershell
kubectl -n oms exec deployment/oms3-postgres -- psql -U oms3 -d oms3 `
  -c "delete from problem_events where id = '$id';"
```

3. В карточке нажать `Reprocess`, ввести комментарий и подтвердить.
4. Проверить реакцию консоли.

Ожидаемый результат:

- API возвращает `404` с `{"detail":"Problem event not found"}`;
- панель действия закрывается;
- показывается сообщение `Событие не найдено`;
- строка удаляется из текущей страницы и буферов;
- действия для этой карточки блокируются.

#### TC-A09. Запрещённое действие возвращает 409 с кодом

Шаги:

1. Взять событие в статусе `resolved`.
2. Выполнить Reprocess:

```powershell
curl.exe -s -o - -w "`nHTTP %{http_code}`n" `
  -H "X-Operational-Role: operations" `
  -H "Content-Type: application/json" `
  -X POST "$base3/admin/problem-events/$id/reprocess" `
  -d '{"comment":"repeat"}'
```

3. Повторить для остальных запрещённых переходов:

| Действие | Исходный статус | Ожидаемый код |
| --- | --- | --- |
| Reprocess | `resolved` | `problem_event_not_reprocessable` |
| Reprocess | `dlq` | `problem_event_not_reprocessable` |
| Ignore | `ignored` | `problem_event_not_ignorable` |
| Manual review | `manual_review` | `problem_event_not_reviewable` |
| DLQ | `dlq` | `problem_event_not_dlqable` |
| Любое | `retrying` с активным lease | `manual_action_in_progress` |

4. Проверить метрику:

```powershell
kubectl -n oms port-forward svc/oms3 18003:80
curl.exe -s http://localhost:18003/metrics | Select-String "problem_event_action_rejected_total"
```

Ожидаемый результат:

- `409` и тело `{"detail":{"code":"<код>","message":"<текст>"}}`;
- консоль показывает баннер с кодом и текстом, перечитывает карточку и строку;
- событие не меняет статус;
- метрика `problem_event_action_rejected_total` увеличивается по соответствующему `code`.

#### TC-A10. Комментарий обязателен, обрезается и ограничен 1000 символами

Шаги:

1. Открыть событие в статусе `pending`.
2. Нажать `Reprocess`.
3. Оставить поле пустым и подтвердить.
4. Ввести строку из пробелов и подтвердить.
5. Ввести 1001 символ и подтвердить.
6. Ввести 1000 символов с пробелами по краям и подтвердить.
7. Выполнить прямой запрос с пустым комментарием:

```powershell
curl.exe -s -o - -w "`nHTTP %{http_code}`n" `
  -H "X-Operational-Role: operations" `
  -H "Content-Type: application/json" `
  -X POST "$base3/admin/problem-events/$id/reprocess" `
  -d '{"comment":"   "}'
```

8. Выполнить прямой запрос с 1001 символом и проверить `comment_too_long`.

Ожидаемый результат:

- пустой комментарий: UI показывает `Введите комментарий`, запрос не отправляется;
- строка из пробелов: UI считает комментарий пустым;
- 1001 символ: UI показывает `Не больше 1000 символов`;
- 1000 символов с пробелами: запрос принимается, в БД сохраняется обрезанное значение;
- прямой запрос с пустым комментарием: `422`, `comment_required`, `Comment is required`;
- прямой запрос с 1001 символом: `422`, `comment_too_long`, `Comment must be at most 1000 characters`;
- счётчик `problem_event_action_rejected_total{code="comment_required"}` увеличивается, а для 1001 символа — `{code="comment_too_long"}`.

#### TC-A11. Повреждённый cursor даёт 422 `invalid_cursor`

Шаги:

```powershell
curl.exe -s -o - -w "`nHTTP %{http_code}`n" `
  -H "X-Operational-Role: operations" `
  "http://oms.local/oms3/admin/problem-events?cursor=bad"
```

Ожидаемый результат:

- `422`;
- тело `{"detail":{"code":"invalid_cursor","message":"Cursor is invalid"}}`;
- консоль при таком ответе сбрасывает пагинацию обоих сервисов, очищает список, загружает его с начала и показывает баннер `Курсор сброшен, показана первая страница (invalid_cursor)`;
- другие ошибки списка курсор не сбрасывают.

#### TC-A12. Polling карточки после reprocess

Шаги:

1. Создать событие `success`, нажать «Обновить» в консоли и открыть карточку.
2. Нажать `Reprocess`, ввести комментарий и подтвердить.
3. Не обновляя страницу, наблюдать карточку и вкладку Network в течение 10–30 секунд.
4. Проверить строку события в таблице.
5. Дождаться завершения действия.

Ожидаемый результат:

- сразу после ответа карточка показывает `Обработка: в очереди`;
- в течение первых 60 секунд запросы к карточке идут каждые 2 секунды, затем каждые 10 секунд;
- после `finished` polling останавливается, запросы к карточке прекращаются;
- после `failed` polling также останавливается, карточка показывает ошибку;
- строка в таблице обновляется на месте, список не перезагружается;
- при выборе другого события, нажатии «Обновить» или через 360 секунд polling останавливается; по таймауту показывается `Обработка не подтверждена, обновите карточку`;
- при 404 polling останавливается, событие удаляется из страницы, карточка показывает `Событие не найдено`;
- при 403 polling останавливается, показывается баннер `Нет роли operations`.

### 6.2. Блок B. Синхронные действия

Синхронные действия не создают задание RabbitMQ. Они меняют статус события, пишут строку действия и одно audit-событие `finished` в `audit_outbox`.

#### TC-B01. Ignore переводит событие в `ignored`

Шаги:

1. Создать событие `success` и оставить его в `pending`:

```powershell
$ignoreFixture = New-QaProblemEvent -Service oms3 -Kind success
$id = $ignoreFixture.problem_event_id
```

2. Выполнить:

```powershell
curl.exe -s -o - -w "`nHTTP %{http_code}`n" `
  -H "X-Operational-Role: operations" `
  -H "Content-Type: application/json" `
  -X POST "$base3/admin/problem-events/$id/ignore" `
  -d '{"comment":"QA ignore action"}'
```

3. Проверить событие, действие и outbox по SQL из раздела 11.
4. Открыть карточку в консоли.

Ожидаемый результат:

- `200`, `status=ignored`;
- `last_manual_action=ignore`, `manual_action_status=finished`, `manual_action_result=applied`;
- `next_retry_at=null`, `last_retry_interval=null`;
- одна строка `problem_event_actions` со статусом `finished` и результатом `applied`;
- в `problem_event_outbox` нет новой строки;
- в `audit_outbox` одно событие `finished` с `action=ignore`, `result=applied`, тем же `trace_id`;
- консоль показывает `Ignore · завершено` и историю действия.

#### TC-B02. Manual review переводит событие в `manual_review`

Повторить TC-B01 с путём `/manual-review`. Для чистоты проверки создать отдельное событие в `pending`, чтобы результат не зависел от предыдущего действия.

Ожидаемый результат:

- `status=manual_review`;
- `manual_action_status=finished`, `manual_action_result=applied`;
- `next_retry_at=null`;
- audit-событие `finished` с `action=manual_review`;
- консоль показывает `Manual review · завершено`.

#### TC-B03. DLQ переводит событие в `dlq`

Повторить TC-B01 с путём `/dlq`. Для чистоты проверки создать отдельное событие в `pending`.

Ожидаемый результат:

- `status=dlq`;
- `manual_action_status=finished`, `manual_action_result=applied`;
- `next_retry_at=null`;
- audit-событие `finished` с `action=dlq`;
- консоль показывает `DLQ · завершено`;
- событие остаётся доступным оператору, автоматическая очистка его не удаляет.

#### TC-B04. Повторный клик и конкурентные запросы не создают второе действие

Шаги:

1. Создать событие `success` в `pending` для проверки UI, нажать «Обновить» и записать его `id` как `$idUi`:

```powershell
$uiFixture = New-QaProblemEvent -Service oms3 -Kind success
$idUi = $uiFixture.problem_event_id
```

2. В консоли открыть карточку `$idUi` и нажать `Reprocess`.
3. Быстро нажать «Подтвердить» дважды.
4. Проверить Network: должен быть один POST.
5. Создать второе событие `success` в `pending` и записать его `id` как `$idApi`:

```powershell
$apiFixture = New-QaProblemEvent -Service oms3 -Kind success
$idApi = $apiFixture.problem_event_id
```

6. Выполнить два параллельных API-запроса на `$idApi` (нужен PowerShell 7+ из-за `ForEach-Object -Parallel`):

```powershell
$id = $idApi
$body = '{"comment":"QA concurrent"}'
1..2 | ForEach-Object -Parallel {
    curl.exe -s -o NUL -w "%{http_code}`n" `
      -H "X-Operational-Role: operations" `
      -H "Content-Type: application/json" `
      -X POST "http://oms.local/oms3/admin/problem-events/$using:id/reprocess" `
      -d $using:body
}
```

Ожидаемый результат:

- UI отправляет один POST для `$idUi`, кнопка блокируется до ответа;
- для `$idUi` создаётся одна строка действия и одна строка outbox;
- один API-запрос для `$idApi` возвращает `200`, второй — `409` с `manual_action_in_progress` или `problem_event_not_reprocessable`;
- в `problem_event_actions` ровно одна строка для поколения `$idApi`;
- в `problem_event_outbox` ровно одна строка для поколения `$idApi`;
- повторная доставка сообщения не создаёт второе действие.

### 6.3. Блок C. Асинхронная обработка

#### TC-C01. Успешный reprocess проходит `queued -> processing -> finished` и завершается `resolved`

Шаги:

1. Создать событие `success` в OMS3 и записать `$id`:

```powershell
$success = New-QaProblemEvent -Service oms3 -Kind success
$id = $success.problem_event_id
```

2. Выполнить Reprocess с `traceparent`:

```powershell
$response = Invoke-WebRequest `
  -Method Post `
  -Uri "$base3/admin/problem-events/$id/reprocess" `
  -Headers @{
      'X-Operational-Role' = 'operations'
      'traceparent' = '00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01'
  } `
  -ContentType 'application/json' `
  -Body '{"comment":"QA e2e success"}'

$response.StatusCode
$response.Content | ConvertFrom-Json |
  Select-Object status, manual_action_status, processing_generation, last_manual_action
```

3. Сразу проверить ответ API.
4. Подождать 5–30 секунд и проверить событие, действие, outbox и audit-outbox по SQL из раздела 11.
5. Открыть карточку и проверить статус, результат и историю.
6. Проверить OpenSearch по `problem_event_id` (раздел 12).

Ожидаемый результат:

- ответ `200`;
- сразу после ответа: `status=retry_scheduled`, `manual_action_status=queued`, `last_manual_action=reprocess`, `processing_generation` увеличился на 1, комментарий сохранён;
- после обработки: `status=resolved`, `manual_action_status=finished`, `manual_action_result=resolved`, `resolved_by=reprocessor`, `processing_started_at`, `processing_worker_id` и `processing_lease_until` очищены;
- `problem_event_actions`: одна строка `finished/resolved`, заполнены `processing_started_at`, `finished_at`, `worker_id`, `trace_id`;
- `problem_event_outbox`: одна опубликованная строка с `routing_key=problem-events.reprocess.manual`;
- `audit_outbox`: три опубликованные строки `queued`, `processing`, `finished` с одинаковым `trace_id=4bf92f3577b34da6a3ce929d0e0e4736`;
- консоль: строка `resolved`, действие `Reprocess · завершено`, история содержит действие и результат;
- OpenSearch: три документа с одинаковым `problem_event_id`, `_id` равен `audit_id`, последний документ имеет `action_status=finished` и `result=resolved`;
- в audit-документах нет комментария и payload события.

Примечание: стадия `processing` может быть короче интервала polling (2 секунды), поэтому на экране она иногда не видна. Её наличие подтверждается строкой `problem_event_actions.status=processing` и audit-событием `processing`, а не только карточкой.

#### TC-C02. Техническая ошибка включает retry 5m, 15m, 1h и затем `manual_review`

Шаги:

1. Создать событие `technical` в OMS3 и записать `$id`:

```powershell
$technical = New-QaProblemEvent -Service oms3 -Kind technical
$id = $technical.problem_event_id
```

2. Выполнить Reprocess:

```powershell
Invoke-RestMethod -Method Post `
  -Uri "$base3/admin/problem-events/$id/reprocess" `
  -Headers $ops `
  -ContentType 'application/json' `
  -Body '{"comment":"QA retry"}'
```

3. Дождаться первой неуспешной попытки.
4. Проверить RabbitMQ: сообщение должно быть в `problem-events.retry.5m`.
5. Переместить сообщение в `problem-events.reprocess` через RabbitMQ Management UI: `Queues → problem-events.retry.5m → Move messages → problem-events.reprocess`. Это заменяет ожидание TTL.
6. Повторить шаги 4–5 для `problem-events.retry.15m` и `problem-events.retry.1h`.
7. После четвёртой неуспешной попытки проверить событие и очередь.

Ожидаемый результат:

| Попытка | `attempt_count` | `status` | `last_retry_interval` | Очередь |
| --- | ---: | --- | --- | --- |
| 1 | 1 | `retry_scheduled` | `5m` | `problem-events.retry.5m` |
| 2 | 2 | `retry_scheduled` | `15m` | `problem-events.retry.15m` |
| 3 | 3 | `retry_scheduled` | `1h` | `problem-events.retry.1h` |
| 4 | 4 | `manual_review` | `null` | сообщения нет |

Дополнительно:

- `manual_action_status=failed`, `manual_action_result=temporary_dependency_error`;
- `next_retry_at` заполнен для попыток 1–3 и равен `null` для `manual_review`;
- в `problem_event_actions` не появляются новые строки на автоматические retry: ручное действие одно;
- audit-события содержат `queued`, `processing`, `failed` для ручного действия и worker-события для retry;
- консоль показывает `Reprocess · ошибка` и результат `temporary_dependency_error`;
- после `manual_review` новые retry-сообщения не создаются.

#### TC-C03. Fencing не даёт старому или повторному сообщению изменить событие

Шаги:

1. Взять событие после успешного Reprocess (терминальный `resolved`, `processing_generation=1`).
2. Опубликовать в `problem-events.reprocess` сообщение с текущим поколением. Публикация выполняется через RabbitMQ Management UI: `Queues → problem-events.reprocess → Publish message`, либо через `rabbitmqadmin`; payload:

```json
{"problem_event_id":"<id>","processing_generation":1}
```

3. Проверить событие и audit-события.
4. Взять событие `technical` после первой неуспешной попытки (`retry_scheduled`, `processing_generation=2`) и опубликовать сообщение с поколением 1.
5. Опубликовать сообщение с поколением больше текущего, например 99.
6. Для проверки `duplicate` временно выставить событию `status=retrying`, `processing_worker_id='qa-worker'`, `processing_lease_until=now() + interval '5 minutes'` и опубликовать сообщение с текущим поколением.

Ожидаемый результат:

- терминальное событие: audit-событие с `result=skipped_terminal`, статус не меняется;
- старое поколение: audit-событие с `result=skipped_stale_generation`, статус не меняется;
- будущее поколение: решение `invalid_generation`, audit-событие не создаётся, статус не меняется;
- активный lease и повторное сообщение: решение `duplicate`, событие не меняется;
- метрики `problem_event_worker_duplicate_total`, `problem_event_worker_invalid_generation_total` и `problem_event_worker_lease_lost_total` доступны на порту метрик worker;
- ни в одном случае не создаётся второе действие.

#### TC-C04. Reaper восстанавливает событие после потерянного worker

Шаги:

1. Остановить problem relay OMS3, чтобы задание не попало в RabbitMQ, но worker и его reaper оставались запущенными:

```powershell
kubectl -n oms scale deployment/oms3-problem-event-relay --replicas=0
kubectl -n oms wait --for=delete pod -l app=oms3-problem-event-relay --timeout=120s
```

2. Создать событие `success` и выполнить Reprocess через консоль или API из раздела 10:

```powershell
$reaperFixture = New-QaProblemEvent -Service oms3 -Kind success
$id = $reaperFixture.problem_event_id
```

3. Убедиться, что событие в `retry_scheduled`, действие в `queued`, а `problem_event_outbox` содержит неопубликованную строку.
4. Сымитировать потерянный worker:

```sql
update problem_events
set status = 'retrying',
    processing_started_at = now(),
    processing_worker_id = 'qa-lost-worker',
    processing_lease_until = now() - interval '1 minute',
    manual_action_status = 'processing'
where id = '<id>';

update problem_event_actions
set status = 'processing',
    processing_started_at = now(),
    worker_id = 'qa-lost-worker'
where problem_event_id = '<id>'
  and processing_generation = (
      select processing_generation from problem_events where id = '<id>'
  );
```

5. Подождать до 90 секунд: reaper работает внутри запущенного worker и запускается раз в 60 секунд.
6. Проверить событие, действие, outbox и audit-outbox.
7. Запустить problem relay:

```powershell
kubectl -n oms scale deployment/oms3-problem-event-relay --replicas=1
kubectl -n oms rollout status deployment/oms3-problem-event-relay --timeout=180s
```

8. Дождаться сообщения в `problem-events.retry.5m` и переместить его в `problem-events.reprocess`, как в TC-C02, чтобы не ждать TTL.

Ожидаемый результат:

- после reaper: `status=retry_scheduled`, `attempt_count` увеличился на 1, `last_retry_interval=5m`;
- `processing_started_at`, `processing_worker_id`, `processing_lease_until` очищены;
- действие: `status=failed`, `result=worker_lost`;
- в `problem_event_outbox` появилась новая строка с новым `processing_generation` и `routing_key=problem-events.retry.5m`;
- audit-событие содержит `result=worker_lost`;
- после запуска relay новое сообщение появляется в `problem-events.retry.5m`; без ручного перемещения событие остаётся `retry_scheduled` до истечения TTL, и это ожидаемо;
- после перемещения сообщения в `problem-events.reprocess` worker обрабатывает новую попытку; старое сообщение фиксируется как `skipped_stale_generation`, а событие становится `resolved`;
- `manual_action_result` остаётся `worker_lost`, потому что это результат последнего ручного действия;
- если попытки исчерпаны, событие переходит в `manual_review`, а не зацикливается.

#### TC-C05. Остановленный RabbitMQ не блокирует API и консоль

Шаги:

1. Остановить RabbitMQ:

```powershell
kubectl -n oms scale deployment/rabbitmq --replicas=0
kubectl -n oms wait --for=delete pod -l app=rabbitmq --timeout=120s
```

2. Создать событие `success`, нажать «Обновить», открыть карточку и выполнить Reprocess через консоль:

```powershell
$rabbitFixture = New-QaProblemEvent -Service oms3 -Kind success
$id = $rabbitFixture.problem_event_id
```

3. Проверить ответ API, консоль и `problem_event_outbox`.
4. Запустить RabbitMQ:

```powershell
kubectl -n oms scale deployment/rabbitmq --replicas=1
kubectl -n oms rollout status deployment/rabbitmq --timeout=180s
```

5. Подождать до 180 секунд и проверить событие, outbox и worker.

Ожидаемый результат:

- API возвращает `200`, действие принимается, событие получает `retry_scheduled` и `manual_action_status=queued`;
- консоль загружает список и карточку, показывает `Reprocess · в очереди`;
- `problem_event_outbox` содержит неопубликованную строку, `published_at=null`;
- audit-событие `queued` всё равно попадает в Kafka и OpenSearch, потому что audit relay не зависит от RabbitMQ;
- после запуска RabbitMQ problem relay публикует задание, worker обрабатывает его и переводит событие в `resolved`;
- повторное действие оператора не требуется;
- в логах relay после восстановления нет crash loop, соединение восстанавливается.

Примечание: в dev RabbitMQ не имеет persistent volume. Остановка pod теряет очереди и сообщения, но outbox остаётся источником истины, поэтому задание публикуется заново. Это и проверяется.

#### TC-C06. Остановленный audit relay не теряет audit-события

Шаги:

1. Остановить audit relay OMS3:

```powershell
kubectl -n oms scale deployment/oms3-audit-relay --replicas=0
kubectl -n oms wait --for=delete pod -l app=oms3-audit-relay --timeout=120s
```

2. Создать событие `success` и выполнить Reprocess через консоль или API из раздела 10:

```powershell
$relayFixture = New-QaProblemEvent -Service oms3 -Kind success
$id = $relayFixture.problem_event_id
```

3. Дождаться, пока worker завершит обработку.
4. Проверить `audit_outbox`.
5. Запустить audit relay:

```powershell
kubectl -n oms scale deployment/oms3-audit-relay --replicas=1
kubectl -n oms rollout status deployment/oms3-audit-relay --timeout=180s
```

6. Подождать до 60 секунд и проверить `audit_outbox` и OpenSearch.

Ожидаемый результат:

- событие и действие завершаются независимо от audit relay;
- в `audit_outbox` три строки с `published_at=null`, `dead=false`;
- после запуска relay все три строки получают `published_at`, `attempts` увеличивается;
- consumer индексирует три документа, дублей по `audit_id` нет;
- API, worker и консоль не зависят от доступности Kafka и relay.

Полная проверка отказа Kafka в обязательный набор не входит: остановка Kafka влияет на audit relay и consumer. Для неразрушающей проверки используйте остановку audit relay. Kafka в dev работает на PVC `data-kafka-0`, поэтому после рестарта topic-и и сообщения сохраняются. Init-контейнер `kafka-topics-init` в pod audit-consumer при необходимости досоздаёт отсутствующие topic-и.

### 6.4. Блок D. Audit pipeline

Для проверок OpenSearch, Dashboards, Prometheus и метрик consumer заранее откройте port-forward из раздела 12. Проверки Kafka выполняются через `kubectl exec` и port-forward не требуют.

#### TC-D01. Kafka topic создан с нужными параметрами

Шаги:

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-topics.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --describe --topic oms.audit.v1

kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-topics.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --describe --topic oms.audit.v1.dlq
```

Ожидаемый результат:

- `PartitionCount: 3`;
- `ReplicationFactor: 1` в dev;
- `retention.ms=2592000000`;
- `cleanup.policy=delete`;
- `min.insync.replicas=1`;
- `compression.type=producer`;
- DLQ имеет то же число partitions и тот же retention;
- compaction не включена.

#### TC-D02. Audit-сообщения содержат нужный ключ и не содержат лишних данных

Шаги:

1. Взять `$id` из TC-C01.
2. Прочитать сообщения topic:

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-console-consumer.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --topic oms.audit.v1 `
  --from-beginning `
  --timeout-ms 10000 `
  --property print.key=true |
  Select-String $id
```

Ожидаемый результат:

- три сообщения с ключом, равным `problem_event_id`;
- в value есть `audit_id`, `schema_version=1`, `event_type=problem_event_action`, `service=OMS3`, `problem_event_id`, `correlation_id`, `trace_id`, `action=reprocess`, `action_status`, `processing_generation`, `occurred_at`;
- значения `action_status`: `queued`, `processing`, `finished`;
- `result` у `finished` равен `resolved`;
- `trace_id` одинаковый во всех трёх сообщениях и равен `4bf92f3577b34da6a3ce929d0e0e4736`;
- в сообщениях нет комментария и payload problem event;
- ключ сохраняет порядок событий одного problem event в одной партиции.

#### TC-D03. Повторная публикация не создаёт дубль по `audit_id`

Шаги:

1. Взять `$auditId` из строки `finished` в `audit_outbox`.
2. Проверить исходное количество:

```powershell
curl.exe -s "http://localhost:9200/oms-audit/_count?q=audit_id:$auditId"
```

3. Повторно опубликовать то же audit-событие в `oms.audit.v1`:

```powershell
$auditJson = kubectl -n oms exec deployment/oms3-postgres -- psql -U oms3 -d oms3 -tA `
  -c "select payload::text from audit_outbox where audit_id = '$auditId';"
$auditJson | kubectl -n oms exec -i statefulset/kafka -- /opt/kafka/bin/kafka-console-producer.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --topic oms.audit.v1
```

4. Подождать 5–10 секунд и повторить `_count`.
5. Проверить документ по `_id`:

```powershell
curl.exe -s "http://localhost:9200/oms-audit/_doc/$auditId?pretty"
```

Ожидаемый результат:

- `_count` остаётся `1`;
- документ существует в единственном экземпляре;
- `_id` документа равен `audit_id`;
- повторная индексация перезаписывает документ, а не создаёт второй;
- consumer увеличивает `audit_consumer_messages_total{result="indexed"}`, но количество документов не меняется.

#### TC-D04. Некорректное audit-событие попадает в DLQ

Шаги:

1. Сформировать событие с уникальным `audit_id` и некорректным `trace_id`:

```powershell
$badAuditId = [guid]::NewGuid().ToString()
$badEvent = [ordered]@{
    audit_id = $badAuditId
    schema_version = 1
    event_type = 'problem_event_action'
    service = 'OMS3'
    problem_event_id = if ($id) { $id } else { [guid]::NewGuid().ToString() }
    correlation_id = $null
    trace_id = 'bad-trace'
    action_id = $null
    action = 'ignore'
    action_status = 'finished'
    actor_id = 'operations'
    actor_name = $null
    from_status = 'pending'
    to_status = 'ignored'
    result = 'applied'
    processing_generation = 1
    occurred_at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss.ffffffZ')
}
$bad = $badEvent | ConvertTo-Json -Compress
$bad | kubectl -n oms exec -i statefulset/kafka -- /opt/kafka/bin/kafka-console-producer.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --topic oms.audit.v1
```

2. Подождать 2–5 секунд и прочитать DLQ:

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-console-consumer.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --topic oms.audit.v1.dlq `
  --from-beginning `
  --timeout-ms 8000 `
  --property print.key=true |
  Select-String $badAuditId
```

3. Проверить, что документ не проиндексирован:

```powershell
curl.exe -s "http://localhost:9200/oms-audit/_count?q=audit_id:$badAuditId"
```

4. Проверить метрику `audit_consumer_dlq_total{reason="schema"}`.

Ожидаемый результат:

- запись в DLQ содержит `audit_event`, `raw_message_base64`, `reason`, `timestamp`, `source_topic`, `source_partition`, `source_offset`;
- `_count` для плохого `audit_id` равен `0`;
- `audit_consumer_dlq_total{reason="schema"}` увеличился;
- alert `OmsAuditDlqGrowing` может перейти в `pending` или `firing` на 5 минут. Это ожидаемая реакция на тестовое сообщение, а не дефект;
- consumer продолжает обрабатывать topic и не блокирует партиции.

#### TC-D05. Исправленное событие с тем же `audit_id` индексируется

Шаги:

1. Взять `$bad` из TC-D04, заменить `trace_id` на 32 hex-символа и оставить тот же `audit_id`:

```powershell
$goodEvent = $bad | ConvertFrom-Json
$goodEvent.trace_id = '4bf92f3577b34da6a3ce929d0e0e4736'
$good = $goodEvent | ConvertTo-Json -Compress
$good | kubectl -n oms exec -i statefulset/kafka -- /opt/kafka/bin/kafka-console-producer.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --topic oms.audit.v1
```

2. Подождать 5–10 секунд и проверить `_count` и документ:

```powershell
curl.exe -s "http://localhost:9200/oms-audit/_count?q=audit_id:$badAuditId"
curl.exe -s "http://localhost:9200/oms-audit/_doc/$badAuditId?pretty"
```

Ожидаемый результат:

- документ появился, `_count=1`;
- запись в DLQ остаётся, consumer не переигрывает её автоматически;
- повторная публикация с тем же `audit_id` не создаёт дубль;
- документ содержит исправленный `trace_id`.

#### TC-D06. Replay не создаёт дублей и возвращает lag к нулю

Шаги:

1. Зафиксировать количество документов для тестового `problem_event_id`, число уникальных `audit_id` и общее количество документов:

```powershell
curl.exe -s -X POST "http://localhost:9200/oms-audit/_search?pretty" `
  -H "Content-Type: application/json" `
  -d '{"size":0,"query":{"term":{"problem_event_id":"<problem_event_id>"}},"aggs":{"unique_audit_ids":{"cardinality":{"field":"audit_id"}}}}'

curl.exe -s "http://localhost:9200/oms-audit/_count"
```

2. Остановить consumer:

```powershell
kubectl -n oms scale deployment/audit-consumer --replicas=0
kubectl -n oms wait --for=delete pod -l app=audit-consumer --timeout=120s
```

3. Сбросить offset группы на начало topic:

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-consumer-groups.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --group platform.oms-audit `
  --reset-offsets --to-earliest `
  --topic oms.audit.v1 --execute
```

4. Запустить consumer:

```powershell
kubectl -n oms scale deployment/audit-consumer --replicas=1
kubectl -n oms rollout status deployment/audit-consumer --timeout=180s
```

5. Дождаться lag 0:

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-consumer-groups.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --describe --group platform.oms-audit
```

6. Повторить подсчёт из шага 1.

Ожидаемый результат:

- lag по всем трём партициям равен `0`;
- количество документов для тестового `problem_event_id` не изменилось;
- `cardinality(audit_id)` равно общему числу документов в выборке;
- общее количество документов не выросло, если индексы и документы не удалялись вручную или по ISM. Если индекс был удалён по retention, replay создаёт его заново, и это ожидаемо;
- consumer ready, без crash loop;
- повторная индексация перезаписывает те же `_id`.

Примечание: `--to-earliest` переигрывает весь topic. На production используйте `--to-datetime` с ограниченным окном. На dev topic небольшой, полный replay допустим. Если в topic остались сообщения, которые уже уходили в DLQ, replay отправит их в DLQ повторно; это ожидаемо и не влияет на идемпотентность документов.

#### TC-D07. Шаблон, mapping и alias соответствуют требованиям

Шаги:

```powershell
curl.exe -s "http://localhost:9200/_index_template/oms-audit-template?pretty"
curl.exe -s "http://localhost:9200/oms-audit-*/_mapping?pretty"
curl.exe -s "http://localhost:9200/_cat/aliases/oms-audit?v"
curl.exe -s "http://localhost:9200/_cat/indices/oms-audit-*?v&s=index"
```

Ожидаемый результат:

- шаблон применяется к `oms-audit-*`;
- `number_of_shards=1`, `number_of_replicas=0` в dev, `refresh_interval=5s`, `dynamic=false`;
- типы полей: `audit_id`, `event_type`, `service`, `problem_event_id`, `correlation_id`, `trace_id`, `action_id`, `action`, `action_status`, `actor_id`, `actor_name`, `from_status`, `to_status`, `result` — `keyword`; `schema_version` — `integer`; `processing_generation` — `long`; `occurred_at` — `date`;
- alias `oms-audit` указывает на дневные индексы;
- новые индексы получают alias автоматически;
- индексы `oms-audit-*` имеют статус `green`.

#### TC-D08. ISM-политика удаляет индексы через 30 дней

Шаги:

```powershell
curl.exe -s "http://localhost:9200/_plugins/_ism/explain/oms-audit-*?pretty&show_policy=true"
curl.exe -s "http://localhost:9200/_plugins/_ism/policies/oms-audit-30d?pretty"
```

Ожидаемый результат:

- у каждого индекса `oms-audit-*` `policy_id=oms-audit-30d` и `enabled=true`;
- политика содержит переход в `delete` по `min_index_age=30d`;
- удаление выполняется действием `delete`;
- политика подключена через `ism_template` к `oms-audit-*`.

Не нужно ждать 30 дней. Для проверки самого удаления используется временная политика с `min_index_age=1m` по процедуре из `platform/docs/OPENSEARCH_RUNBOOK.md`, раздел «ISM и хранение 30 дней». После проверки временную политику и тестовый индекс удалить.

#### TC-D09. Dashboards показывают audit-события

Шаги:

1. Открыть port-forward:

```powershell
kubectl -n oms port-forward svc/opensearch-dashboards 5601:5601
```

2. Открыть `http://localhost:5601`.
3. Проверить index pattern `oms-audit-*` и поле времени `occurred_at`.
4. Проверить saved searches: `OMS audit events`, `OMS audit actions`, `OMS audit errors and results`.
5. Открыть dashboard `OMS audit`, проверить три панели.
6. Найти событие по `problem_event_id` из TC-C01.

Ожидаемый результат:

- dashboard `OMS audit` существует и содержит три панели;
- saved searches возвращают данные;
- поиск по `problem_event_id` показывает три документа;
- поиск по `trace_id` показывает события одного действия;
- фильтр по `actor_id=operations` и `service=OMS3` работает;
- комментарий и payload problem event в Dashboards отсутствуют.

Проверка через API:

```powershell
curl.exe -s -H "osd-xsrf: true" `
  "http://localhost:5601/api/saved_objects/_find?type=dashboard&search=OMS"
```

Ожидается `total=1` и `title="OMS audit"`.

#### TC-D10. Consumer готов, lag нулевой, ошибок индексации нет

Шаги:

```powershell
kubectl -n oms port-forward svc/audit-consumer 8080:8080
curl.exe -s http://localhost:8080/readyz
curl.exe -s http://localhost:8080/metrics |
  Select-String "audit_consumer_ready|audit_consumer_lag|audit_consumer_opensearch_failures_total"
```

Ожидаемый результат:

- `/readyz` возвращает успешный ответ;
- `audit_consumer_ready 1`;
- `audit_consumer_lag{partition=...} 0` для всех партиций;
- `audit_consumer_opensearch_failures_total 0`;
- `kafka_consumergroup_lag` по группе `platform.oms-audit` равен `0`;
- pod `audit-consumer` в состоянии `Ready`, без crash loop. После тестов отказа OpenSearch допускается один рестарт, после восстановления — снова `Ready`.

### 6.5. Блок E. Эксплуатационные проверки

#### TC-E01. Правила Prometheus загружены и не горят без причины

Шаги:

```powershell
kubectl -n oms port-forward svc/prometheus 9090:9090
curl.exe -s "http://localhost:9090/api/v1/rules"
```

Ожидаемый результат:

- присутствуют правила `OmsAuditConsumerMetricsMissing`, `OmsAuditConsumerNotReady`, `OmsAuditConsumerLagHigh`, `OmsAuditDlqGrowing`, `OmsAuditOpenSearchFailures`, `OmsAuditOpenSearchClusterRed`, `OmsAuditOpenSearchDiskHigh`, `OmsAuditOpenSearchHeapHigh`;
- в нормальном состоянии все `inactive`;
- после TC-D04 `OmsAuditDlqGrowing` может быть `pending` или `firing` в течение 5 минут, затем возвращается в `inactive`;
- `OmsAuditConsumerLagHigh` не горит при lag 0;
- `OmsAuditOpenSearchClusterRed` не горит, пока кластер `yellow` или `green`.

#### TC-E02. OMS3 и OMS4 ведут себя одинаково

Шаги:

1. Повторить TC-C01 для OMS4:

```powershell
$success4 = New-QaProblemEvent -Service oms4 -Kind success
```

2. Выполнить Reprocess через `$base4`.
3. Сравнить статусы, коды, action и audit-события с OMS3.
4. Создать событие в OMS4 и повторить TC-B01 через `$base4`.
5. Проверить очереди с суффиксом `.oms4` и базу `oms4`.

Ожидаемый результат:

- статусы и результаты совпадают с OMS3;
- `consumer_service=OMS4`;
- audit-события имеют `service=OMS4`;
- используются очереди `problem-events.reprocess.oms4`, `problem-events.reprocess.manual.oms4`, `problem-events.retry.*.oms4`;
- Kafka key остаётся `problem_event_id`, topic общий `oms.audit.v1`;
- ошибки и коды совпадают, включая `comment_required` и `problem_event_not_reprocessable`.

#### TC-E03. Smoke-проверка ретенции PostgreSQL (опционально)

Выполняется, если нужно подтвердить, что CronJob ретенции работает. Не является частью сквозного сценария.

Шаги:

1. Вставить в OMS3 три события с разными датами:

```sql
insert into problem_events (
    id, event_id, event_type, schema_version, correlation_id, producer, shift_id, payload,
    error_type, error_code, error_message, status, attempt_count, max_attempts,
    first_failed_at, last_failed_at, consumer_service, created_at, updated_at
) values
('11111111-1111-4111-8111-111111111111', 'qa-ret-resolved-31d', 'operations.shift.status_changed', 1, null, 'OMS5', 'qa-ret', '{}'::jsonb, 'business', 'store_not_found', 'qa', 'resolved', 0, 3, now() - interval '31 days', now() - interval '31 days', 'OMS3', now() - interval '31 days', now() - interval '31 days'),
('22222222-2222-4222-8222-222222222222', 'qa-ret-resolved-29d', 'operations.shift.status_changed', 1, null, 'OMS5', 'qa-ret', '{}'::jsonb, 'business', 'store_not_found', 'qa', 'resolved', 0, 3, now() - interval '29 days', now() - interval '29 days', 'OMS3', now() - interval '29 days', now() - interval '29 days'),
('33333333-3333-4333-8333-333333333333', 'qa-ret-dlq-31d', 'operations.shift.status_changed', 1, null, 'OMS5', 'qa-ret', '{}'::jsonb, 'contract', 'unsupported_schema_version', 'qa', 'dlq', 0, 3, now() - interval '31 days', now() - interval '31 days', 'OMS3', now() - interval '31 days', now() - interval '31 days');
```

2. Запустить ретенцию одноразовым Job:

```powershell
$job = "qa-retention-$(Get-Date -Format 'yyyyMMddHHmmss')"
kubectl -n oms create job $job --from=cronjob/oms3-problem-event-retention
kubectl -n oms wait --for=condition=complete "job/$job" --timeout=300s
kubectl -n oms logs "job/$job"
kubectl -n oms delete job $job
```

3. Проверить события:

```sql
select event_id, status, updated_at from problem_events
where event_id like 'qa-ret-%'
order by event_id;
```

Ожидаемый результат:

- `qa-ret-resolved-31d` удалено;
- `qa-ret-resolved-29d` осталось;
- `qa-ret-dlq-31d` осталось;
- если в базе есть действия и outbox старше 30 дней, они удаляются по тем же правилам; у вставленных событий действий и outbox нет;
- `dlq` не удаляется, потому что остаётся очередью работы оператора.

#### TC-E04. Импорт JSON-store (не переигрывается на этом стенде)

Импорт проверялся при приёмке `OMS-ADMIN-0002`: `--dry-run`, повторный импорт без дублей, сверка количества и SHA-256, перевод `retry_scheduled` и `retrying` в `manual_review`.

На текущем стенде PVC `oms3-problem-events-pvc` и `oms4-problem-events-pvc` удалены, JSON-копии сохранены вне кластера. Поэтому импорт не входит в сквозной сценарий и повторно не выполняется. Если JSON-store снова смонтирован, используется `platform/docs/PROBLEM_EVENT_JSON_IMPORT.md`.

## 7. Сводные критерии приёмки

- Консоль загружает все страницы OMS3 и OMS4, счётчики совпадают с API, дублей по `service + id` нет.
- Частичный отказ одного сервиса не скрывает события второго; «Повторить» восстанавливает полный список.
- API возвращает `403` без роли, `404` для отсутствующего события, `409` для запрещённого действия, `422` для комментария и курсора, `503` при недоступном сервисе.
- Ignore, Manual review и DLQ меняют статус, пишут действие и audit-событие, не создают задание RabbitMQ.
- Reprocess создаёт задание, worker выставляет lease, действие проходит `queued -> processing -> finished/failed`, событие получает `resolved` или `retry_scheduled`.
- Техническая ошибка проходит интервалы `5m`, `15m`, `1h`, затем событие переходит в `manual_review`.
- Повторная доставка и старое поколение не меняют событие; duplicate, terminal и stale generation различаются в audit-событиях.
- Reaper восстанавливает событие после потерянного worker, действие получает `worker_lost`.
- API и консоль работают при остановленном RabbitMQ; outbox публикуется после восстановления.
- Audit relay переживает остановку и публикует накопленные строки; consumer индексирует их без дублей.
- Topic `oms.audit.v1` имеет 3 партиции, retention 30 дней, `cleanup.policy=delete`, ключ `problem_event_id`.
- Audit-событие не содержит комментарий и payload; `trace_id` сохраняется во всех трёх событиях `queued`, `processing`, `finished`.
- DLQ содержит исходное сообщение и причину; исправленное событие с тем же `audit_id` индексируется.
- Replay возвращает lag к нулю и не увеличивает количество документов, кроме случая, когда ISM уже удалила индекс и replay создаёт его заново.
- Mapping, alias, ISM 30 дней и Dashboards соответствуют требованиям.
- Prometheus-правила загружены; после тестового DLQ алерт временно горит и затем снимается.
- OMS3 и OMS4 симметричны по статусам, кодам, audit-событиям и поведению очередей.

## 8. Очистка

1. Удалить тестовые события и связанные действия:

```sql
delete from problem_events
where event_id like 'qa-e2e-%'
   or event_id like 'qa-ret-%'
   or event_id like 'qa-doc-check-%';
```

2. Удалить строки outbox для тестовых событий по конкретным идентификаторам:

```sql
delete from problem_event_outbox
where problem_event_id in (
    '<problem_event_id_1>',
    '<problem_event_id_2>'
);

delete from audit_outbox
where payload->>'problem_event_id' in (
    '<problem_event_id_1>',
    '<problem_event_id_2>'
);
```

Не используйте широкий `LIKE` для `audit_outbox`: audit-строки являются историей и могут понадобиться для разбора. Не удаляйте `problem_event_outbox` по условию `not in (select id from problem_events)`: это может затронуть строки других тестов.

3. Восстановить масштаб всех остановленных deployment:

```powershell
kubectl -n oms scale deployment/oms3 --replicas=1
kubectl -n oms scale deployment/oms4 --replicas=1
kubectl -n oms scale deployment/oms3-problem-event-worker --replicas=1
kubectl -n oms scale deployment/oms4-problem-event-worker --replicas=1
kubectl -n oms scale deployment/oms3-problem-event-relay --replicas=1
kubectl -n oms scale deployment/oms4-problem-event-relay --replicas=1
kubectl -n oms scale deployment/oms3-audit-relay --replicas=1
kubectl -n oms scale deployment/oms4-audit-relay --replicas=1
kubectl -n oms scale deployment/audit-consumer --replicas=1
kubectl -n oms scale deployment/rabbitmq --replicas=1
```

Если в ходе проверки останавливали Kafka или OpenSearch, восстановить их:

```powershell
kubectl -n oms scale statefulset/kafka --replicas=1
kubectl -n oms scale statefulset/opensearch --replicas=1
kubectl -n oms rollout status statefulset/kafka --timeout=300s
kubectl -n oms rollout status statefulset/opensearch --timeout=600s
```

После восстановления Kafka перезапустить audit-consumer, чтобы init-контейнер проверил topic-и:

```powershell
kubectl -n oms rollout restart deployment/audit-consumer
kubectl -n oms rollout status deployment/audit-consumer --timeout=300s
```

4. Проверить, что все pod снова `Ready`:

```powershell
kubectl -n oms get pods
kubectl -n oms get deploy
```

5. Удалить созданные вручную Job по имени, например:

```powershell
kubectl -n oms delete job qa-retention-20261120180000 --ignore-not-found
```

Не удаляйте Job `opensearch-init`, `opensearch-dashboards-init` и `audit-consumer-e2e`: они относятся к стенду, а не к тестовым данным.

6. Audit-документы тестовых событий остаются в OpenSearch до ISM-политики 30 дней. Это ожидаемо; вручную удалять их не нужно. Если требуется чистая проверка, используйте отдельный префикс индекса, а не alias `oms-audit`.

## 9. Отчёт о дефектах

Для каждого дефекта указать:

- идентификатор и краткое название;
- серьёзность: `blocker`, `critical`, `major`, `minor`;
- тест-кейс и шаг;
- окружение: kind, namespace, версия образа, дата и время;
- предусловия и тестовые данные;
- шаги воспроизведения;
- ожидаемый и фактический результат;
- доказательства: скриншот, лог pod, `audit_id`, `trace_id`, `problem_event_id`, SQL-выборка;
- состояние: `new`, `in progress`, `fixed`, `verified`, `closed`.

Для дефектов audit pipeline обязательно приложить:

- `audit_id`;
- `problem_event_id`;
- `trace_id`;
- имя индекса OpenSearch;
- запись из DLQ, если применимо;
- вывод `kafka-consumer-groups.sh --describe`.

## 10. Приложение A. Команды API

Базовые переменные:

```powershell
$base3 = "http://oms.local/oms3"
$base4 = "http://oms.local/oms4"
$ops = @{ "X-Operational-Role" = "operations" }
$id = "<problem_event_id>"
```

Список:

```powershell
curl.exe -s -H "X-Operational-Role: operations" `
  "$base3/admin/problem-events?limit=50"
```

Следующая страница:

```powershell
$response = Invoke-WebRequest -Uri "$base3/admin/problem-events?limit=50" -Headers $ops
$cursor = $response.Headers['X-Next-Cursor']
Invoke-WebRequest -Uri "$base3/admin/problem-events?limit=50&cursor=$([uri]::EscapeDataString($cursor))" -Headers $ops
```

Карточка:

```powershell
curl.exe -s -H "X-Operational-Role: operations" `
  "$base3/admin/problem-events/$id"
```

Действия:

```powershell
curl.exe -s -o - -w "`nHTTP %{http_code}`n" `
  -H "X-Operational-Role: operations" `
  -H "Content-Type: application/json" `
  -X POST "$base3/admin/problem-events/$id/reprocess" `
  -d '{"comment":"QA reprocess"}'

curl.exe -s -o - -w "`nHTTP %{http_code}`n" `
  -H "X-Operational-Role: operations" `
  -H "Content-Type: application/json" `
  -X POST "$base3/admin/problem-events/$id/ignore" `
  -d '{"comment":"QA ignore"}'

curl.exe -s -o - -w "`nHTTP %{http_code}`n" `
  -H "X-Operational-Role: operations" `
  -H "Content-Type: application/json" `
  -X POST "$base3/admin/problem-events/$id/manual-review" `
  -d '{"comment":"QA manual review"}'

curl.exe -s -o - -w "`nHTTP %{http_code}`n" `
  -H "X-Operational-Role: operations" `
  -H "Content-Type: application/json" `
  -X POST "$base3/admin/problem-events/$id/dlq" `
  -d '{"comment":"QA dlq"}'
```

Для OMS4 заменить `$base3` на `$base4`.

## 11. Приложение B. SQL-проверки

Подключение:

```powershell
kubectl -n oms exec -it deployment/oms3-postgres -- psql -U oms3 -d oms3
kubectl -n oms exec -it deployment/oms4-postgres -- psql -U oms4 -d oms4
```

Состояние события:

```sql
select id, event_id, status, attempt_count, max_attempts,
       last_retry_interval, next_retry_at,
       manual_action_status, manual_action_result,
       processing_generation, processing_started_at, processing_worker_id,
       processing_lease_until, resolved_at, resolved_by, version
from problem_events
where id = '<problem_event_id>';
```

Действия:

```sql
select action, status, result, processing_generation, trace_id,
       requested_at, processing_started_at, finished_at, worker_id, comment
from problem_event_actions
where problem_event_id = '<problem_event_id>'
order by requested_at;
```

Outbox заданий:

```sql
select id, routing_key, processing_generation, published_at,
       attempts, dead, last_error
from problem_event_outbox
where problem_event_id = '<problem_event_id>'
order by created_at;
```

Audit-outbox:

```sql
select audit_id, event_type, message_key,
       payload->>'action' as action,
       payload->>'action_status' as action_status,
       payload->>'result' as result,
       payload->>'trace_id' as trace_id,
       published_at, attempts, dead, last_error
from audit_outbox
where payload->>'problem_event_id' = '<problem_event_id>'
order by created_at;
```

Неопубликованные строки:

```sql
select count(*) as problem_outbox_pending
from problem_event_outbox
where published_at is null and dead = false;

select count(*) as audit_outbox_pending
from audit_outbox
where published_at is null and dead = false;
```

Счётчики по статусам:

```sql
select status, error_code, count(*)
from problem_events
group by status, error_code
order by status, error_code;
```

## 12. Приложение C. Kafka, OpenSearch, Prometheus

### 12.1. Kafka

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-topics.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --describe --topic oms.audit.v1

kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-consumer-groups.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --describe --group platform.oms-audit
```

Чтение audit-сообщений:

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-console-consumer.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --topic oms.audit.v1 `
  --from-beginning `
  --timeout-ms 10000 `
  --property print.key=true
```

Чтение DLQ:

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-console-consumer.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --topic oms.audit.v1.dlq `
  --from-beginning `
  --timeout-ms 8000 `
  --property print.key=true
```

### 12.2. OpenSearch

```powershell
kubectl -n oms port-forward svc/opensearch 9200:9200
```

Состояние:

```powershell
curl.exe -s "http://localhost:9200/_cluster/health?pretty"
curl.exe -s "http://localhost:9200/_cat/indices/oms-audit-*?v&s=index"
curl.exe -s "http://localhost:9200/_cat/aliases/oms-audit?v"
```

Поиск по `problem_event_id`:

```powershell
curl.exe -s -X POST "http://localhost:9200/oms-audit/_search?pretty" `
  -H "Content-Type: application/json" `
  -d '{"size":20,"query":{"term":{"problem_event_id":"<problem_event_id>"}},"sort":[{"occurred_at":"asc"}]}'
```

Поиск по `audit_id`:

```powershell
curl.exe -s "http://localhost:9200/oms-audit/_doc/<audit_id>?pretty"
```

Количество и уникальность:

```powershell
curl.exe -s -X POST "http://localhost:9200/oms-audit/_search?pretty" `
  -H "Content-Type: application/json" `
  -d '{"size":0,"query":{"term":{"problem_event_id":"<problem_event_id>"}},"aggs":{"unique_audit_ids":{"cardinality":{"field":"audit_id"}}}}'
```

Mapping и шаблон:

```powershell
curl.exe -s "http://localhost:9200/_index_template/oms-audit-template?pretty"
curl.exe -s "http://localhost:9200/oms-audit-*/_mapping?pretty"
```

ISM:

```powershell
curl.exe -s "http://localhost:9200/_plugins/_ism/explain/oms-audit-*?pretty&show_policy=true"
curl.exe -s "http://localhost:9200/_plugins/_ism/policies/oms-audit-30d?pretty"
```

### 12.3. Prometheus

```powershell
kubectl -n oms port-forward svc/prometheus 9090:9090
curl.exe -s "http://localhost:9090/api/v1/rules"
```

Проверить состояния правил:

```powershell
$rules = curl.exe -s "http://localhost:9090/api/v1/rules" | ConvertFrom-Json
$rules.data.groups.rules |
  Where-Object { $_.name -like 'OmsAudit*' } |
  Select-Object name, state, health
```

### 12.4. Метрики consumer

```powershell
kubectl -n oms port-forward svc/audit-consumer 8080:8080
curl.exe -s http://localhost:8080/readyz
curl.exe -s http://localhost:8080/metrics |
  Select-String "audit_consumer_ready|audit_consumer_lag|audit_consumer_dlq_total|audit_consumer_opensearch_failures_total"
```

## 13. Известные ограничения стенда

- **Kindnet не применяет NetworkPolicy.** На этом кластере нельзя подтвердить изоляцию OMS3 и OMS4 от OpenSearch. Проверка выполняется только на CNI с поддержкой policy, например Calico или Cilium. Отсутствие runtime-блокировки на kind не является дефектом решения.
- **Dev OpenSearch `yellow`.** Кластер состоит из одного узла, 7 системных шардов имеют реплику и остаются unassigned. Индексы `oms-audit-*` при этом `green`. Это не дефект audit pipeline.
- **Kafka в dev на PVC, RabbitMQ без persistent volume.** Kafka сохраняет topic-и, сообщения и offsets consumer-групп между рестартами. RabbitMQ после остановки pod теряет очереди и сообщения. Для неразрушающих проверок используйте остановку audit relay или problem relay, а не брокера. Если topic удалён вручную, он пересоздаётся init-контейнером `kafka-topics-init` при следующем старте pod audit-consumer.
- **`OmsAuditDlqGrowing` после тестового DLQ.** Алерт использует `increase(...[5m])`, поэтому после TC-D04 он может гореть до 5 минут. Это ожидаемо.
- **Стадия `processing` быстрее polling.** Обработчик завершается за доли секунды, поэтому в карточке можно увидеть сразу `finished`. Наличие `processing` подтверждается строкой действия и audit-событием.
- **Состояние консоли в flow context.** После redeploy или restart Node-RED список и выбранная карточка теряются. Это задокументированное ограничение.
- **Production отличается от dev.** В production 6 партиций, replication factor 3, `min.insync.replicas=2`, TLS и аутентификация. Проверки production выполняются отдельно и не используют тестовые Kafka-события без согласования.
