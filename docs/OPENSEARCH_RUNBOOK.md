# Runbook OpenSearch для audit pipeline OMS

## Назначение

Инструкция описывает повседневную работу с OpenSearch, который хранит audit-события OMS3 и OMS4. OpenSearch не является источником истины: он остается в PostgreSQL OMS, а Kafka хранит поток для replay. OpenSearch нужен для поиска, dashboards и хранения 30 дней.

Архитектура и параметры consumer описаны в `platform/docs/AUDIT_PIPELINE.md`.

## Доступ

В dev OpenSearch и Dashboards не публикуются через Gateway. Доступ выполняется через port-forward:

```powershell
kubectl -n oms port-forward svc/opensearch 9200:9200
```

```powershell
kubectl -n oms port-forward svc/opensearch-dashboards 5601:5601
```

OpenSearch: `http://localhost:9200`.

Dashboards: `http://localhost:5601`.

В production OpenSearch остается внутри namespace. Dashboards доступны операционному отделу через Gateway API с аутентификацией; учетные данные выдаются platform team.

## Быстрая проверка состояния

```powershell
curl.exe -s "http://localhost:9200/_cluster/health?pretty"
curl.exe -s "http://localhost:9200/_cat/nodes?v"
curl.exe -s "http://localhost:9200/_cat/indices/oms-audit-*?v&s=index"
curl.exe -s "http://localhost:9200/_cat/aliases/oms-audit?v"
```

Признаки нормальной работы:

- `status` равен `green` или `yellow`; `yellow` допустим в dev из-за одного узла;
- индексы `oms-audit-*` имеют статус `green`;
- alias `oms-audit` указывает на актуальные дневные индексы;
- `unassigned_shards` не растет;
- в логах consumer нет `opensearch_batch_failed`.

Проверка распределения шардов:

```powershell
curl.exe -s "http://localhost:9200/_cat/shards/oms-audit-*?v"
curl.exe -s "http://localhost:9200/_cluster/allocation/explain?pretty"
```

## Индексы, шаблон и alias

Дневной индекс создается consumer по `occurred_at` в UTC: `oms-audit-YYYY.MM.DD`.

Проверить шаблон:

```powershell
curl.exe -s "http://localhost:9200/_index_template/oms-audit-template?pretty"
```

Проверить mapping:

```powershell
curl.exe -s "http://localhost:9200/oms-audit-*/_mapping?pretty"
```

Ожидаемые типы:

| Поле                                                                 | Тип       |
| -------------------------------------------------------------------- | --------- |
| `audit_id`, `event_type`, `service`, `problem_event_id`              | `keyword` |
| `correlation_id`, `trace_id`, `action_id`, `action`, `action_status` | `keyword` |
| `actor_id`, `actor_name`, `from_status`, `to_status`, `result`       | `keyword` |
| `schema_version`                                                     | `integer` |
| `processing_generation`                                              | `long`    |
| `occurred_at`                                                        | `date`    |

Проверить alias:

```powershell
curl.exe -s "http://localhost:9200/_cat/aliases/oms-audit?v"
```

Если alias отсутствует у существующего индекса, его можно добавить вручную:

```powershell
curl.exe -s -X POST "http://localhost:9200/_aliases" `
  -H "Content-Type: application/json" `
  -d '{"actions":[{"add":{"index":"oms-audit-2026.11.18","alias":"oms-audit"}}]}'
```

Для новых индексов alias добавляется шаблоном. Повторный init Job также пытается добавить alias к существующим индексам.

## Поиск

Документ по `audit_id`:

```powershell
curl.exe -s "http://localhost:9200/oms-audit/_doc/<audit_id>?pretty"
```

Поиск по `problem_event_id`:

```powershell
curl.exe -s -X POST "http://localhost:9200/oms-audit/_search?pretty" `
  -H "Content-Type: application/json" `
  -d '{"size":20,"query":{"term":{"problem_event_id":"<problem_event_id>"}},"sort":[{"occurred_at":"desc"}]}'
```

Поиск по `correlation_id` или `trace_id`:

```powershell
curl.exe -s -X POST "http://localhost:9200/oms-audit/_search?pretty" `
  -H "Content-Type: application/json" `
  -d '{"query":{"term":{"trace_id":"4bf92f3577b34da6a3ce929d0e0e4736"}}}'
```

Действия оператора:

```powershell
curl.exe -s -X POST "http://localhost:9200/oms-audit/_search?pretty" `
  -H "Content-Type: application/json" `
  -d '{"query":{"bool":{"filter":[{"term":{"actor_id":"operations"}},{"term":{"service":"OMS3"}}]}},"sort":[{"occurred_at":"desc"}]}'
```

События за интервал:

```powershell
curl.exe -s -X POST "http://localhost:9200/oms-audit/_search?pretty" `
  -H "Content-Type: application/json" `
  -d '{"query":{"range":{"occurred_at":{"gte":"2026-11-18T00:00:00Z","lt":"2026-11-19T00:00:00Z"}}},"sort":[{"occurred_at":"desc"}]}'
```

Агрегация по сервисам и действиям:

```powershell
curl.exe -s -X POST "http://localhost:9200/oms-audit/_search?pretty" `
  -H "Content-Type: application/json" `
  -d '{"size":0,"aggs":{"by_service":{"terms":{"field":"service"}},"by_action":{"terms":{"field":"action"}}}}'
```

Правила поиска:

- поля с типом `keyword` ищутся точным значением, регистр и пробелы важны;
- `occurred_at` задается в UTC;
- комментарий и payload problem event в индексе отсутствуют;
- неизвестные поля доступны в `_source`, но не индексируются из-за `dynamic: false`;
- для проверки нескольких значений используйте `terms`, для диапазона — `range`.

## Dashboards

Сохраненные объекты (saved objects):

- index pattern `oms-audit-*`, time field `occurred_at`;
- saved search `OMS audit events`;
- saved search `OMS audit actions`;
- saved search `OMS audit errors and results`;
- dashboard `OMS audit`.

Проверить наличие dashboard:

```powershell
curl.exe -s -H "osd-xsrf: true" `
  "http://localhost:5601/api/saved_objects/_find?type=dashboard&search=OMS"
```

Если saved objects потеряны, повторно запустить init Job:

```powershell
kubectl -n oms delete job opensearch-dashboards-init --ignore-not-found
kubectl apply -f platform/k8s/opensearch-init.yaml
kubectl -n oms wait --for=condition=complete job/opensearch-dashboards-init --timeout=300s
```

Job импортирует объекты с `overwrite=true`. Перед повторным применением Job нужно удалить: Kubernetes не позволяет менять шаблон существующего Job.

## ISM и хранение 30 дней

Политика `oms-audit-30d` удаляет индекс через 30 дней после создания. Проверка:

```powershell
curl.exe -s "http://localhost:9200/_plugins/_ism/explain/oms-audit-*?pretty&show_policy=true"
curl.exe -s "http://localhost:9200/_plugins/_ism/policies/oms-audit-30d?pretty"
```

Для индексов `oms-audit-*` ожидается `policy_id=oms-audit-30d` и `enabled=true`.

Проверка удаления на временной политике:

1. Создать временную политику с `min_index_age: 1m`:

   ```powershell
   curl.exe -s -X PUT "http://localhost:9200/_plugins/_ism/policies/oms-audit-retention-test-1m" `
     -H "Content-Type: application/json" `
     -d '{"policy":{"description":"temporary retention test","default_state":"hot","states":[{"name":"hot","actions":[],"transitions":[{"state_name":"delete","conditions":{"min_index_age":"1m"}}]},{"name":"delete","actions":[{"delete":{}}],"transitions":[]}],"ism_template":[{"index_patterns":["oms-audit-retention-test"],"priority":200}]}}'
   ```

2. Создать тестовый индекс:

   ```powershell
   curl.exe -s -X PUT "http://localhost:9200/oms-audit-retention-test" `
     -H "Content-Type: application/json" `
     -d '{"settings":{"number_of_shards":1,"number_of_replicas":0}}'
   ```

3. Если основной шаблон успел подключить политику `oms-audit-30d`, снять ее и подключить временную:

   ```powershell
   curl.exe -s -X POST "http://localhost:9200/_plugins/_ism/remove/oms-audit-retention-test"
   curl.exe -s -X POST "http://localhost:9200/_plugins/_ism/add/oms-audit-retention-test" `
     -H "Content-Type: application/json" `
     -d '{"policy_id":"oms-audit-retention-test-1m"}'
   ```

4. Убедиться, что управление включено:

   ```powershell
   curl.exe -s -X PUT "http://localhost:9200/oms-audit-retention-test/_settings" `
     -H "Content-Type: application/json" `
     -d '{"index":{"plugins":{"index_state_management":{"auto_manage":true}}}}'
   ```

5. Для ускорения проверки уменьшить интервал ISM:

   ```powershell
   curl.exe -s -X PUT "http://localhost:9200/_cluster/settings" `
     -H "Content-Type: application/json" `
     -d '{"transient":{"plugins.index_state_management.job_interval":1}}'
   ```

6. Дождаться удаления индекса. ISM проверяет индекс по расписанию, поэтому первая проверка может занять до нескольких минут:

   ```powershell
   curl.exe -s "http://localhost:9200/oms-audit-retention-test"
   ```

   Ожидается HTTP `404`.

7. Удалить временную политику и вернуть настройку интервала:

   ```powershell
   curl.exe -s -X DELETE "http://localhost:9200/_plugins/_ism/policies/oms-audit-retention-test-1m"
   curl.exe -s -X PUT "http://localhost:9200/_cluster/settings" `
     -H "Content-Type: application/json" `
     -d '{"transient":{"plugins.index_state_management.job_interval":null}}'
   ```

Если временный индекс остался, удалить его:

```powershell
curl.exe -s -X DELETE "http://localhost:9200/oms-audit-retention-test"
```

Повторный запуск init Job не обновляет существующую ISM-политику: API возвращает `409`, и Job считает это нормальным состоянием. Для изменения политики удалите ее и создайте заново либо обновите через API платформы.

## Replay и восстановление

Replay audit-событий описан в `platform/docs/AUDIT_PIPELINE.md`: consumer останавливается, offset consumer group сбрасывается, consumer запускается снова. Повторная индексация не создает дубли, потому что `_id=audit_id`.

Если индекс уже удален ISM, replay создает его заново по шаблону. У нового индекса будет новый срок хранения 30 дней.

Replay в отдельный индекс для проверки:

1. Используйте другой префикс, например `oms-audit-replay-YYYY.MM.DD`.
2. Не переключайте alias `oms-audit` на копию.
3. После проверки удалите копию.

## Диагностика

| Симптом                                         | Проверка                                                               | Действие                                                                       |
| ----------------------------------------------- | ---------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| Документы не появляются                         | `kubectl -n oms logs deploy/audit-consumer`, `kafka_consumergroup_lag` | Проверить consumer, Kafka и готовность                                         |
| Consumer завершился с `opensearch_batch_failed` | Логи consumer, доступность `:9200`                                     | Восстановить OpenSearch; offset не сбрасывать                                  |
| Индекс не создается                             | `_cat/indices/oms-audit-*`, mapping, шаблон                            | Проверить шаблон, права и ошибки bulk в логах                                  |
| Документ не находится по полю                   | mapping, тип поля, регистр                                             | Для `keyword` искать точное значение; неизвестные поля не индексируются        |
| Alias отсутствует                               | `_cat/aliases/oms-audit`                                               | Добавить alias вручную или повторить init Job                                  |
| Кластер `yellow`                                | `_cat/shards`, число узлов                                             | В dev это нормально для одного узла; проверить unassigned shards               |
| Кластер `red`                                   | `_cluster/allocation/explain`, диск, JVM                               | Освободить диск, проверить primary shards, при необходимости восстановить узел |
| ISM не удаляет индекс                           | `_plugins/_ism/explain`, `auto_manage`, `min_index_age`                | Включить `auto_manage`, проверить расписание и время создания                  |
| Bulk идет медленно                              | `_nodes/stats`, heap, disk, thread pool                                | Проверить heap и диск, не включать `refresh=true` без необходимости            |
| Dashboards пустые                               | index pattern, time field, alias                                       | Проверить `oms-audit-*` и `occurred_at`, переимпортировать saved objects       |
| `401` или `403` в production                    | Secret, TLS, пользователь                                              | Проверить credentials и CA, выданные platform team                             |

## Метрики

OpenSearch exporter отдает:

```powershell
kubectl -n oms port-forward svc/opensearch-exporter 9114:9114
curl.exe -s http://localhost:9114/metrics
```

Ключевые метрики:

- `elasticsearch_cluster_health_status{color="red"}`;
- `elasticsearch_filesystem_data_free_bytes` и `elasticsearch_filesystem_data_size_bytes`;
- `elasticsearch_jvm_memory_used_bytes{area="heap"}` и `elasticsearch_jvm_memory_max_bytes{area="heap"}`;
- `elasticsearch_indices_docs`, `elasticsearch_indices_store_size_bytes`;
- `elasticsearch_cluster_health_unassigned_shards`.

Алерты Prometheus:

```powershell
kubectl -n oms port-forward svc/prometheus 9090:9090
curl.exe -s "http://localhost:9090/api/v1/rules"
```

## Обслуживание

- Изменение шаблона или ISM: обновить `platform/k8s/opensearch-init.yaml`, удалить Job `opensearch-init` и применить манифест заново.

- Изменение Dashboards: обновить `saved_objects.ndjson` в ConfigMap, удалить `opensearch-dashboards-init` и применить Job заново.

- Изменение количества реплик индекса: задать `OPENSEARCH_INDEX_REPLICAS` в init Job. В dev `0`, в production `1`.

- Перезапуск Dashboards:

  ```powershell
  kubectl -n oms rollout restart deployment/opensearch-dashboards
  ```

- Перезапуск exporter:

  ```powershell
  kubectl -n oms rollout restart deployment/opensearch-exporter
  ```

- Snapshot в dev не настроен. Для production рекомендуется snapshot repository и проверка восстановления; это выходит за рамки 30-дневного retention.

## Безопасность

- В dev security plugin отключен, трафик plaintext внутри namespace.
- В production используются TLS, пользователи и Secrets.
- OpenSearch не публикуется через Gateway.
- NetworkPolicy разрешает доступ к OpenSearch только consumer, Dashboards, exporter и init Job.
- Dashboards в production закрыты аутентификацией в Gateway API.
- Не включайте прямой внешний доступ к `:9200` и не выдавайте учетные данные consumer другим сервисам.
