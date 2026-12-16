# Архитектура каналов доставки уведомлений и офферов

## 1. Назначение

Документ описывает архитектуру подсистемы доставки офферов исполнителю по каналам связи и управление этими каналами. Подсистема принадлежит OMS4 и расширяет существующий notification service: шаблоны, журнал доставок, SMTP-воркер и RabbitMQ-очереди. OMS5 остаётся владельцем оффера, capability-ссылки и правила FCFS, OMS2 — источником персоны и подтверждённого email.

Требования к API и поведению для PWA зафиксированы в `platform/docs/PERFORMER_PWA_API_CONTRACT.md`, разделы 3.8, 4.10 и 9.7. Документ фиксирует архитектурные решения, модель данных, контракты событий и порядок расширения каналов.

## 2. Принятые решения

| ID | Решение | Следствие |
| --- | --- | --- |
| A1 | Владелец каналов, привязок, предпочтений, доставки, статистики и ранжирования — OMS4. | OMS5 не знает о каналах и продолжает работать без OMS4. |
| A2 | Каналы — отдельная сущность `notification_channel_types`; канал реализуется адаптером. | Новый канал добавляется строкой реестра, адаптером и шаблоном без изменения OMS5 и алгоритма ранжирования. |
| A3 | OMS5 публикует `operations.offer.delivery_requested` через outbox в транзакции создания кампании. | Доставка асинхронная и не задерживает ответ оператору; событие не теряется при падении пода. |
| A4 | На оффер отправляется сообщение на основной и ровно один запасной канал; при отказе перебираются следующие каналы до успешной доставки или `expires_at`. | Максимум два одновременных обращения к провайдерам, пользователь не получает сообщения по всем каналам сразу. |
| A5 | Основной канал — выбор пользователя и не меняется статистикой. Запасной канал персональный: пока у кандидатов меньше 3 доставленных, запасной чередуется для сбора статистики; затем выбирается канал с наибольшим `score = 0.6 * response_rate + 0.4 * speed_score` в окне 90 дней. | Статистика меняет только запасной канал и порядок перебора; при двух каналах запасной всегда второй. |
| A6 | Ответ атрибутируется каналу по подтверждённому переходу из сообщения конкретной попытки; порядок обработки событий не влияет на атрибуцию. | Сканеры почты и превью Telegram не создают ответ; при единственной доставленной попытке ответ засчитывается ей. |
| A7 | Email берётся из подтверждённого контакта OMS2, Telegram привязывается через одноразовую deep-link, вебхук бота и подтверждение в PWA. | SMS-провайдер не нужен; push остаётся вне объёма; перехваченная deep-link не привязывает чужой чат. |
| A8 | Capability URL не передаётся в событиях и топиках; OMS4 получает его внутренним запросом OMS5 с service-токеном и хранит в шифрованном виде. | Топик Kafka и outbox не содержат рабочую ссылку; утечка события не даёт принять оффер. |
| A9 | События одного оффера идут в один топик `operations.offer.v1` с ключом `offer_id` и `aggregate_version`. | Порядок версий агрегата гарантирован партицией; отдельные топики по типу события не используются. |
| A10 | Приём событий и вебхуков идёт через входящий ящик с статусом обработки; offset Kafka и `update_id` фиксируются после коммита. | Падение после ack не теряет событие; повторная доставка безопасна. |
| A11 | Рейтинг каналов (`person_channel_stats`) пересчитывается один раз в сутки отдельным CronJob OMS4; доставки, ответы и подтверждения только помечают строки к ближайшему пересчёту. | Ранжирование использует последний суточный снимок; задержка изменения запасного канала — до следующего суточного запуска. |

## 3. Компоненты и ответственность

| Компонент | Ответственность | Чего не делает |
| --- | --- | --- |
| OMS5 | Создаёт офферы и capability-токен, пишет `operations.offer.*` в `operations_outbox`, выдаёт capability URL по внутреннему запросу, принимает accept/decline, применяет FCFS | Не выбирает каналы, не отправляет сообщения, не хранит статистику |
| OMS4 | Реестр каналов, привязки, предпочтения, шаблоны, выбор каналов, попытки доставки, адаптеры email и Telegram, трекинговые ссылки, статистика и ранжирование, API каналов, входящий ящик событий и вебхуков | Не меняет статус оффера и не принимает решение о победителе |
| OMS2 | Персона, контакты, подтверждённый email, события `people.performer.v1` и `people.merged` | Не выбирает каналы и не рассылает офферы |
| OMS1 | JWT с `person_id` и ролью `performer`, JWKS | Не участвует в доставке |
| PWA | Выбор канала, привязка Telegram, подтверждение перехода по ссылке, просмотр статуса и статистики каналов | Не отправляет сообщения |
| Gateway | Маршруты `/v1/notification-channels`, `/v1/offer-links`, `/v1/webhooks/telegram`; не логирует заголовок `Location` и query-параметры трекинга | Не проверяет бизнес-логику каналов |
| RabbitMQ | Очереди команд `oms4.channel.<code>.send`, `retry`, `dlq` | Не хранит состояние источника истины |
| SMTP | Доставка email | — |
| Telegram Bot API | Отправка сообщений и вебхук обновлений бота | — |

## 4. Потоки

### 4.1. Выдача оффера и доставка

1. Оператор создаёт кампанию `POST /shifts/{shift_id}/offer-campaigns`.
2. В транзакции OMS5 создаёт офферы, сохраняет зашифрованный capability URL в `shift_offers.delivery_url_encrypted` и пишет в `operations_outbox` по одному событию `operations.offer.delivery_requested` на оффер. В событии нет capability URL.
3. Издатель outbox OMS5 публикует событие в топик `operations.offer.v1`, ключ — `offer_id`.
4. OMS4-консьюмер группы `oms4.offers` дедуплицирует событие по `event_id` во входящем ящике, создаёт `offer_notifications` с уникальным `offer_id`.
5. OMS4 в одной транзакции блокирует строку предпочтений пользователя, вызывает `resolve_notification_channels(person_id, now)`, создаёт попытки для основного и запасного канала и кладёт команды в очереди каналов.
6. Воркер канала перед первой отправкой запрашивает capability URL внутренним endpoint'ом OMS5 `GET /internal/offers/{offer_id}/delivery-link` с service-токеном, шифрует его и сохраняет в `offer_notifications.offer_url_encrypted`. При недоступности OMS5 команда уходит в retry, попытка остаётся `queued`. Если OMS5 отвечает, что оффер уже не активен, попытка и уведомление переходят в `cancelled` без повторов.
7. Воркеры каналов отправляют сообщение и обновляют статус попытки. Провал канала запускает следующий канал из порядка, пока не появится доставка, не кончатся каналы или не наступит `expires_at`.
8. Пользователь переходит по трекинговой ссылке `/v1/offer-links/{token}`. OMS4 фиксирует первое нажатие, добавляет к capability URL параметр `track=<token>` и делает `302`.
9. Страница оффера после отрисовки подтверждает переход запросом `POST /v1/offer-links/{token}/confirm`. Только подтверждённый переход участвует в атрибуции ответа.
10. Пользователь принимает или отклоняет оффер. OMS5 применяет FCFS и пишет событие `operations.offer.won` или `operations.offer.declined` через outbox в топик `operations.offer.v1`.
11. OMS4-консьюмер атрибутирует ответ по подтверждённым переходам с учётом времени события, фиксирует первый ответ и помечает статистику затронутого канала к ближайшему суточному пересчёту.
12. Если оффер проиграл другой брони или кампания закрыта, OMS5 пишет `operations.offer.lost`. OMS4 переводит уведомление в `cancelled` и гасит непринятые попытки.

<details>
<summary>Диаграмма</summary>

```plantuml
@startuml
actor Оператор
participant OMS5
database "OMS5 DB\n(offers, outbox)" as DB5
participant OMS4
database "OMS4 DB" as DB4
participant "RabbitMQ\nchannel queues" as MQ
participant "Email worker" as EW
participant "Telegram worker" as TW
participant "SMTP" as SMTP
participant "Telegram Bot API" as TG
actor Исполнитель

Оператор -> OMS5: POST /shifts/{id}/offer-campaigns
OMS5 -> DB5: транзакция: offers + outbox delivery_requested
OMS5 -> OMS4: Kafka operations.offer.v1, key offer_id
OMS4 -> DB4: inbox dedupe, offer_notifications
OMS4 -> DB4: lock preferences + resolve_notification_channels
OMS4 -> MQ: команды для primary и backup
MQ -> EW: send
MQ -> TW: send
EW -> OMS5: GET /internal/offers/{id}/delivery-link
TW -> OMS5: GET /internal/offers/{id}/delivery-link
OMS5 -> EW: capability URL
OMS5 -> TW: capability URL
EW -> SMTP: email с трекинговой ссылкой
TW -> TG: sendMessage с трекинговой ссылкой
Исполнитель -> OMS4: GET /v1/offer-links/{token}
OMS4 -> Исполнитель: 302 на страницу оффера + track
Исполнитель -> OMS4: POST /v1/offer-links/{token}/confirm
Исполнитель -> OMS5: accept / decline
OMS5 -> OMS4: Kafka operations.offer.won / declined / lost
OMS4 -> DB4: атрибуция по confirmed_at, пометка статистики к суточному пересчёту
@enduml
```

</details>

### 4.2. Привязка Telegram

1. PWA вызывает `POST /v1/notification-channels/telegram/link`.
2. OMS4 создаёт одноразовый токен, хранит только его хеш в `telegram_link_tokens` с TTL 15 минут и возвращает `deep_link` вида `https://t.me/<bot>?start=<token>`.
3. Пользователь открывает бота и отправляет `/start <token>`.
4. Telegram вызывает `POST /v1/webhooks/telegram`. OMS4 проверяет `X-Telegram-Bot-Api-Secret-Token`, вставляет обновление в `telegram_webhook_updates` с уникальным `update_id` и отвечает `200` сразу после коммита вставки. Если вставка не удалась, возвращается `500`, и Telegram повторяет доставку.
5. Воркер вебхука обрабатывает строку: находит токен и проверяет, что `chat_id` не привязан к другой персоне. Если адрес свободен, воркер создаёт `person_channel_bindings` со статусом `pending`, сохраняет `chat_id` в `telegram_link_tokens`, переводит токен в `chat_received` и отвечает в чат «вернитесь в приложение». Если адрес занят, токен переходит в `rejected`, привязка не создаётся, бот сообщает об отказе. Статус `pending` не участвует в доставке.
6. PWA вызывает `POST /v1/notification-channels/telegram/link/{link_id}/confirm`. OMS4 проверяет, что ссылка принадлежит текущему `person_id`, не истекла, находится в `chat_received` и связана с привязкой в `pending`, затем переводит привязку в `active` с `channel_code = telegram`, `external_id = chat_id`, а токен — в `confirmed`, `used_at = now()`. Только после этого канал становится кандидатом.
7. Если между `/start` и подтверждением `chat_id` успел привязаться к другой персоне, confirm возвращает `409 address_already_bound`, привязка не активируется. Перехваченная deep-link без подтверждения в PWA остаётся `pending` и не даёт получать офферы.
8. `DELETE /v1/notification-channels/telegram` переводит привязку в `disabled`, а если канал был приоритетным — очищает `preferred_channel_code`.
9. Если Telegram вернул `403` при отправке (бот заблокирован), привязка переходит в `blocked` и исключается из кандидатов до повторной привязки.

### 4.3. Привязка email

OMS4-консьюмер группы `oms4.performer-channels` читает `people.performer.v1`, дедуплицирует по `event_id` во входящем ящике и обновляет привязку `email` по `person_id` и `email`. Email из этого события уже подтверждён в OMS2. Нет email — привязка `disabled`; смена адреса — старая привязка `disabled`, новая `active`. Статистика канала хранится по `person_id + channel_code` и при смене адреса не сбрасывается; если канал заблокирован, он исключается из ранжирования независимо от статистики.

Адрес принадлежит одной персоне. Если подтверждённый email уже активен у другой персоны, новая привязка не создаётся: событие фиксируется в ящике со статусом `conflict`, в OMS4 создаётся problem event, старая привязка сохраняется. Автоматического перехвата адреса нет.

Событие `people.merged` обрабатывается тем же консьюмером: привязки и предпочтение персоны-источника переносятся на персону-цель. При совпадении `channel_code` остаётся привязка цели; попытки и счётчики обеих персон учитываются в ближайшем суточном пересчёте, строка цели помечается `calculated_at = NULL`. `median_response_seconds`, `response_rate`, `speed_score` и `score` обновляются только суточным пересчётом, внеочередной пересчёт при merge не запускается. До суточного пересчёта API и ранжирование используют последний сохранённый снимок цели. Если у цели нет приоритетного канала, применяется выбор источника. После переноса строки источника удаляются в той же транзакции.

### 4.4. Ответ и атрибуция

1. Каждая попытка получает случайный трекинговый токен; в БД хранится его хеш, в сообщении — ссылка `/v1/offer-links/{token}`.
2. Первое нажатие по ссылке попытки записывает `first_clicked_at`, добавляет к capability URL параметр `track=<token>` и делает `302`. Нажатие само по себе ответом не считается.
3. Страница оффера после отрисовки вызывает `POST /v1/offer-links/{token}/confirm`. OMS4 проверяет токен и записывает `confirmed_at`. Повторный вызов идемпотентен. Сканеры почты и превью Telegram, которые не выполняют страницу, `confirmed_at` не создают.
4. Первое событие ответа по офферу (`operations.offer.viewed`, `operations.offer.won`, `operations.offer.declined`) фиксирует в `offer_notifications` `first_response_at = min(responded_at)`, `first_response_type` и `first_response_source`.
5. Атрибуция выполняется по времени события, а не по порядку обработки. Кандидаты — попытки с `confirmed_at IS NOT NULL` и `confirmed_at <= first_response_at`. Победитель — минимальный `confirmed_at`; при равенстве — минимальный `first_clicked_at`; при равенстве — `id` попытки. Ответу присваивается `response_source = tracking_link`.
6. Если подтверждённых переходов нет, но до `first_response_at` доставлена ровно одна попытка, ответ засчитывается ей: `response_source = single_delivery_fallback`. В этом случае переход по ссылке не обязателен, потому что других каналов пользователь не получал.
7. Если доставлено две попытки и подтверждённого перехода нет, ответ остаётся без канала: `response_source = in_app_unattributed`. Такая попытка не входит в `responded_count`, но входит в `delivered_count`.
8. Если событие ответа обработано раньше подтверждения перехода, атрибуция пересчитывается при поступлении `confirm`; ответ переходит из `in_app_unattributed` в `tracking_link`, если `confirmed_at <= first_response_at`. Пересчёт допустим в течение `NOTIFICATION_ATTRIBUTION_GRACE_SECONDS` после `first_response_at`, затем результат фиксируется.
9. Повторные события и повторные нажатия первую дату и выбранный канал не меняют.

## 5. Модель данных OMS4

### 5.1. Реестр каналов `notification_channel_types`

| Поле | Тип | Правило |
| --- | --- | --- |
| `code` | varchar(32) | PK, `email` или `telegram` |
| `display_name` | varchar(100) | отображаемое имя |
| `enabled` | boolean | выключенный канал не участвует в выборе |
| `sort_order` | integer | порядок по умолчанию, `email = 10`, `telegram = 20` |
| `supports_delivery_receipt` | boolean | есть ли подтверждение доставки провайдером |
| `supports_inbound` | boolean | принимает ли канал входящие сообщения |
| `config` | jsonb | настройки адаптера без секретов |

### 5.2. Привязки, токены и предпочтения

`person_channel_bindings`:

| Поле | Правило |
| --- | --- |
| `id` | uuid PK |
| `person_id` | bigint, идентификатор персоны OMS2, без внешнего ключа в чужую БД |
| `channel_code` | FK на `notification_channel_types.code` |
| `address_encrypted` | адрес канала в шифрованном виде: email или Telegram `chat_id` |
| `address_hash` | sha256 нормализованного адреса |
| `external_id` | Telegram `chat_id`, nullable |
| `status` | `pending`, `active`, `blocked`, `disabled` |
| `verified_at`, `created_at`, `updated_at` | timestamptz |

Ограничения: частичный уникальный индекс `(person_id, channel_code) WHERE status = 'active'`; частичный уникальный индекс `(channel_code, address_hash) WHERE status IN ('active', 'pending')`.

`telegram_link_tokens`: `id`, `person_id`, `token_hash UNIQUE`, `chat_id` nullable, `status` (`issued`, `chat_received`, `confirmed`, `rejected`, `expired`), `expires_at`, `used_at`, `confirmed_at`, `created_at`. Конфликт адреса при `/start` переводит токен в `rejected`; уникальный индекс `(channel_code, address_hash) WHERE status IN ('active', 'pending')` защищает от гонки двух `/start` с одним чатом.

`person_channel_preferences`: `person_id PK`, `preferred_channel_code` nullable FK, `updated_at`.

`telegram_webhook_updates` — входящий ящик вебхука: `update_id PK`, `payload jsonb`, `status` (`received`, `processing`, `processed`, `failed`), `attempts`, `last_error`, `received_at`, `processed_at`. Индекс `(status, received_at)` для воркера.

### 5.3. Уведомления и попытки

`offer_notifications`:

| Поле | Правило |
| --- | --- |
| `id` | uuid PK |
| `event_id` | uuid UNIQUE, дедупликация события OMS5 |
| `offer_id` | uuid UNIQUE, один оффер — одно уведомление |
| `person_id`, `performer_id`, `shift_id` | идентификаторы |
| `template_code` | `offer.invitation.v1` |
| `payload` | jsonb: безопасная сводка смены без capability URL |
| `offer_url_encrypted` | capability URL в шифрованном виде |
| `expires_at` | срок оффера, после которого новые попытки не создаются |
| `first_delivered_at` | время первой успешной доставки |
| `status` | `queued`, `delivering`, `delivered`, `failed`, `expired`, `cancelled` |
| `first_response_at`, `first_response_type`, `first_response_source` | первый ответ пользователя; источник `tracking_link`, `single_delivery_fallback`, `in_app_unattributed` |
| `cancelled_at` | время отмены по `operations.offer.lost` |
| `created_at`, `updated_at` | timestamptz |

`notification_attempts`:

| Поле | Правило |
| --- | --- |
| `id` | uuid PK |
| `notification_id` | FK на `offer_notifications` |
| `channel_code` | код канала |
| `binding_id` | FK на привязку, использованную для отправки |
| `attempt_no` | номер попытки канала, для одного канала всегда 1 |
| `tracking_token_hash` | sha256 случайного токена ссылки, UNIQUE |
| `status` | `queued`, `sending`, `sent`, `delivered`, `failed`, `cancelled` |
| `send_count` | число обращений к провайдеру, не больше 2 |
| `lease_owner`, `lease_expires_at` | аренда воркера на время отправки |
| `provider_message_id` | идентификатор сообщения у провайдера |
| `error_code`, `error_text` | причина отказа |
| `queued_at`, `sent_at`, `delivered_at`, `first_clicked_at`, `confirmed_at`, `responded_at` | timestamptz |
| `response_type` | `viewed`, `accepted`, `declined`, nullable |
| `response_source` | `tracking_link`, `single_delivery_fallback`, nullable |

Ограничение `UNIQUE (notification_id, channel_code, attempt_no)` не даёт создать вторую попытку на тот же канал в том же уведомлении. `send_count` увеличивается до вызова провайдера, в транзакции взятия аренды, поэтому падение до ответа провайдера не даёт третьей отправки.

### 5.4. Статистика

`person_channel_stats`: PK `(person_id, channel_code)`; поля `window_days` (90), `delivered_count`, `responded_count`, `response_rate`, `median_response_seconds`, `speed_score`, `score`, `calculated_at`, `last_backup_at`. Остальные поля — материализованный снимок последнего успешного суточного пересчёта; `calculated_at` — время этого пересчёта, `NULL` помечает строку к ближайшему суточному пересчёту. `last_backup_at` обновляется сразу при создании запасной попытки и служит для чередования запасного канала.

### 5.5. Входящие ящики и состояния

`offer_event_inbox`: `event_id PK`, `event_type`, `aggregate_version`, `payload`, `status` (`received`, `processing`, `processed`, `failed`, `conflict`), `attempts`, `last_error`, `received_at`, `processed_at`. Событие с `aggregate_version` меньше уже применённой для оффера отбрасывается как устаревшее.

`performer_event_inbox`: `event_id PK`, `person_id`, `version`, `event_type`, `payload`, `status`, `attempts`, `last_error`, `received_at`, `processed_at`.

Переходы `offer_notifications.status`:

| Из | В | Условие |
| --- | --- | --- |
| `queued` | `delivering` | первая попытка переведена в `sending` |
| `queued`, `delivering` | `delivered` | любая попытка достигла `sent` или `delivered` |
| `queued`, `delivering` | `failed` | все кандидаты исчерпаны, успешной доставки нет |
| `queued`, `delivering` | `expired` | наступил `expires_at`, успешной доставки нет |
| `queued`, `delivering`, `delivered` | `cancelled` | получен `operations.offer.lost` |

`failed`, `expired`, `cancelled` — терминальные. `delivered` может перейти в `cancelled`, если оффер проиграл после доставки сообщения; статистика при этом считается по полям попыток, а не по статусу уведомления.

Переходы `notification_attempts.status`:

| Из | В | Условие |
| --- | --- | --- |
| `queued` | `sending` | воркер взял аренду `lease_expires_at` |
| `sending` | `sent` | провайдер принял сообщение |
| `sending` | `failed` | постоянная ошибка провайдера |
| `sending` | `queued` | аренда истекла, `send_count < 2` |
| `sending` | `failed` | аренда истекла, `send_count = 2`, `error_code = send_ambiguous` |
| `queued` | `cancelled` | оффер проиграл или истёк до отправки |
| `sent` | `delivered` | провайдер прислал подтверждение доставки |

### 5.6. Настройки доставки `notification_settings`

`notification_settings`: `key varchar(64) PK`, `value jsonb NOT NULL`, `updated_at timestamptz NOT NULL`, `updated_by_user_id varchar(64) NOT NULL`, `updated_by_user_name varchar(255)` nullable. Таблица хранит только runtime-переопределения несекретных настроек из раздела 11; отсутствие строки означает значение по умолчанию из ENV/ConfigMap или кода. Секреты и расписание CronJob в таблицу не записываются.

Порядок определения действующего значения: override из `notification_settings` → ENV/ConfigMap → значение по умолчанию. Resolver OMS4 кэширует переопределения не дольше `NOTIFICATION_SETTINGS_CACHE_TTL_SECONDS=30` секунд; `PATCH` через ops API инвалидирует кэш текущего процесса, остальные pod и воркеры видят значение в пределах TTL.

Управление выполняется ops API OMS4 `/v1/notification-settings` (backend `/admin/notification-settings`, только `ops.oms.test`): `GET` доступен ролям `manager`, `supervisor`, `administrator`; `PATCH` — только `administrator`. Каждая настройка в ответе содержит `apply_mode` и `apply_comment`:

| `apply_mode` | Где применяется |
| --- | --- |
| `runtime` | Новые операции, попытки, ссылки и решения после обновления кэша (≤ 30 секунд), без рестарта pod; уже начатые операции не меняются. |
| `next_run` | Следующий запуск CronJob суточного пересчёта (`NOTIFICATION_STATS_WINDOW_DAYS`, `NOTIFICATION_STATS_RECALC_BATCH`); рестарт pod не требуется. |
| `kubernetes_manifest` | Только просмотр в API: `NOTIFICATION_STATS_RECALC_SCHEDULE` меняется в CronJob `oms4-channel-stats-recalc`. |
| `secret_restart` | Только просмотр: секреты возвращаются с `value=null` и `configured`; меняются в Secret `oms4-secret` с последующим рестартом pod. |

`PATCH` принимает JSON-объект «ключ → значение», атомарно проверяет типы, диапазоны и редактируемость, поддерживает сброс через `null` и пишет audit-событие без значений секретов. Подробности — `platform/docs/PERFORMER_PWA_API_CONTRACT.md`, раздел 4.11, и задача `OMS4-BACK-0007`.

## 6. Выбор основного и запасного каналов

### 6.1. Функция `resolve_notification_channels(person_id, now)`

1. Берутся привязки пользователя со статусом `active`, для которых `notification_channel_types.enabled = true`.
2. Основной канал — приоритетный канал пользователя, если он есть среди активных привязок. Основной канал не меняется по статистике. Если приоритетный канал не выбран или его привязка недоступна, основной — первый активный канал по порядку реестра: `sort_order` по возрастанию, затем `code`.
3. Остальные активные каналы — кандидаты в запасные. Для каждого читаются `person_channel_stats` из последнего успешного суточного пересчёта: `delivered_count` и `score` в окне 90 дней. До суточного пересчёта новые доставки и ответы не меняют эти значения в выборе.
4. Пока есть кандидаты с `delivered_count < 3`, порядок выбора запасного: такие кандидаты по возрастанию `delivered_count`, затем по возрастанию `last_backup_at` (не использовавшиеся раньше — первыми), затем `sort_order`, затем `code`. За ними идут кандидаты с накопленной статистикой по `score` по убыванию, затем `sort_order`, затем `code`.
5. Когда у всех кандидатов `delivered_count >= 3`, порядок выбора запасного — по `score` по убыванию, затем `sort_order`, затем `code`.
6. Результат функции: `primary`, `backup` (первый элемент порядка выбора запасного) и `fallback_order` (остальные элементы). Если активен только основной канал, `backup` и `fallback_order` пустые.
7. При создании запасной попытки `person_channel_stats.last_backup_at` для этого канала становится текущим временем, поэтому на следующем оффере из нескольких недобранных каналов запасной будет другим.
8. Вызов функции и создание попыток выполняются в одной транзакции с блокировкой строки `person_channel_preferences` через `SELECT ... FOR UPDATE`. Строка создаётся `INSERT ... ON CONFLICT DO NOTHING` до блокировки. Без блокировки два параллельных оффера одному пользователю выберут один и тот же запасной канал и сломают ротацию.

Функция не имеет побочных эффектов. Обновление `last_backup_at` выполняет создание попытки, а не функция выбора.

### 6.2. Метрики

Окно — 90 дней по `sent_at`. Доставленным считается уведомление, у которого попытка канала достигла `sent` или `delivered` (один оффер даёт одну единицу на канал).

- `response_rate = responded_count / delivered_count`, округление до 4 знаков.
- `responded_count` — попытки с `responded_at IS NOT NULL`, `response_type IS NOT NULL` и `response_source IN ('tracking_link', 'single_delivery_fallback')` в окне.
- `median_response_seconds` — `percentile_cont(0.5)` по `extract(epoch from responded_at - sent_at)` среди ответивших попыток; при `responded_count = 0` поле пустое.
- `speed_score = 1 / (1 + median_response_seconds / 3600)`; при отсутствии медианы `speed_score = 0`.
- `score = 0.6 * response_rate + 0.4 * speed_score`, округление до 4 знаков.

Пример: `delivered = 10`, `responded = 6`, медиана 10 минут. `response_rate = 0.6`, `speed_score = 1 / (1 + 600 / 3600) = 0.8571`, `score = 0.6 * 0.6 + 0.4 * 0.8571 = 0.7028`.

Холодный канал с `delivered_count < 3` показывается с нейтральной оценкой 0.5. Эта оценка не участвует в выборе запасного: пока выбор идёт по правилу сбора статистики из 6.1, а после набора выборки используется рассчитанный `score`.

Ответы с `in_app_unattributed` входят в `delivered_count`, но не в `responded_count`. Это занижает `response_rate` каналов, по которым пользователь отвечает без перехода. Смещение ограничено: каждый кандидат получает не менее 3 доставок, после чего при равных нулевых оценках запасной определяется порядком реестра, а не бесконечной ротацией. Долю таких ответов показывает метрика `oms4_offer_response_unattributed_total`.

### 6.3. Чередование запасного и сбор статистики

- Два канала: основной — выбор пользователя, запасной — второй канал. Статистика собирается по обоим, запасной всегда один и тот же.
- Три и более канала: пока у кандидатов меньше 3 доставленных уведомлений, запасной на каждом оффере меняется по правилу из 6.1. За каждый оффер пользователь получает не более двух сообщений: на основной и один запасной.
- Когда все кандидаты набрали по 3 доставленных уведомления, запасной — канал с наибольшим `score`. Основной канал остаётся прежним.
- Если пользователь меняет приоритетный канал, новый выбор сразу становится основным, а прежний основной попадает в кандидаты в запасные.
- Если привязка основного канала становится недоступной, основной канал определяется по 6.1 до восстановления привязки; сохранённый выбор пользователя не сбрасывается.
- Перебор `fallback_order` включается только при отказе основного или запасного канала и не создаёт больше двух одновременных попыток.
- Порог 3 доставленных и `score` оцениваются по последнему суточному снимку; `last_backup_at` обновляется сразу при создании запасной попытки.

### 6.4. Пересчёт

Пересчёт выполняется один раз в сутки отдельным CronJob OMS4 `oms4-channel-stats-recalc` в 04:00 UTC (`concurrencyPolicy: Forbid`, PostgreSQL advisory lock, `startingDeadlineSeconds: 3600`, `backoffLimit: 1`). Запуск выбирает строки `person_channel_stats`, у которых `calculated_at IS NULL` (новые доставки, ответы, подтверждения или объединение персон) или дата последнего расчёта в UTC раньше текущей даты UTC (сдвиг окна 90 дней), в порядке `calculated_at NULLS FIRST, person_id, channel_code`, пачками `NOTIFICATION_STATS_RECALC_BATCH=100 FOR UPDATE SKIP LOCKED`. Каждая пачка пересчитывается в отдельной короткой транзакции, после чего `calculated_at=now()`. Пачки не удерживают блокировки на весь запуск, а полный проход по пользователям без статистики не выполняется. После успешного пересчёта `resolve_notification_channels` и API читают новый снимок; до ближайшего суточного запуска они используют последний сохранённый снимок. `last_backup_at` обновляется при создании запасной попытки, а не пересчётом. При ошибке пачки транзакция откатывается, строка остаётся к следующему суточному запуску, ошибка отражается метрикой и алертом; повторный запуск идемпотентен.

## 7. Каналы и адаптеры

### 7.1. Интерфейс адаптера

Каждый канал реализует общий интерфейс:

```text
ChannelAdapter
  code: string
  send(binding, message) -> DeliveryResult(provider_message_id, status, error_code, retry_after_seconds)
  parse_inbound(request) -> InboundEvent | null   # для каналов с входящими сообщениями
```

`DeliveryResult.status`: `sent`, `retryable_error`, `permanent_error`. `retryable_error` возвращается в очередь retry с задержкой, `permanent_error` сразу переводит попытку в `failed` и запускает следующий канал.

Новый канал добавляется без изменения OMS5 и `resolve_notification_channels`: строка в `notification_channel_types`, адаптер, шаблон `offer.invitation.v1` для канала, при необходимости вебхук и парсер входящих сообщений. Выбор канала, попытки, статистика и API каналов работают одинаково для всех кодов.

### 7.2. Email

Отправка через существующий SMTP-модуль OMS4. Шаблон `offer.invitation.v1` для `email` содержит тему и текст с параметрами смены, ставкой, сроком ответа, трекинговой ссылкой и фразой о том, что оффер не резервирует смену. Заголовок `List-Unsubscribe` не обязателен. Для email подтверждение доставки провайдером отсутствует, поэтому `sent_at` является точкой отсчёта времени ответа.

### 7.3. Telegram

Отправка через Telegram Bot API `sendMessage` в `chat_id` из привязки. Текст шаблона версии для `telegram` не длиннее 4096 символов, ссылка на оффер — трекинговая. Ограничения: общий лимит бота около 30 сообщений в секунду и не более одного сообщения в секунду в один чат. Очередь канала использует `prefetch_count = 1` на чат или распределение по ключу `chat_id`; ответ `429` с `retry_after` планирует повтор позже. Ответ `403` означает, что бот заблокирован: привязка переходит в `blocked`.

Вебхук `/v1/webhooks/telegram` проверяет секретный заголовок, принимает только допустимый метод Telegram, вставляет обновление в `telegram_webhook_updates` с уникальным `update_id` и отвечает `200` после коммита вставки. Если вставка не удалась, возвращается `500`, и Telegram повторяет доставку. Повторная доставка того же `update_id` не создаёт вторую строку; конфликт уникальности считается успешным приёмом. Обработка идёт в воркере: строка получает `processing`, затем `processed`; ошибка увеличивает `attempts`, после лимита строка переходит в `failed` и создаёт problem event. Токен из `/start` сохраняет `chat_id` и статус `chat_received`; привязка активируется только подтверждением из PWA.

## 8. Контракты событий

Все события оффера публикуются в один топик `operations.offer.v1` с ключом `offer_id`. Тип события передаётся полем `event_type`, версия агрегата — `aggregate_version`. Отдельные топики по типу события не используются: порядок версий одного оффера должен сохраняться.

### 8.1. `operations.offer.delivery_requested`

OMS5 -> OMS4, топик `operations.offer.v1`, ключ `offer_id`. Отправляется из `operations_outbox` в транзакции создания кампании.

```json
{
  "event_id": "uuid",
  "event_type": "operations.offer.delivery_requested",
  "schema_version": 1,
  "occurred_at": "2026-12-15T09:00:00Z",
  "producer": "OMS5",
  "aggregate_type": "offer",
  "aggregate_id": "offer-uuid",
  "aggregate_version": 1,
  "payload": {
    "offer_id": "offer-uuid",
    "campaign_id": "campaign-uuid",
    "shift_id": "shift-uuid",
    "performer_id": "performer-uuid",
    "person_id": 1234,
    "expires_at": "2026-12-20T06:00:00Z",
    "template_code": "offer.invitation.v1",
    "shift": {
      "starts_at": "2026-12-20T06:00:00Z",
      "ends_at": "2026-12-20T14:00:00Z",
      "timezone": "Europe/Moscow",
      "client_name": "ООО Ромашка",
      "object_name": "Кофейня на Ленина",
      "address": "Москва, ул. Ленина, 1",
      "pay": {"rate": "400.00", "currency": "RUB", "unit": "hour", "total": "3200.00"}
    }
  }
}
```

Capability URL в событии отсутствует. OMS5 хранит его в `shift_offers.delivery_url_encrypted` и выдаёт внутренним endpoint'ом `GET /internal/offers/{offer_id}/delivery-link` по service-токену со scope `offers:delivery`. Endpoint возвращает ссылку только для активного оффера и только до `expires_at`:

```json
200 {"offer_url": "https://api.oms.test/v1/shift-offers/raw-token", "expires_at": "2026-12-20T06:00:00Z"}
```

OMS4 запрашивает ссылку перед первой отправкой и хранит её в `offer_notifications.offer_url_encrypted`. Ссылка и заголовок `Location` не попадают в логи OMS4, OMS5 и gateway.

### 8.2. События оффера OMS5 -> OMS4

OMS5 пишет в `operations_outbox` события `operations.offer.viewed`, `operations.offer.won`, `operations.offer.declined`, `operations.offer.lost`. Топик — `operations.offer.v1`, ключ — `offer_id`. Конверт тот же, что в 8.1, `aggregate_version` увеличивается на каждый переход оффера.

В payload обязательны `offer_id`, `shift_id`, `performer_id`, `responded_at`. Для `lost` дополнительно передаётся `reason`: `won_by_other`, `cancelled`, `expired`; поле `responded_at` равно времени закрытия оффера.

OMS4-консьюмер группы `oms4.offers` дедуплицирует события по `event_id` во входящем ящике `offer_event_inbox`, применяет их в порядке `aggregate_version` и отбрасывает версию меньше уже применённой. Первый ответ определяется как минимальный `responded_at` среди `viewed`, `won`, `declined`, а не порядком обработки. При `lost` уведомление переходит в `cancelled`, попытки в `queued` переводятся в `cancelled`, новые попытки не создаются.

События смены (`operations.shift.assigned`, `operations.shift.completed`, `operations.shift.assignment_cancelled`, `operations.shift.absence_pending_review`, `operations.shift.no_show`, `operations.shift.outcome_corrected`) идут в топик `operations.shift.v1` с ключом `shift_id`. Смешивать их с событиями оффера нельзя. Закрытие отчётного периода без клиентского табеля публикует `operations.shift.completed` с `completion_basis = 'client_timesheet_missing'`: для рейтинга это завершённая смена, а не неявка.

### 8.3. `people.performer.v1` и `people.merged` OMS2 -> OMS4

OMS4-консьюмер группы `oms4.performer-channels` синхронизирует email-привязку по `person_id`, `email` и версии события. Повтор и устаревшая версия отбрасываются входящим ящиком `performer_event_inbox`.

`people.merged` переносит привязки, предпочтение и статистику на персону-цель по правилам раздела 4.3. Конфликт адреса фиксируется как `conflict` и не перехватывает чужую привязку.

### 8.4. `people.performer.rating_applied.v1` OMS2 -> OMS5

OMS2 публикует `people.performer.rating_applied.v1` после того, как ежедневный пересчёт применит начисление по брони, а не в момент получения исходного события. Полезная нагрузка: `event_id`, `person_id`, `assignment_id`, `shift_id`, `reason`, `applied_delta`, `occurred_at`. Событие формируется по каждому применённому начислению брони (`completed`, `late_cancel`, `no_show`, `manual_adjustment`); `manual_unblock` относится к профилю и публикуется только в `people.performer.v1`. OMS5-консьюмер группы `oms5.rating-projection` пишет строку в `booking_events` и обновляет `booking.rating_delta` и `rating_status = applied` для истории. До прихода события бронь, по которой OMS5 создал рейтинговое событие, показывает `rating_status = pending` и `rating_delta = null`; ожидание может длиться до следующего ежедневного запуска OMS2. Событие идемпотентно по `event_id`; проекция не влияет на рейтинг и блокировку.

### 8.5. `operations.offer.delivery_requested` без получателей

Если у пользователя нет активных привязок, OMS4 фиксирует уведомление в статусе `failed` с `error_code = no_active_channel` и не создаёт попыток. Оффер остаётся доступен в каталоге через `active_offer`. Это не ошибка доставки и не блокирует кампанию.

## 9. API и маршруты

PWA-маршруты и примеры ответов описаны в контракте, раздел 4.10. Владелец — OMS4.

| Public path | Backend | Auth | Назначение |
| --- | --- | --- | --- |
| `/v1/notification-channels` | `/notification-channels` | performer JWT | список каналов, выбор приоритетного, привязка и отвязка Telegram |
| `/v1/notification-channels/telegram/link/{link_id}/confirm` | `/notification-channels/telegram/link/{link_id}/confirm` | performer JWT | подтверждение привязки после `/start` в боте |
| `/v1/offer-links` | `/offer-links` | anonymous | трекинг перехода и редирект на capability URL |
| `/v1/offer-links/{token}/confirm` | `/offer-links/{token}/confirm` | anonymous | подтверждение перехода страницей оффера |
| `/v1/webhooks/telegram` | `/webhooks/telegram` | anonymous + секретный заголовок | обновления Telegram-бота |
| `/v1/notification-settings` (ops `ops.oms.test`) | `/admin/notification-settings` | operator JWT: GET `manager/supervisor/administrator`, PATCH `administrator` | просмотр и изменение настроек доставки с `apply_mode`/`apply_comment`; секреты и расписание только для просмотра |

Внутренний маршрут OMS5 `GET /internal/offers/{offer_id}/delivery-link` не публикуется в gateway. Он доступен только в кластере по service-токену со scope `offers:delivery`; ответ содержит capability URL и не логируется.

`/v1/notification-channels` добавлен в registry family `notification_channels` (OMS4, public, user_jwt); `/v1/offer-links` и `/v1/webhooks/telegram` — families `offer_links` и `telegram_webhook` (OMS4, public, anonymous). Операторский `/v1/notification-settings` добавляется в family `notification_settings` (OMS4, plane ops, `operator_jwt`, backend `/admin/notification-settings`) и публикуется только на `ops.oms.test`.

Маршруты `/v1/offer-links` и `/v1/webhooks/telegram` входят в общий манифест gateway и публикуются во всех окружениях. Rate limit по IP и токену исполняет OMS4 по настройке `OFFER_LINK_RATE_LIMIT_PER_MINUTE`; для вебхука проверяются секретный заголовок и разрешённые методы Telegram. `OFFER_LINK_BASE_URL` задаётся ConfigMap окружения; production-значение задаётся при деплое и не хранится в репозитории.

## 10. Надёжность, безопасность и наблюдаемость

1. События `operations.offer.*` пишутся в outbox OMS5 в транзакции и публикуются в `operations.offer.v1` с ключом `offer_id`. События смены идут в `operations.shift.v1` с ключом `shift_id`, funnel-факты остаются на `operations.performer.v1`. Издатель публикует версии одного агрегата по возрастанию `aggregate_version`.
2. OMS4-консьюмеры коммитят offset после коммита транзакции обработки; событие сначала попадает в `offer_event_inbox` или `performer_event_inbox`. Необработанное событие не теряется при падении пода. Для ошибок контракта и постоянных ошибок предусмотрен DLQ.
3. Попытка доставки идемпотентна по `notification_id + channel_code + attempt_no`. Воркер берёт аренду `lease_expires_at` и не отправляет сообщение, если попытка уже в `sent`, `delivered`, `failed` или `cancelled`. Записи `queued` старше 60 секунд и `sending` с истёкшей арендой возвращаются в очередь реконсилером.
4. Доставка провайдеру at-least-once: падение воркера между ответом провайдера и записью статуса может привести к повторному сообщению на тот же канал. Число обращений к провайдеру на попытку ограничено двумя (`send_count`), после чего попытка переходит в `failed` с `error_code = send_ambiguous`. Повтор не запускает дополнительные каналы. Где провайдер поддерживает ключ идемпотентности, он передаётся.
5. После `expires_at` оффера новые попытки не создаются. Уведомление переходит в `expired`, неотправленные попытки — в `cancelled` с `error_code = offer_expired`.
6. Статистика и ранжирование не влияют на FCFS и приём оффера в OMS5. Отказ OMS4 или провайдера не блокирует создание кампании и бронирование по офферу.
7. Capability URL, трекинговые токены и содержимое сообщений не попадают в логи и метрики. Gateway не логирует `Location` и query-параметр `track`. Секреты OMS4: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `OFFER_URL_ENCRYPTION_KEY` — в Kubernetes Secret. OMS5 хранит ссылку в `shift_offers.delivery_url_encrypted` под собственным ключом `OFFER_URL_ENCRYPTION_KEY` в своём Secret. Ключи поддерживают ротацию: старый ключ остаётся для чтения до истечения `OFFER_URL_RETENTION_DAYS`.
8. Метрики: `oms4_notification_attempt_total{channel,status}`, `oms4_notification_send_latency_seconds{channel}`, `oms4_offer_notification_failed_total{reason}`, `oms4_channel_binding_total{channel,status}`, `oms4_offer_response_unattributed_total`, `oms4_telegram_webhook_lag_seconds`, `oms4_stats_lag_seconds` (возраст последнего успешного суточного пересчёта). Алерты: рост `failed`/DLQ, отсутствие успешных доставок при активных офферах, лаг вебхука больше 5 минут, лаг статистики больше 26 часов или ошибка CronJob суточного пересчёта.
9. Уведомления об ошибках доставки создаются через существующий механизм problem events OMS4; оффер при этом остаётся доступен в каталоге через `active_offer`.
10. Атрибуция ответа пересчитывается при поступлении подтверждения перехода в течение `NOTIFICATION_ATTRIBUTION_GRACE_SECONDS`. Порядок обработки событий не влияет на результат: сравниваются `confirmed_at` и `first_response_at`.
11. Создание попыток для одного пользователя сериализуется блокировкой строки `person_channel_preferences`, поэтому ротация запасного канала не теряется при параллельных офферах.
12. При остановке пода OMS4 консьюмеры и воркеры RabbitMQ завершают текущую пачку, коммитят offset и `update_id` после транзакции и только затем выходят. В Deployment задаются `terminationGracePeriodSeconds` не меньше 30 и `preStop`-задержка; незавершённая отправка возвращается в очередь по истечении аренды.
13. Рейтинг каналов пересчитывается один раз в сутки; доставки, ответы и подтверждения только помечают строки `calculated_at = NULL`. До ближайшего суточного пересчёта ранжирование и API используют последний успешный снимок; сбой пересчёта не меняет снимок и поднимает алерт.
14. Настройки доставки изменяются через ops API OMS4 с проверкой роли, типов и диапазонов; `runtime`-значения применяются к новым операциям без рестарта pod в течение 30 секунд, `next_run` — при следующем запуске CronJob. Секреты и расписание CronJob через API не меняются и возвращаются только с комментарием о способе применения.

## 11. Настройки

| Настройка | Значение по умолчанию | Назначение |
| --- | --- | --- |
| `NOTIFICATION_STATS_WINDOW_DAYS` | 90 | окно статистики |
| `NOTIFICATION_STATS_MIN_SAMPLE` | 3 | минимум доставленных для оценки |
| `NOTIFICATION_STATS_RECALC_SCHEDULE` | `0 4 * * *` (UTC) | расписание CronJob суточного пересчёта рейтинга; отображается в API только для просмотра (`kubernetes_manifest`); `concurrencyPolicy: Forbid`, advisory lock |
| `NOTIFICATION_STATS_RECALC_BATCH` | 100 | размер пачки суточного пересчёта; применяется при следующем запуске CronJob |
| `NOTIFICATION_MAX_ACTIVE_ATTEMPTS` | 2 | основной и запасной канал |
| `NOTIFICATION_MAX_SEND_ATTEMPTS` | 2 | предел обращений к провайдеру на одну попытку |
| `NOTIFICATION_SEND_LEASE_SECONDS` | 60 | аренда воркера на отправку |
| `NOTIFICATION_ATTRIBUTION_GRACE_SECONDS` | 300 | окно пересчёта атрибуции после ответа |
| `TELEGRAM_LINK_TTL_SECONDS` | 900 | срок ссылки привязки Telegram |
| `TELEGRAM_WEBHOOK_MAX_ATTEMPTS` | 5 | попытки обработки обновления бота |
| `TELEGRAM_WEBHOOK_PATH_SECRET` | из Secret | секрет заголовка вебхука |
| `OFFER_LINK_BASE_URL` | `https://api.oms.test` | базовый URL трекинговых ссылок |
| `OFFER_LINK_RATE_LIMIT_PER_MINUTE` | 60 | лимит переходов на IP и токен |
| `OFFER_URL_RETENTION_DAYS` | 7 | хранение capability URL после `expires_at` |
| `NOTIFICATION_PROVIDER_MAX_RETRIES` | 1 | ретраи транспорта в пределах одной попытки; общий предел обращений к провайдеру — 2 |
| `NOTIFICATION_PROVIDER_RETRY_DELAY_MS` | 30000 | задержка ретрая канала |
| `NOTIFICATION_SETTINGS_CACHE_TTL_SECONDS` | 30 | TTL кэша resolver runtime-настроек доставки; после `PATCH` значение применяется не дольше чем через TTL без рестарта pod |

Секреты (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`/`TELEGRAM_WEBHOOK_PATH_SECRET`, `NOTIFICATION_ENCRYPTION_KEY`, `OFFER_URL_ENCRYPTION_KEY`) задаются только в Secret `oms4-secret` и через API не меняются. Runtime-переопределения хранятся в `notification_settings` и меняются через ops API `/v1/notification-settings` (раздел 5.6); несекретные значения по умолчанию остаются в ConfigMap `oms4-config`.

## 12. Разбиение на задачи

| Код | Репозиторий | Объём | Зависимости |
| --- | --- | --- | --- |
| OMS4-BACK-0005 | `oms4-notification-service` | реестр каналов, привязки и предпочтения, API `/v1/notification-channels`, Telegram-бот и вебхук с входящим ящиком, подтверждение привязки в PWA, синхронизация email и `people.merged`, Deployment/Secret/ConfigMap, graceful shutdown | OMS1-BACK-0006, OMS2-BACK-0006 |
| OMS4-BACK-0006 | `oms4-notification-service` | доставка офферов, основной и запасной канал, перебор при отказе, трекинговые ссылки и подтверждение перехода, rate limit по IP и токену, атрибуция ответа, входящий ящик событий, аренда отправки, реконсилер, суточный пересчёт статистики и ранжирование | OMS4-BACK-0005, OMS5-BACK-0009 |
| OMS4-BACK-0007 | `oms4-notification-service` | таблица `notification_settings`, resolver runtime-настроек с кэшем 30 секунд, ops API `GET`/`PATCH /admin/notification-settings` с `apply_mode`/`apply_comment`, маскированием секретов, ролями и аудитом | OMS4-BACK-0006 |
| OMS5-BACK-0009 | `oms5-operations-service` | capability URL и внутренний endpoint выдачи, `topic` и `aggregate_version` в `operations_outbox`, `operations.offer.*` включая `lost`, `operations.shift.completed`, graceful shutdown | OMS5-BACK-0008 |
| OMS5-BACK-0010 | `oms5-operations-service` | история, `rating_status = pending` до ежедневного пересчёта, проекция `booking.rating_delta` из `people.performer.rating_applied.v1`, `booking_events`, sweep офферов, блокировка в проекции | OMS5-BACK-0009, OMS2-BACK-0007 |
| INFRA-OPS-0011 | `oms-platform` | gateway-маршруты `/v1/notification-channels`, `/v1/notification-channels/telegram/link/{link_id}/confirm`, `/v1/offer-links`, `/v1/offer-links/{token}/confirm`, `/v1/webhooks/telegram`, публикация в общем манифесте gateway, registry families, CORS | нет |
| INFRA-OPS-0012 | `oms-platform` | OpenAPI bundles public/ops после появления контрактов OMS1, OMS2, OMS4, OMS5 | все сервисные задачи |

OMS1 и OMS2 не требуют изменений кода ради каналов: OMS2 уже отдаёт `person_id`, email и `people.merged`, OMS1 выдаёт JWT. Зависимость OMS4-BACK-0005 от OMS1-BACK-0006 и OMS2-BACK-0006 остаётся: роль `performer` и подтверждённый email появляются в этих задачах.

INFRA-OPS-0011 не зависит от OMS4 и может выполняться первым: маршруты и CORS не требуют готового OpenAPI. Сборка bundles вынесена в INFRA-OPS-0012 после появления контрактов, поэтому цикл «маршрут ждёт контракт, контракт ждёт маршрут» отсутствует.

## 13. Ограничения и допущения

- Каналы первого этапа: `email` и `telegram`. SMS остаётся только для OTP, push-уведомления не входят в текущий объём.
- Telegram-бот один на платформу; его имя и токен задаются в настройках OMS4.
- Параметры выбора запасного и окно статистики — настройки с значениями по умолчанию из раздела 11; изменение значений не меняет контракт API.
- Рейтинг каналов пересчитывается один раз в сутки; изменения статистики влияют на ранжирование только после ближайшего суточного пересчёта.
- Основной канал всегда остаётся основным, пока его привязка активна; статистика влияет только на запасной канал и порядок перебора.
- Если у пользователя один активный канал, запасного канала нет; при отказе этого канала уведомление получает статус `failed`.
- Если у пользователя нет активных привязок, уведомление не отправляется; оффер остаётся доступен в каталоге через `active_offer`.
- Трекинговая ссылка фиксирует только первое нажатие; ответ атрибутируется только после подтверждения перехода страницей оффера. Повторные переходы статистику не меняют.
- Ответы без подтверждённого перехода и без единственной доставленной попытки остаются `in_app_unattributed` и занижают `response_rate`. Смещение ограничено ротацией и фиксируется метрикой.
- Capability URL не передаётся в событиях и топиках; OMS4 получает его внутренним запросом OMS5.
- Перехваченная deep-link Telegram не активирует привязку: требуется подтверждение в PWA.
- Дублирование сообщения при падении воркера ограничено двумя обращениями к провайдеру на попытку.
- Производственные маршруты `/v1/offer-links` и `/v1/webhooks/telegram` публикуются в gateway; `OFFER_LINK_BASE_URL` задаётся окружением.
- Статистика каналов принадлежит OMS4; OMS5 для FCFS её не читает.
- Эксплуатационные настройки доставки меняются через ops API OMS4 `/v1/notification-settings`: `runtime`-значения применяются к новым операциям без рестарта pod, `next_run` — при следующем запуске CronJob; секреты и расписание CronJob через API не меняются и сопровождаются `apply_comment`.