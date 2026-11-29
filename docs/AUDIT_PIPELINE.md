# Audit pipeline OMS

## Назначение

Audit pipeline доставляет audit-события из OMS3 и OMS4 в OpenSearch. PostgreSQL остается источником истины для problem events и ручных действий. Kafka обеспечивает replay, а OpenSearch дает межсервисный поиск за 30 дней.

```text
OMS3/OMS4 audit_outbox
  -> audit relay (OMS-ADMIN-0002)
  -> Kafka oms.audit.v1 (key = problem_event_id)
  -> consumer group platform.oms-audit
  -> OpenSearch oms-audit-YYYY.MM.DD
  -> OpenSearch Dashboards и алерты Prometheus
```

Consumer не пишет в базы OMS и не изменяет audit-события. Некорректные сообщения он отправляет в DLQ и индексирует только сообщения, соответствующие схеме версии 1.

## Компоненты

| Компонент | Тип | Манифест или код |
| --- | --- | --- |
| Топик Kafka `oms.audit.v1` и DLQ | ConfigMap + initContainer | `platform/k8s/kafka-dev.yaml`, `platform/k8s/audit-consumer.yaml` |
| OpenSearch | StatefulSet | `platform/k8s/opensearch-dev.yaml` |
| OpenSearch Dashboards | Deployment | `platform/k8s/opensearch-dashboards.yaml` |
| Шаблон индекса, ISM-политика, saved objects | Jobs | `platform/k8s/opensearch-init.yaml` |
| Consumer для audit-событий | Deployment, Service, PDB, NetworkPolicy | `platform/k8s/audit-consumer.yaml` |
| Тесты consumer | Job | `platform/k8s/audit-consumer-e2e.yaml` |
| Правила Prometheus | ConfigMap | `platform/k8s/prometheus.yaml` |
| Production consumer и топик | Манифесты | `platform/k8s/production/audit-pipeline.yaml` |
| Production OpenSearch | Helm values | `platform/k8s/opensearch/production-*-values.yaml` |
| Схема audit-события | JSON Schema | `platform/contracts/audit_event.schema.json` |

## Топик Kafka

| Параметр | Dev | Production |
| --- | --- | --- |
| Топик | `oms.audit.v1` | `oms.audit.v1` |
| Партиции | 3 | 6 |
| Фактор репликации | 1 | 3 |
| `min.insync.replicas` | 1 | 2 |
| `cleanup.policy` | `delete` | `delete` |
| `retention.ms` | `2592000000` (30 дней) | `2592000000` (30 дней) |
| Ключ | `problem_event_id` | `problem_event_id` |

DLQ-топик `oms.audit.v1.dlq` использует то же число partitions и тот же retention. Compaction отключена в обоих топиках, потому что для replay нужен полный поток audit-событий.

Инициализация топиков идемпотентна. Init-контейнер `kafka-topics-init` в pod audit-consumer создаёт отсутствующие топики, увеличивает число partitions до требуемого и применяет topic-level настройки. Уменьшение partitions не выполняется. Контейнер запускается при каждом старте pod, поэтому удалённый топик восстанавливается без ручного Job.

## Схема

Consumer загружает `platform/contracts/audit_event.schema.json` версии 1 из образа. Проверка использует JSON Schema draft 2020-12 с format checker, поэтому форматы UUID и date-time проверяются. `trace_id` должен соответствовать `^[0-9a-f]{32}$`, а `correlation_id` может быть `null`.

Неизвестные поля разрешены схемой и сохраняются в `_source`. В mapping индекса задано `dynamic: false`, поэтому неизвестные поля не индексируются.

Audit-событие никогда не содержит комментарий problem event и его payload. Consumer не добавляет поля, которых нет в схеме.

## Работа consumer

| Параметр | Значение |
| --- | --- |
| Consumer group | `platform.oms-audit` |
| Пачка | 500 сообщений или 1 секунда |
| Auto commit | отключен |
| Commit | после индексации всей пачки или отправки в DLQ |
| Повторы OpenSearch | 5 задержек: 1, 2, 4, 8 и 16 секунд |
| Повтор Kafka при недоступном топике | задержки 1, 2, 4, 8, 16 и 30 секунд, затем 30 секунд |
| Таймаут OpenSearch | 10 секунд |
| Реплики | 1 в dev, 2 в production |

Пачка обрабатывается в таком порядке:

1. Декодировать UTF-8 JSON и проверить схему.
2. Проиндексировать валидные события без дублей с `_id = audit_id`.
3. Отправить некорректные события в `oms.audit.v1.dlq` с исходным сообщением, причиной, timestamp, topic, partition и offset.
4. Закоммитить offsets только после успешного выполнения обоих шагов.

Если OpenSearch недоступен после всех повторов, consumer увеличивает `audit_consumer_opensearch_failures_total`, пишет в лог `opensearch_batch_failed`, переводит признак готовности в false и завершается. Offsets остаются незакоммиченными. Kubernetes перезапускает pod, и та же пачка читается снова. Повторная индексация идемпотентна, потому что идентификатор документа равен `audit_id`.

Ошибки Kafka `UNKNOWN_TOPIC_OR_PART`, `UNKNOWN_TOPIC_ID`, `_ALL_BROKERS_DOWN` и `_TRANSPORT` не завершают процесс. Consumer пишет `kafka_unavailable`, ждёт по backoff и повторяет `consume` в том же pod. Когда assignment появляется, consumer пишет `consumer_ready` и выставляет readiness. Остальные ошибки Kafka остаются фатальными.

Некорректные сообщения не блокируют топик. Они уходят в DLQ, а их offsets коммитятся.

Имя индекса определяется по `occurred_at` в UTC, например `oms-audit-2026.11.16`. Replay пишет в тот же дневной индекс и перезаписывает тот же `_id`. Если ISM уже удалила индекс, OpenSearch создает его заново по шаблону индекса с новым сроком хранения 30 дней.

## OpenSearch

Шаблон `oms-audit-template` применяется к `oms-audit-*`:

- 1 шард;
- 0 реплик в dev, 1 реплика в production;
- `refresh_interval: 5s`;
- `dynamic: false`;
- keyword-поля для идентификаторов и статусов;
- `processing_generation` как `long`, `occurred_at` как `date`;
- alias `oms-audit` на каждом новом индексе.

ISM-политика `oms-audit-30d` удаляет индекс через 30 дней после создания. Она подключается к `oms-audit-*` через `ism_template` в самой политике. Init Job создает или обновляет шаблон и политику, добавляет политику к существующим индексам и по возможности добавляет alias.

Init Job читает `OPENSEARCH_INDEX_REPLICAS`. В dev используется `0`; в production тот же Job запускается с `OPENSEARCH_INDEX_REPLICAS=1`.

Сохраненные объекты (saved objects) в Dashboards:

- index pattern `oms-audit-*` с полем времени `occurred_at`;
- saved searches для событий, действий и ошибок/результатов;
- dashboard `OMS audit` с тремя saved searches.

Повседневные операции с OpenSearch, диагностика, ISM, Dashboards и восстановление описаны в `platform/docs/OPENSEARCH_RUNBOOK.md`.

## Метрики и алерты

Метрики consumer на порту 8080:

| Метрика | Значение |
| --- | --- |
| `audit_consumer_lag{partition}` | Lag, который consumer считает сам |
| `audit_consumer_messages_total{result}` | Проиндексированные сообщения или сообщения в DLQ |
| `audit_consumer_batch_duration_seconds` | Время обработки пачки |
| `audit_consumer_dlq_total{reason}` | Сообщения DLQ по причине |
| `audit_consumer_opensearch_failures_total` | Пачки, исчерпавшие повторы OpenSearch |
| `audit_consumer_ready` | Готовность цикла consumer |

Kafka-экспортер `kafka-audit-lag-exporter` отдает `kafka_consumergroup_lag{consumergroup="platform.oms-audit",partition=...}`. Эта метрика остается видимой, когда pod consumer остановлен; внутренняя метрика consumer такого не дает.

Алерты в `platform/k8s/prometheus.yaml`:

- метрики consumer отсутствуют или consumer не готов 5 минут;
- lag consumer больше нуля 5 минут;
- рост DLQ;
- ошибки индексации в OpenSearch;
- статус кластера OpenSearch `red`;
- заполнение диска OpenSearch больше 80 процентов;
- JVM heap OpenSearch больше 85 процентов.

Prometheus в этом манифесте не перечитывает rule files автоматически. После изменения правил его нужно перезапустить:

```powershell
kubectl -n oms rollout restart deployment/prometheus
```

## Развертывание в kind

Собрать и загрузить образ consumer:

```powershell
docker build -f platform/audit_consumer/Dockerfile -t oms-audit-consumer:latest platform
kind load docker-image oms-audit-consumer:latest --name oms-cluster
```

Применить компоненты по порядку:

```powershell
kubectl apply -f platform/k8s/kafka-dev.yaml
kubectl apply -f platform/k8s/opensearch-dev.yaml
kubectl apply -f platform/k8s/opensearch-dashboards.yaml
kubectl apply -f platform/k8s/opensearch-init.yaml
kubectl apply -f platform/k8s/audit-consumer.yaml
kubectl apply -f platform/k8s/prometheus.yaml
```

Дождаться workload:

```powershell
kubectl -n oms rollout status statefulset/opensearch --timeout=300s
kubectl -n oms wait --for=condition=complete job/opensearch-init --timeout=300s
kubectl -n oms wait --for=condition=complete job/opensearch-dashboards-init --timeout=300s
kubectl -n oms rollout status deployment/audit-consumer --timeout=300s
```

Init-контейнер `kafka-topics-init` создаёт топики до старта consumer. Первый запуск OpenSearch в kind может занять несколько минут. Init Job OpenSearch сам ждет готовности кластера.

## Проверка

Конфигурация топика:

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-topics.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --describe --topic oms.audit.v1
```

Результат должен показывать 3 партиции, фактор репликации 1, `retention.ms=2592000000`, `cleanup.policy=delete` и `min.insync.replicas=1`.

Готовность и метрики consumer:

```powershell
kubectl -n oms port-forward svc/audit-consumer 8080:8080
curl http://localhost:8080/readyz
curl http://localhost:8080/metrics
```

Сквозной тест:

```powershell
kubectl -n oms delete job audit-consumer-e2e --ignore-not-found
kubectl apply -f platform/k8s/audit-consumer-e2e.yaml
kubectl -n oms wait --for=condition=complete job/audit-consumer-e2e --timeout=300s
kubectl -n oms logs job/audit-consumer-e2e
```

Тест проверяет валидное событие, повторную доставку, `correlation_id=null`, отсутствие обязательного поля и некорректный `trace_id`.

Поиск документа:

```powershell
kubectl -n oms port-forward svc/opensearch 9200:9200
curl "http://localhost:9200/oms-audit/_search?q=audit_id:<audit_id>"
```

Полная проверка цепочки: выполнить ручное действие через admin API OMS3 или OMS4. Действие записывает `audit_outbox`, audit relay публикует событие, а документ должен появиться в `oms-audit-*` не позже 60 секунд.

## Переиндексация (replay)

Replay выполняется сбросом offset consumer group. Используется тот же образ consumer, запись идет в те же дневные индексы.

1. Остановить consumer, чтобы две реплики не обрабатывали одни и те же partitions:

   ```powershell
   kubectl -n oms scale deployment/audit-consumer --replicas=0
   ```

2. Сбросить группу на нужное время или на начало:

   ```powershell
   kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-consumer-groups.sh `
     --bootstrap-server kafka.oms.svc.cluster.local:9092 `
     --group platform.oms-audit `
     --reset-offsets --to-datetime 2026-11-18T00:00:00.000 --topic oms.audit.v1 --execute
   ```

3. Запустить consumer и следить за lag:

   ```powershell
   kubectl -n oms scale deployment/audit-consumer --replicas=1
   kubectl -n oms logs -f deployment/audit-consumer
   ```

4. Убедиться, что `kafka_consumergroup_lag` и `audit_consumer_lag` вернулись к нулю, а `_count` по `oms-audit-*` совпадает с числом уникальных audit ID в окне replay.

Replay не создает дубли, потому что `_id` равен `audit_id`. Если индекс был удален ISM, replay создает его заново с новым сроком хранения 30 дней.

Replay в отдельный индекс не входит в обычную процедуру. Если нужна временная копия, используйте другой префикс индекса и не переключайте на нее alias `oms-audit`.

## Отказ OpenSearch

Когда OpenSearch недоступен:

- consumer повторяет пачку пять раз с backoff;
- после последнего повтора он пишет `opensearch_batch_failed`, оставляет offsets незакоммиченными и завершается;
- Kubernetes перезапускает pod;
- после возврата OpenSearch consumer перечитывает пачку и индексирует ее.

Не сбрасывайте offsets во время такого восстановления. Незакоммиченная пачка остается в Kafka.

## Работа с DLQ

Просмотр DLQ:

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-console-consumer.sh `
  --bootstrap-server kafka.oms.svc.cluster.local:9092 `
  --topic oms.audit.v1.dlq --from-beginning --timeout-ms 10000
```

Каждая запись содержит `audit_event`, `raw_message_base64`, `reason`, `timestamp`, `source_topic`, `source_partition` и `source_offset`.

Consumer не переигрывает DLQ автоматически. Исправьте producer или схему, затем опубликуйте исправленное событие в `oms.audit.v1` с исходным `audit_id`. Документ останется идемпотентным.

## Ресурсы

Dev:

| Компонент | Реплики | CPU | RAM | Диск |
| --- | --- | --- | --- | --- |
| OpenSearch | 1 | 2 | 4 GiB | 50 GiB |
| OpenSearch Dashboards | 1 | 0.5 | 1 GiB | - |
| audit consumer | 1 | 0.5 | 512 MiB | - |

Production:

| Компонент | Реплики | CPU | RAM | Диск |
| --- | --- | --- | --- | --- |
| OpenSearch data node | 3 | 4 | 16 GiB | 200 GiB |
| OpenSearch master node | 3 | 1 | 4 GiB | 20 GiB |
| OpenSearch Dashboards | 2 | 1 | 2 GiB | - |
| audit consumer | 2 | 0.5 | 512 MiB | - |

При размере audit-события 1-3 КиБ и 100 000 событий в сутки дневной объем меньше 300 МиБ без реплик. Тридцать дней с одной репликой остаются значительно ниже оценки 200 GiB на data node. Оценку нужно подтвердить после первого месяца.

## Безопасность

- Dev использует plaintext внутри namespace `oms` и отключает security plugin OpenSearch.
- Production использует TLS для Kafka и OpenSearch. Credentials передаются через Secrets.
- OpenSearch не публикуется через Gateway. NetworkPolicy OpenSearch разрешает доступ только consumer, Dashboards, exporter и init Job.
- Dashboards в dev — сервис ClusterIP. В production он доступен операционному отделу через Gateway API с аутентификацией.
- Consumer не имеет доступа на запись в PostgreSQL OMS.
- Audit-события содержат `actor_name`, но не содержат комментарии и payload problem event.

## Ограничения

- Consumer читает только схему версии 1. При несовместимом изменении схемы нужен новый consumer до переключения producer.
- Неизвестные поля сохраняются в `_source`, но не доступны для поиска, потому что dynamic mapping отключен.
- Интервал ISM и расписание конкретного индекса могут задержать первую проверку удаления на несколько минут; условие 30 дней считается от времени создания индекса.
- Dev-кластер OpenSearch состоит из одного узла с отключенной безопасностью и не является production-шаблоном.
- Правила алертов передаются в Prometheus. Маршрут Alertmanager в эту задачу не входит.

## Тесты

Unit-тесты:

```powershell
cd platform/audit_consumer
..\..\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Unit-тесты покрывают проверку схемы, неизвестные поля, выбор UTC-индекса, bulk `_id`, дубли событий, частичные повторы bulk, исчерпание повторов, payload DLQ, повтор Kafka при `UNKNOWN_TOPIC_OR_PART`, фатальность остальных ошибок Kafka, разбор инвентаря топиков и правило «не коммитить offset при ошибке OpenSearch».

Job интеграционных тестов описан в разделе проверки. Он запускается внутри кластера, потому что Kafka объявляет in-cluster адрес.
