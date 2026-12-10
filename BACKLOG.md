# OMS platform backlog

- Добавить production-настройки RabbitMQ: persistent storage, credentials через Secret, backup/restore policy и upgrade procedure.
- Добавить мониторинг RabbitMQ queues, retry и DLQ для OMS3/OMS4 workers.
- Добавить Kubernetes manifests для oms3-report-worker после реализации RabbitMQ-команды report.build в OMS3.
- Добавить Kubernetes CronJob для OMS5 auto-close после отчетного периода.
- Подготовить отдельные repositories oms-admin-ui и oms-portal-ui.
- Авторизация admin API OMS3 и OMS4 через OMS1, вариант B из `OMS-ADMIN-0001`, сейчас не планируется. При возврате к задаче: Bearer token, `GET /auth/verify`, роль `operations`, `actor_id = user_id`, кеш успешных ответов `/auth/verify` на 30-60 секунд по хешу токена с LRU и без кеширования 401, 403 и 5xx. Целевой вариант C: Gateway API `SecurityPolicy` с ext_authz, доверенные заголовки и RBAC.
- Добавить в консоль problem events серверные фильтры по статусу, типу ошибки, коду ошибки, `shift_id` и сервису, сохранять их в URL и сбрасывать курсор при изменении. API уже поддерживает параметры; UI фильтров не входит в `OMS-ADMIN-0003`.
- Вынести `payload` problem events и терминальные события в object storage: поле `payload_ref`, архив JSONL или Parquet перед удалением, отдельная таблица или bucket. Триггер из `OMS-ADMIN-0001` подтвержден как достаточный: регулярные события больше 100 КБ или таблица больше 50 ГБ.
- Добавить `prometheus_client` и endpoint `GET /metrics` сервисам OMS1, OMS2 и OMS5, включить scrape-аннотации `prometheus.io/*` в их deployment-манифестах. В OMS3 и OMS4 endpoint появляется в `OMS-ADMIN-0001`.
- Вынести партиционирование `problem_events` по `first_failed_at` и удаление партиции вместо `DELETE` в отдельную задачу при достижении порога: размер таблицы `problem_events` по `pg_total_relation_size` больше 50 ГБ. p95 очистки и bloat остаются метриками наблюдения, но не порогом перехода. Метрики `problem_event_cleanup_duration_seconds` и `problem_event_cleanup_deleted_total` появляются в `OMS-ADMIN-0002`.
- Разрешить прямой reprocess из `dlq` отдельной задачей после `OMS-ADMIN-0001` при условиях: обязательный `fix_reference` со ссылкой на выкаченный релиз, отдельное право `problem_events.reprocess_dlq` и аудит причины. Сейчас доступны только `dlq -> manual_review -> reprocess` и `dlq -> ignore`.
- `QA-API-0001`: прогнать `platform/docs/qa/OMS-API-FULL-FLOW_QA.md` на `kind-oms-cluster`, отметить чек-лист §14 и приложить отчёт с датой, образами и результатом. Полный прогон DOC-API-0003/0004 на Kind пока не подтверждён.
- RabbitMQ: при необходимости кластера из нескольких брокеров перевести `platform/k8s/rabbitmq-dev.yaml` на StatefulSet с фиксированными hostnames и `RABBITMQ_NODENAME=rabbit@<pod>`. Сейчас там `RABBITMQ_NODENAME=rabbit@localhost`, чтобы каталог Mnesia не зависел от имени пода и очередь переживала рестарт; для кластеризации это имя не подходит.
