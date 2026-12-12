# Node-RED problem events console

## Назначение

Пилот операторской консоли problem events OMS3 и OMS4 на Node-RED. Консоль показывает события постранично, открывает карточку события, выполняет Reprocess, Manual review, Ignore и DLQ с обязательным комментарием и отслеживает этапы ручного действия по данным API.

Консоль работает с контрактом 3.0.0 и не заменяет admin API и problem event workers. Она вызывает те же endpoints, что и ручные запросы к OMS, и показывает состояние, которое сервисы уже хранят.

## Что показывает

- Общий список событий OMS3 и OMS4 в порядке `first_failed_at desc, id desc`. API запрашивается страницами по 50 строк, консоль загружает все страницы при открытии и по кнопке «Обновить».
- Счетчик `Всего` показывает число загруженных событий, отдельно выводятся количества OMS3 и OMS4. Таблица по умолчанию показывает 50 строк; в селекторе `Items per page` можно выбрать `All` и увидеть все загруженные строки.
- Колонки статуса, последнего действия, ошибки, `shift_id`, `event_type`, времени первого падения, времени обновления и сервиса.
- Карточку выбранного события: ошибка и попытки, последнее ручное действие, этап обработки, история из 20 действий, payload и Kafka metadata.
- Автоматическое отслеживание Reprocess: `queued`, `processing`, `finished` или `failed` без ручного обновления.
- Ошибки API с кодом и текстом из объекта `detail`.
- Частичный отказ: события доступного сервиса остаются на странице, недоступный сервис показывается баннером.

Консоль не использует RabbitMQ, не содержит узлов `amqp-in` и `amqp-broker` и не требует импортированного RabbitMQ flow.

## Предусловия

- Node-RED 5.0.10 в Docker, установлен по `platform/docs/NODE_RED_KIND_SETUP.md`.
- Для панели нужен модуль Dashboard 2.0 `@flowfuse/node-red-dashboard@1.36.0`; команда установки ниже.
- Контейнер Node-RED подключен к сети kind и видит NodePort Gateway на IP узла kind, порт `30080`.
- OMS3 и OMS4 работают с контрактом 3.0.0, problem event workers запущены.
- Известны базовый URL Gateway и способ авторизации: Bearer JWT оператора на стенде, `X-Operational-Role: operations` только в локальном режиме `local_header`.

RabbitMQ broker, RabbitMQ credentials и RabbitMQ flow для консоли не нужны. Файл `platform/k8s/node_red/Node-RED_flow_RabbitMQ_OMS.json` остается отдельным демо и в предусловия консоли не входит.

Порядок применения: сначала `platform/docs/NODE_RED_KIND_SETUP.md` (разделы 1-11), затем этот документ.

Установка модуля:

```powershell
docker exec mynodered npm install --prefix /data @flowfuse/node-red-dashboard@1.36.0
docker restart mynodered
```

Проверка:

```powershell
docker exec mynodered npm ls --prefix /data @flowfuse/node-red-dashboard
```

ожидаемо:

```
node-red-project@0.0.1 /data
`-- @flowfuse/node-red-dashboard@1.36.0
```

## Импорт flow

1. Открыть Node-RED UI `http://localhost:1880`.
2. Menu → Import.
3. Выбрать `platform/k8s/node_red/Node-RED_dashboard_problem_events.json`.
4. Нажать Import. Если flow уже импортирован, выбрать Replace.
5. Нажать Deploy.

Файл содержит массив узлов и предназначен для импорта через UI. Admin API `POST /flows` с заголовком `Node-RED-API-Version: v2` принимает объект `{flows: [...], rev}`; массив узлов без обертки этот endpoint не принимает.

## Адрес консоли

```text
http://localhost:1880/ops/problem-events
```

`ui-base` использует путь `/ops`, страница — `/problem-events`.

## Иконка вкладки

Dashboard 2.0 отдает собственный favicon из `dist/index.html`: data URI с логотипом FlowFuse. Настройки favicon в `ui-base` нет, поэтому иконка задается в клиентском коде узла `ui-template` «Page toolbar».

В `mounted()` шаблон удаляет все `link[rel~="icon"]`, которые успел добавить Dashboard, и вставляет один `link rel="icon"` с inline SVG data URI. Отдельный файл, `httpStatic` и правка `node_modules` не нужны: настройка сохраняется после redeploy и после обновления Dashboard.

Иконка — синий квадрат с белым треугольником предупреждения, цвет `#0d74ce` совпадает с `primary` темы. Чтобы заменить иконку, отредактируйте SVG-строку в `mounted()` узла «Page toolbar», нажмите Deploy и перезагрузите вкладку. Браузер кеширует favicon: если иконка не обновилась, откройте страницу в новой вкладке или сделайте hard refresh.

## Контракт 3.0.0

### Источники данных

Список запрашивается отдельно у каждого сервиса:

```text
GET http://172.18.0.2:30080/v1/reports/problem-events?limit=50
GET http://172.18.0.2:30080/v1/notifications/problem-events?limit=50
```

Следующая страница:

```text
GET /v1/reports/problem-events?limit=50&cursor=<url-encoded-value>
GET /v1/notifications/problem-events?limit=50&cursor=<url-encoded-value>
```

Карточка и действия используют сервис, которому принадлежит событие:

```text
GET  /v1/reports/problem-events/{id}
GET  /v1/notifications/problem-events/{id}
POST /v1/reports/problem-events/{id}/reprocess
POST /v1/reports/problem-events/{id}/manual-review
POST /v1/reports/problem-events/{id}/ignore
POST /v1/reports/problem-events/{id}/dlq
```

Для всех запросов передаются заголовки:

```text
Host: ops.oms.test
Authorization: Bearer <access_token>
Accept: application/json
```

`X-Operational-Role: operations` добавляется вместо `Authorization` только при `OPS_AUTH_MODE=local_header` и `APP_ENV=local`.

Для действий добавляется `Content-Type: application/json`.

### Поля

Список возвращает массив `ProblemEventSummary`. Консоль использует:

| Группа          | Поля                                                                                                                                                                                                                    |
| --------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Идентификация   | `id`, `event_id`, `event_type`, `producer`                                                                                                                                                                              |
| Смена           | `shift_id`                                                                                                                                                                                                              |
| Ошибка          | `error_type`, `error_code`                                                                                                                                                                                              |
| Статус          | `status`, `attempt_count`, `max_attempts`, `first_failed_at`, `last_failed_at`, `next_retry_at`, `consumer_service`                                                                                                     |
| Версии          | `updated_at`                                                                                                                                                                                                            |
| Ручное действие | `last_manual_action`, `last_manual_action_by`, `last_manual_action_at`, `last_manual_comment`, `manual_action_status`, `manual_action_result`, `manual_action_stalled`, `processing_started_at`, `processing_worker_id` |

Карточка возвращает `ProblemEvent` и дополняет summary полями:

- `payload` — исходное Kafka-событие, объект или строка;
- `manual_actions` — последние 20 записей `ProblemEventAction` в порядке `requested_at desc`.

Правила:

- список не содержит `payload` и `manual_actions`, консоль не запрашивает их для таблицы;
- ответ на действие содержит `ProblemEventSummary`, поэтому после действия карточка перечитывается отдельным запросом;
- `consumer_service` используется как отображаемое имя сервиса (`OMS3` или `OMS4`);
- внутреннее поле строки `_service` содержит `oms3` или `oms4` и используется только в URL;
- отсутствующее необязательное поле показывается как `-`;
- payload и текст комментария не пишутся в лог Node-RED.

## Загрузка списка

### Запрос страниц

- `limit=50` передается всегда, включая первую страницу.
- `offset` не используется.
- Курсор берется из заголовка `X-Next-Cursor`. Node-RED приводит имена заголовков к нижнему регистру, поэтому читается `msg.headers['x-next-cursor']`.
- Значение курсора не разбирается и не конструируется. Оно передается в `msg.url` через `encodeURIComponent`.
- Если заголовок отсутствует или пуст, у сервиса больше нет страниц.
- Ответ должен быть массивом. Объект или строка вместо массива считаются ошибкой контракта.
- Пустой массив со статусом 200 означает, что у сервиса нет событий по текущему запросу.
- Текст курсора не пишется в лог и не показывается в интерфейсе.
- Консоль продолжает запрашивать страницы, пока оба сервиса не вернут пустой `X-Next-Cursor`. Защитный предел — `MAX_ROWS = 10000` строк на весь список.

### Объединение OMS3 и OMS4

Единого кросс-сервисного endpoint нет, поэтому консоль выполняет k-way merge двух отсортированных потоков. Компаратор совпадает с сортировкой API:

```js
const isNewer = (a, b) => {
  const ta = Date.parse(a.first_failed_at) || 0;
  const tb = Date.parse(b.first_failed_at) || 0;
  if (ta !== tb) return ta > tb;
  return String(a.id) > String(b.id);
};
```

Состояние сервиса:

```js
{
  service: 'oms3',
  buffer: [],       // строки ProblemEventSummary текущей страницы
  cursor: null,     // X-Next-Cursor последнего ответа
  exhausted: false, // сервис вернул пустую страницу или курсор отсутствует
  pending: false,   // запрос страницы уже выполняется
  error: null       // последняя ошибка запроса
}
```

Сборка списка:

1. Скопировать буферы и курсоры в рабочий объект.
2. Для каждого сервиса, у которого буфер пуст и `exhausted=false` и нет запроса в полете, запросить страницу с `limit=50` и текущим курсором.
3. Добавить строки в буфер и сохранить новый курсор. Пустой массив или отсутствие курсора устанавливает `exhausted=true`.
4. Выбрать из голов буферов более новую строку по компаратору, добавить в накопленный список и удалить из буфера.
5. Сохранить накопленный список в `page_state.rows` перед следующей страницей, чтобы уже загруженные строки не терялись между запросами.
6. Повторять шаги 2–5, пока оба сервиса не станут `exhausted` или не будет достигнут `MAX_ROWS`.
7. Пока хотя бы один запрос в полете, сборка ждет ответа и не запускает повторный запрос к тому же сервису.
8. При ошибке запроса проблемный сервис исключается из дальнейшей загрузки. Уже накопленные строки и оставшиеся страницы здорового сервиса сохраняются, список помечается неполным.

Правила:

- буфер каждого сервиса хранит не больше 50 строк;
- строки внутри ответа не сортируются повторно: порядок уже задан API;
- дубликаты удаляются по ключу `service + ':' + id`;
- курсоры двух сервисов независимы;
- одновременно выполняется не больше одного запроса на сервис, поле `pending` блокирует дубли;
- новые события, вставленные между запросами, не появляются до нажатия «Обновить».

### Загрузка и обновление

Состояние загрузки:

```js
{
  number: 1,
  rows: [],
  buffers: { oms3: [], oms4: [] },
  cursors: { oms3: null, oms4: null },
  exhausted: { oms3: false, oms4: false },
  pending: { oms3: false, oms4: false },
  errors: { oms3: null, oms4: null },
  incomplete: false,
  banner: null,
  retry_mode: null
}
```

Правила:

- при открытии страницы и по кнопке «Обновить» консоль загружает все страницы обоих сервисов;
- «Обновить» очищает курсоры и накопленный список и начинает загрузку заново; во время загрузки кнопка заблокирована;
- серверных кнопок «Вперед», «Назад» и подписи `Страница N` нет;
- постраничный просмотр выполняет `ui-table` на клиенте: по умолчанию 50 строк, в футере доступны 10, 25, 50, 100 и `All`;
- `All` показывает все загруженные строки, счетчик `Всего` показывает их полное число;
- переход между страницами таблицы не делает сетевых запросов;
- при ошибке сборки список и баннер сохраняются, «Повторить» перезагружает список с начала;
- переход не сбрасывает выбранное событие и карточку; строка выбранного события обновляется, если она есть в списке;
- состояние списка хранится в flow context и теряется после redeploy или restart Node-RED.

Пример подписи:

```text
Всего: 163 · OMS3: 88 · OMS4: 75
```

### Частичный отказ

- Ошибка одного сервиса не скрывает события второго.
- Частичный список помечается как неполный и сопровождается баннером.
- «Повторить» сбрасывает курсоры обоих сервисов и загружает весь список заново. Восстановленный сервис может содержать события новее уже показанных, поэтому дополнение старого списка нарушило бы порядок.
- После успешного повтора список достраивается до исчерпания обоих сервисов.
- Ошибки хранятся отдельно по сервисам в `page_state.errors`.
- Баннер закрывается вручную или после успешного повтора.

### Сброс курсора

Ошибка `422 invalid_cursor` означает, что сохраненный курсор поврежден или несовместим с текущей версией API. Консоль:

1. Сбрасывает пагинацию обоих сервисов.
2. Очищает накопленный список.
3. Загружает список с начала.
4. Показывает баннер `Курсор сброшен, показана первая страница (invalid_cursor)`.

Сброс обоих сервисов обязателен: первая страница одного сервиса смешалась бы с серединой потока второго и нарушила порядок merge. Другие ошибки списка курсор не сбрасывают.

## Таблица

Параметры `ui-table`:

| Параметр        | Значение                                                                     |
| --------------- | ---------------------------------------------------------------------------- |
| `maxrows`       | 50 (размер страницы по умолчанию; в футере доступны 10, 25, 50, 100 и `All`) |
| `showSearch`    | false                                                                        |
| `selectionType` | click                                                                        |
| `deselect`      | true                                                                         |
| `passthru`      | false                                                                        |

Таблица получает весь загруженный список. `maxrows` задает только стартовый размер страницы; выбор `All` показывает все строки без дополнительных запросов.

Колонки:

| Ключ                      | Заголовок      | Ширина | Содержимое                              |
| ------------------------- | -------------- | ------ | --------------------------------------- |
| `status`                  | Статус         | 130    | `status` без перевода                   |
| `action_display`          | Действие       | 190    | последнее действие и статус действия    |
| `error_display`           | Ошибка         | 240    | `error_type` и `error_code` через ` / ` |
| `shift_id`                | Shift ID       | 180    | `shift_id` или `-`                      |
| `event_type`              | Event type     | 220    | `event_type` или `-`                    |
| `first_failed_at_display` | Первое падение | 190    | `first_failed_at` в `OPS_TIMEZONE`      |
| `updated_at_display`      | Обновлено      | 190    | `updated_at` в `OPS_TIMEZONE`           |
| `service`                 | Сервис         | 80     | `OMS3` или `OMS4`                       |

Формирование `action_display`:

| Условие                            | Значение                 |
| ---------------------------------- | ------------------------ |
| `manual_action_stalled=true`       | `<действие> · зависло`   |
| `manual_action_status` отсутствует | `-`                      |
| `manual_action_status=queued`      | `<действие> · в очереди` |
| `manual_action_status=processing`  | `<действие> · в работе`  |
| `manual_action_status=finished`    | `<действие> · завершено` |
| `manual_action_status=failed`      | `<действие> · ошибка`    |

Признак `manual_action_stalled` проверяется первым и заменяет статус действия на `зависло`. Если `last_manual_action` отсутствует, но `manual_action_status` заполнен, показывается только статус.

Правила:

- встроенный поиск отключен: он фильтрует только загруженную страницу;
- серверных фильтров по статусу, типу ошибки и сервису нет;
- даты в 24-часовом формате, timezone из `OPS_TIMEZONE`, по умолчанию `Europe/Moscow`;
- пустая строка и `null` показываются как `-`;
- `error_message` в таблицу не выводится;
- цветовые chips используются в карточке, таблица остается текстовой.

## Карточка события

| Блок            | Поля                                                                                                                                                                                                                    |
| --------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Заголовок       | `event_type`, `status`, `consumer_service`, `id`                                                                                                                                                                        |
| Ошибка          | `error_type`, `error_code`, `error_message`, `attempt_count`, `max_attempts`, `first_failed_at`, `last_failed_at`, `next_retry_at`                                                                                      |
| Ручное действие | `last_manual_action`, `last_manual_action_by`, `last_manual_action_at`, `last_manual_comment`, `manual_action_status`, `manual_action_result`, `manual_action_stalled`, `processing_started_at`, `processing_worker_id` |
| История         | `manual_actions`, не больше 20 записей                                                                                                                                                                                  |
| Payload         | `payload`                                                                                                                                                                                                               |
| Kafka           | `source_topic`, `source_partition`, `source_offset`, `kafka_key`, `correlation_id`, `producer`, `schema_version`                                                                                                        |

Правила:

- статус события показывается chip с цветом: `pending` и `manual_review` желтый, `retry_scheduled` и `retrying` синий, `resolved` зеленый, `dlq` красный, `ignored` серый;
- `manual_action_status` показывается отдельным chip: `queued` синий, `processing` оранжевый, `finished` зеленый, `failed` красный;
- при `manual_action_stalled=true` показывается красный alert `Действие не подтверждено воркером` с временем последнего действия;
- автор действия берется из `manual_actions[0].actor_name`, затем из `manual_actions[0].actor_id`, затем из `last_manual_action_by`; при отсутствии всех источников показывается `-`;
- история показывает `requested_at`, `action`, `actor`, `status`, `result`, `processing_started_at`, `finished_at`, `comment` в порядке `requested_at desc`;
- комментарий длиннее 120 символов обрезается с многоточием, полный текст доступен во всплывающей подсказке;
- пустой `manual_actions` показывает `Действий не было`;
- отсутствующий `payload` показывает `Payload отсутствует`;
- HTML из комментария и payload не вставляется через `v-html`, Vue экранирует текст.

### Payload

- Payload раскрывается по нажатию, по умолчанию свернут.
- Объект форматируется `JSON.stringify(value, null, 2)`.
- Строка выводится как текст; если строка содержит JSON-объект, выполняется попытка разобрать и отформатировать его.
- Если сериализованный payload больше 262144 символов, полный текст не рендерится. Показывается сообщение `Payload слишком большой: <N> символов (лимит 262144)` и кнопка `Скачать JSON`.
- Молчаливое обрезание payload запрещено.
- Кнопка скачивания формирует `Blob` с `application/json` и именем `<event_id>.json`.

## Действия

Кнопки: `Reprocess`, `Manual review`, `Ignore`, `DLQ`.

| Действие      | Метод и путь                                    |
| ------------- | ----------------------------------------------- |
| Reprocess     | `POST /admin/problem-events/{id}/reprocess`     |
| Manual review | `POST /admin/problem-events/{id}/manual-review` |
| Ignore        | `POST /admin/problem-events/{id}/ignore`        |
| DLQ           | `POST /admin/problem-events/{id}/dlq`           |

Путь вызывается с доменным префиксом из `_service`: `/v1` для OMS3 или `/v1/notifications` для OMS4.

Доступность кнопок:

- кнопки недоступны, когда карточка не загружена;
- кнопки недоступны, когда запрос действия уже выполняется;
- кнопки недоступны, когда `manual_action_status` равен `queued` или `processing` и `manual_action_stalled=false`;
- при `manual_action_stalled=true` кнопки доступны, решение принимает сервер;
- для остальных статусов кнопки доступны, сервер возвращает 409, если действие запрещено;
- локальная копия матрицы статусов не используется, источник истины — сервер.

Порядок действия:

1. Оператор нажимает кнопку. Открывается панель подтверждения с событием, сервисом и названием действия.
2. Оператор вводит комментарий. Поле обрезает пробелы по краям и показывает счетчик `N / 1000`.
3. Пустой комментарий показывает ошибку `Введите комментарий`, длина больше 1000 показывает `Не больше 1000 символов`.
4. Кнопка подтверждения блокируется на время запроса, все кнопки действий блокируются до ответа.
5. Запрос:

```http
POST /v1/reports/problem-events/{id}/reprocess HTTP/1.1
Host: ops.oms.test
X-Operational-Role: operations
Content-Type: application/json
Accept: application/json

{"comment": "Первопричина устранена, запустить повторную обработку."}
```

6. Успешный ответ 200 содержит `ProblemEventSummary`. Панель закрывается, показывается сообщение об успехе.
7. Summary применяется к карточке и строке таблицы, затем карточка перечитывается через `GET /admin/problem-events/{id}`.
8. Для Reprocess запускается polling по разделу ниже. Для Ignore, Manual review и DLQ дополнительный polling не запускается.
9. Ошибка 422 по комментарию остается в панели и показывает текст.
10. Ошибка 409 закрывает панель, показывает баннер с кодом и текстом, перечитывает карточку и обновляет строку.
11. Ошибка 503 и сетевая ошибка оставляют панель открытой и разрешают повторную отправку.
12. Ошибка 403 закрывает панель, показывает баннер и блокирует действия до успешного обновления карточки.
13. Ошибка 404 закрывает панель, показывает `Событие не найдено`, удаляет строку из текущей страницы и блокирует действия.

Сообщения об успехе:

| Действие      | Текст                                                            |
| ------------- | ---------------------------------------------------------------- |
| Reprocess     | `Reprocess поставлен в очередь. Статус обновится автоматически.` |
| Ignore        | `Событие переведено в ignored.`                                  |
| Manual review | `Событие переведено в manual_review.`                            |
| DLQ           | `Событие переведено в dlq.`                                      |

## Polling статуса reprocess

Polling заменяет задержку 3 секунды. Узла `ops-delay-refresh` в flow нет, список после действия не перезагружается.

Правила:

- первый запрос карточки выполняется сразу после успешного ответа на действие;
- первые 60 секунд опрос идет каждые 2 секунды;
- после 60 секунд опрос идет каждые 10 секунд до 360 секунд от начала;
- после трех ошибок подряд интервал становится 10 секунд, даже внутри первых 60 секунд;
- опрос останавливается, когда `manual_action_status` равен `finished` или `failed`;
- опрос останавливается, когда `manual_action_stalled=true`;
- опрос останавливается при выборе другого события, нажатии «Обновить» или истечении 360 секунд;
- при остановке по таймауту показывается предупреждение `Обработка не подтверждена, обновите карточку` и кнопка `Обновить`;
- каждый ответ обновляет карточку и строку текущей страницы, если событие на ней есть;
- полный список не перезагружается;
- во время опроса показывается `Обработка: в очереди` или `Обработка: в работе` и прошедшее время;
- при сетевой ошибке опрос продолжается и показывается `Нет связи с сервисом`;
- при 404 опрос останавливается, событие удаляется из текущей страницы и буферов, карточка показывает `Событие не найдено`;
- при 403 опрос останавливается, показывается баннер `Нет роли operations` и текст `detail`;
- таймер хранится в flow context в поле `action_poll_timer`, время старта — в `action_poll_started_at`;
- перед запуском нового таймера старый очищается;
- таймер создается в function node, не в `ui-template`.

## Ошибки

### Разбор detail

Формат ошибки API:

```json
{"detail": {"code": "problem_event_not_reprocessable", "message": "Problem event cannot be reprocessed from status dlq"}}
```

Правила:

- `detail` строка — показывается она;
- `detail` объект — показывается `detail.message`, затем `detail.code` в скобках;
- `detail` массив — сообщения элементов через точку с запятой;
- `detail` отсутствует — показывается `HTTP <statusCode>`;
- `[object Object]`, стек вызовов и тело ответа целиком не выводятся;
- код ошибки показывается моноширинным текстом, текст ошибки обычным.

### Ситуации

| Ситуация                                       | Поведение                                                                                                       |
| ---------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| OMS3 или OMS4 недоступен при загрузке          | показать события доступного сервиса, баннер с именем сервиса и кнопку `Повторить`, пометить список как неполный |
| OMS3 или OMS4 недоступен на следующей странице | сохранить уже загруженные строки, показать баннер и `Повторить`; повтор перезагружает список с начала           |
| `422 invalid_cursor`                           | сбросить пагинацию обоих сервисов, очистить список, загрузить его заново, показать баннер                       |
| `403`                                          | баннер `Нет роли operations` и текст `detail`, действия заблокированы                                           |
| `404` карточки                                 | карточка `Событие не найдено`, действия заблокированы, строка удалена                                           |
| `409` действия                                 | баннер с кодом и текстом, карточка и строка перечитываются                                                      |
| `422` комментария                              | ошибка в панели, панель остается открытой                                                                       |
| `503 store_unavailable`                        | баннер `Хранилище недоступно`, панель действия остается открытой                                                |
| `500`                                          | баннер `Внутренняя ошибка сервиса`, данные карточки не очищаются                                                |
| сетевая ошибка                                 | баннер `Нет связи с сервисом`, кнопка `Повторить`                                                               |

Ошибка списка показывается как `<сервис>: HTTP <код>`. Ошибка карточки и действия показывает текст и код из `detail`; для 403 показывается `Нет роли operations`.

## Настройки

| Настройка                 | По умолчанию              | Назначение                              |
| ------------------------- | ------------------------- | --------------------------------------- |
| `OMS_BASE_URL`            | `http://172.18.0.2:30080` | базовый URL Gateway                     |
| `OMS_INGRESS_HOST`        | `ops.oms.test`            | заголовок `Host` для Ops API            |
| `OPS_AUTH_MODE`           | `oms1_jwt` в Dev/Kind     | `local_header` разрешён только локально |
| `OMS_ACCESS_TOKEN`        | не задан                  | Bearer JWT для ops API при `oms1_jwt`    |
| `OPS_TIMEZONE`            | `Europe/Moscow`           | timezone дат                            |
| `OPS_POLL_FAST_MS`        | 2000                      | интервал опроса в первые 60 секунд      |
| `OPS_POLL_SLOW_MS`        | 10000                     | интервал опроса после 60 секунд         |
| `OPS_POLL_FAST_WINDOW_MS` | 60000                     | длительность быстрого опроса            |
| `OPS_POLL_TIMEOUT_MS`     | 360000                    | общий таймаут опроса                    |

Значения читаются из переменных окружения контейнера. Если переменная не задана, используется значение по умолчанию из function nodes.

`OMS_BASE_URL` должен содержать NodePort Gateway (`30080`), а не порт 80. После перехода на Gateway kind публикует вход через NodePort, и внутри сети `kind` адрес `http://<node-ip>` без порта отвечает `Connection refused`. При пересоздании кластера IP узла меняется.

Контейнер создается по `platform/docs/NODE_RED_KIND_SETUP.md`, раздел 1. Если нужен явный адрес, добавьте `-e OMS_BASE_URL=http://<node-ip>:30080` к команде `docker run` из этого раздела. Для уже созданного контейнера альтернатива - добавить в `/data/settings.js`:

```js
env: { OMS_BASE_URL: "http://172.18.0.2:30080" },
```

Запрос страницы использует `FETCH_LIMIT = 50`, защитный предел списка — `MAX_ROWS = 10000`. Обе константы заданы во function nodes и в настройки не выносятся.

## Ограничения

- Консоль — пилот. Отдельной аутентификации нет: доступ к Node-RED уже дает право выполнять действия, роль всегда `operations`.
- Поддерживаются только OMS3 и OMS4. Для нового сервиса нужно добавить его в список сервисов и в merge.
- Нет серверных фильтров, поиска, CSV-экспорта, массовых действий и автообновления списка.
- Список обновляется только кнопкой «Обновить». После действия обновляются карточка и одна строка.
- Состояние списка и polling хранятся в flow context и теряются после redeploy или restart Node-RED.
- Список загружается целиком при открытии и обновлении. При росте числа событий время загрузки и объем сообщения растут; защитный предел — 10000 строк.
- Постраничный просмотр таблицы выполняется на клиенте; серверной пагинации в интерфейсе нет.
- Консоль не показывает audit-события. Источник этапов действия — `manual_action_status`, `processing_started_at` и `manual_action_result`.
- Обработка Reprocess зависит от problem event worker и relay. Консоль принимает действие через HTTP API и без RabbitMQ, но доставка сообщения воркеру требует работающего relay и broker.
- Dashboard 2.0 не входит в export flow. Модуль устанавливается отдельно на каждом экземпляре Node-RED.
- `Node-RED_flow_RabbitMQ_OMS.json` остается демо и не связан с консолью.

## Проверка на стенде

Проверить API из контейнера Node-RED:

```powershell
docker exec mynodered wget -S -qO- --header="Host: ops.oms.test" --header="X-Operational-Role: operations" "http://172.18.0.2:30080/v1/reports/problem-events?limit=1"
docker exec mynodered wget -qO- --header="Host: ops.oms.test" --header="X-Operational-Role: operations" "http://172.18.0.2:30080/v1/notifications/problem-events?limit=1"
```

В выводе `wget -S` найти `X-Next-Cursor` и запросить следующую страницу:

```powershell
docker exec mynodered wget -qO- --header="Host: ops.oms.test" --header="X-Operational-Role: operations" "http://172.18.0.2:30080/v1/reports/problem-events?limit=1&cursor=<value>"
```

Проверить, что deployed flow не содержит RabbitMQ узлов:

```powershell
$flows = (Invoke-RestMethod -Uri http://localhost:1880/flows -Headers @{'Node-RED-API-Version'='v2'}).flows
$flows | Where-Object { $_.type -like 'amqp*' }
$flows | Where-Object { $_.id -eq 'ops-delay-refresh' }
```

Обе команды не должны ничего вернуть.

Проверка списка:

1. Открыть `http://localhost:1880/ops/problem-events`.
2. Убедиться, что во вкладке браузера видна синяя иконка с треугольником, а не логотип FlowFuse.
3. Убедиться, что подпись показывает `Всего: <N>` и счетчики OMS3 и OMS4 соответствуют загруженным строкам.
4. Проверить, что таблица по умолчанию показывает 50 строк, а футер сообщает `<N>` общее количество.
5. Выбрать `Items per page: All` и убедиться, что отображаются все `<N>` строк без повторов и в том же порядке.
6. Нажать «Обновить», проверить повторную загрузку всего списка и появление новых событий.
7. Сверить `Всего` с числом строк, полученных обходом всех страниц API по `X-Next-Cursor`.
8. Проверить пустой список: показывается `Событий нет`, счетчик равен 0, ошибки нет.

Проверка частичного отказа:

```powershell
kubectl -n oms scale deployment/oms4 --replicas=0
kubectl -n oms scale deployment/oms3 --replicas=0
```

1. Остановить OMS4. Открыть страницу: видны события OMS3, баннер `OMS4: HTTP 503`, список помечен как неполный.
2. Запустить OMS4, нажать «Повторить». Обе службы перезагружаются, повторов нет.
3. Остановить OMS3. Открыть страницу: видны события OMS4, баннер `OMS3: HTTP 503`.

Проверка карточки и действий:

1. Открыть событие с payload. Payload свернут, раскрывается по нажатию.
2. Создать событие с payload больше 262144 символов, проверить сообщение о размере и скачивание.
3. Выполнить Reprocess с комментарием. Проверить, что карточка проходит `queued`, `processing`, `finished` или `failed` без ручного обновления.
4. Проверить, что после действия не было запросов списка, а строка обновилась на месте.
5. Выполнить Reprocess для события в `dlq`, проверить 409 с кодом `problem_event_not_reprocessable` и текстом.
6. Проверить пустой комментарий, строку из пробелов, 1000 и 1001 символ.
7. Проверить двойной клик по «Подтвердить»: создается один POST.

## Создание тестовых событий

Problem events создают OMS3 и OMS4: оба читают topic `operations.shift.status_changed` разными consumer group. OMS5 только публикует событие. Один Kafka payload создает две строки в таблице: `oms3` и `oms4`.

| Сценарий    | Изменение payload                  | `error_type` | `error_code`                 | Итоговый статус   |
| ----------- | ---------------------------------- | ------------ | ---------------------------- | ----------------- |
| `business`  | `external_store_id = "missing"`    | `business`   | `store_not_found`            | `pending`         |
| `contract`  | `schema_version = 999`             | `contract`   | `unsupported_schema_version` | `dlq`             |
| `technical` | `reason = "force_technical_error"` | `technical`  | `temporary_dependency_error` | `retry_scheduled` |

Команды выполняются из PowerShell на хосте, где доступен `kubectl` и текущий context указывает на kind-кластер:

```powershell
kubectl config use-context kind-oms-cluster
kubectl get pods -n oms | Select-String 'kafka|oms3|oms4'
```

Функция отправляет событие в Kafka и печатает `event_id` и `shift_id`:

```powershell
function Send-DemoShiftEvent {
    param(
        [Parameter(Mandatory)]
        [ValidateSet('business', 'contract', 'technical')]
        [string]$Kind
    )

    $event = [ordered]@{
        event_id = [guid]::NewGuid().ToString()
        event_type = 'operations.shift.status_changed'
        schema_version = 1
        occurred_at = (Get-Date).ToUniversalTime().ToString('o')
        correlation_id = [guid]::NewGuid().ToString()
        producer = 'OMS5'
        shift_id = [guid]::NewGuid().ToString()
        previous_status = 'A20_SOURCING'
        new_status = 'A30_CHOICE'
        reason = 'performer_assigned'
    }

    switch ($Kind) {
        'business' { $event.external_store_id = 'missing' }
        'contract' { $event.schema_version = 999 }
        'technical' { $event.reason = 'force_technical_error' }
    }

    $payload = $event | ConvertTo-Json -Compress
    $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($payload))

    kubectl exec -n oms statefulset/kafka -- sh -c "echo $b64 | base64 -d | /opt/kafka/bin/kafka-console-producer.sh --bootstrap-server kafka.oms.svc.cluster.local:9092 --topic operations.shift.status_changed"

    Write-Host "[$Kind] event_id=$($event.event_id) shift_id=$($event.shift_id)"
}
```

Создать события:

```powershell
Send-DemoShiftEvent business
Send-DemoShiftEvent contract
Send-DemoShiftEvent technical
```

Для проверки пагинации на трех страницах нужно не меньше 120 событий:

```powershell
1..60 | ForEach-Object { Send-DemoShiftEvent business }
```

Каждый вызов создает по одной записи в OMS3 и OMS4. Технический сценарий создает сообщение в `problem-events.retry.5m`; через 5 минут worker повторит обработку, поэтому статус `retry_scheduled` может измениться.

### Postman: Публикация через AKHQ API

Postman не умеет публиковать в Kafka напрямую. На стенде развернут AKHQ, у которого есть HTTP API для записи в topic.

Готовая коллекция: `platform/docs/qa/postman_problem_event_demo_collection.json`. Импортировать её нужно отдельно от основной OMS collection.

Запрос:

| Поле   | Значение                                                                          |
| ------ | --------------------------------------------------------------------------------- |
| Method | `POST`                                                                            |
| URL    | `http://kafka.oms.local/api/oms-kafka/topic/operations.shift.status_changed/data` |
| Header | `Content-Type: application/json`                                                  |
| Body   | raw, `{{body_json}}`                                                              |

URL рассчитан на запуск Postman на хосте, где `kafka.oms.local` указывает на Gateway. Если Postman запускается внутри сети kind, использовать `http://172.18.0.2:30080/api/oms-kafka/topic/operations.shift.status_changed/data` и заголовок `Host: kafka.oms.local`.

Pre-request script:

```js
const kind = pm.variables.get('event_kind') || 'contract';

const event = {
    event_id: pm.variables.replaceIn('{{$guid}}'),
    event_type: 'operations.shift.status_changed',
    schema_version: 1,
    occurred_at: new Date().toISOString(),
    correlation_id: pm.variables.replaceIn('{{$guid}}'),
    producer: 'OMS5',
    shift_id: pm.variables.replaceIn('{{$guid}}'),
    previous_status: 'A20_SOURCING',
    new_status: 'A30_CHOICE',
    reason: 'postman_demo'
};

if (kind === 'business') {
    event.external_store_id = 'missing';
} else if (kind === 'contract') {
    event.schema_version = 999;
} else if (kind === 'technical') {
    event.reason = 'force_technical_error';
}

const body = {
    value: JSON.stringify(event),
    key: event.shift_id,
    partition: null,
    timestamp: null,
    headers: [],
    keySchema: null,
    valueSchema: null,
    multiMessage: false,
    keyValueSeparator: null
};

pm.variables.set('body_json', JSON.stringify(body));
pm.variables.set('demo_event_id', event.event_id);
pm.variables.set('demo_shift_id', event.shift_id);
```

Сценарий выбирается переменной `event_kind`: `business`, `contract` или `technical`. Для проверки ответа можно добавить в Tests:

```js
pm.test('event published', () => pm.response.to.have.status(200));
```

Поле `headers` обязательно, даже если заголовков нет. Без него AKHQ возвращает `500` с ошибкой `Required argument [List headers] not specified`.

После отправки OMS3 и OMS4 создадут по одному problem event. API AKHQ экспериментальный и подходит для тестового стенда, а не для production-интеграции.

## Troubleshooting

| Симптом                                                                                         | Причина                                                             | Решение                                                                                   |
| ----------------------------------------------------------------------------------------------- | ------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| После импорта: `Рабочая область содержит неизвестные типы узлов: ui-base, ui-theme, ui-page...` | Не установлен модуль `@flowfuse/node-red-dashboard`                 | Установить модуль, перезапустить Node-RED, нажать Deploy                                  |
| Таблица пустая, показано `Событий нет`                                                          | В OMS3 и OMS4 нет problem events                                    | Проверить stores и API сервисов                                                           |
| Баннер `OMS3: HTTP 503` или `OMS4: HTTP 503`                                                    | Сервис или Gateway недоступен                                       | Проверить pod, service и HTTPRoute, затем нажать `Повторить`                              |
| Счетчик `Всего` меньше ожидаемого                                                               | Загрузка списка прервалась ошибкой сервиса или достигнут `MAX_ROWS` | Смотреть баннер; при ошибке нажать `Повторить`, иначе проверить число событий в stores    |
| Баннер `Курсор сброшен, показана первая страница (invalid_cursor)`                              | Сохраненный курсор устарел или поврежден                            | Продолжить работу с начала списка; при повторении нажать «Обновить»                       |
| Баннер `Нет роли operations`                                                                    | Не передан или неверен `X-Operational-Role`                         | Проверить заголовок в узлах `Build list requests`, `Select event`, `Build action request` |
| Действие возвращает 404                                                                         | Событие принадлежит другому сервису или удалено                     | Выбрать строку заново, проверить колонку «Сервис»                                         |
| Действие возвращает 409                                                                         | Сервер запретил действие из текущего статуса                        | Прочитать код и текст баннера, обновить карточку                                          |
| Действие возвращает 422                                                                         | Пустой комментарий или больше 1000 символов                         | Исправить комментарий и повторить                                                         |
| Действие возвращает 503                                                                         | Хранилище сервиса недоступно                                        | Панель остается открытой; повторить после восстановления                                  |
| Карточка показывает `Событие не найдено`                                                        | Событие удалено или недоступно в сервисе                            | Строка удалена из страницы; выбрать другое событие                                        |
| Reprocess долго остается `queued`                                                               | Worker, relay или RabbitMQ не обрабатывают сообщение                | Проверить worker и relay; консоль от RabbitMQ не зависит                                  |
| Предупреждение `Обработка не подтверждена, обновите карточку`                                   | Истекли 360 секунд polling                                          | Нажать `Обновить` в предупреждении или «Обновить» на панели                               |
| Payload не отображается                                                                         | Payload больше 262144 символов                                      | Использовать `Скачать JSON`                                                               |
| Страница `/ops/problem-events` не открывается                                                   | Неверный путь `ui-base` или страницы                                | Проверить `/ops` и `/problem-events` в узлах dashboard                                    |
| Список после redeploy пуст                                                                      | Redeploy или restart Node-RED очистил flow context                  | Ожидаемо: страница загружает список заново при открытии                                   |

Лог Node-RED:

```powershell
docker logs mynodered --tail 100
```

Логи содержат `event_id`, `service`, `action`, `status`, длину курсора и код ошибки. Комментарий и payload в лог не попадают.
