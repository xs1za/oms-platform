# Эксплуатация и диагностика OMS в Kubernetes

Документ дополняет `platform/docs/K8S_FULL_SETUP.md`. Развёртывание, смена секретов, полная очистка, быстрый старт и правила остановки остаются в основной инструкции. Здесь собраны повседневные операции, проверки API и сети, работа с постоянными данными и диагностика.

Все команды выполняются из `D:\ProjectsDocker\extrawork` в PowerShell. Если не указано иное, используется context `kind-oms-cluster` и namespace `oms`.

## 1. Управление Kubernetes и kind

### 1.1. Kubernetes context

Посмотреть context:

```powershell
kubectl config get-contexts
kubectl config current-context
```

Выбрать kind context:

```powershell
kubectl config use-context kind-oms-cluster
```

### 1.2. kind cluster

Посмотреть clusters:

```powershell
kind get clusters
```

Создать cluster:

```powershell
kind create cluster --config platform/k8s/kind-cluster.yaml
kubectl config use-context kind-oms-cluster
```

Полный порядок создания с каталогами данных и проверкой mounts — в `K8S_FULL_SETUP.md`, разделы 3.1 и 3.4.

Остановить kind node container без удаления кластера:

```powershell
docker stop oms-cluster-control-plane
```

Перед остановкой node корректно завершите workloads: порядок описан в `K8S_FULL_SETUP.md`, раздел 7.1. Возврат workloads после запуска node — раздел 7.2.

Запустить kind node container после остановки:

```powershell
docker start oms-cluster-control-plane
kubectl config use-context kind-oms-cluster
kubectl get nodes
```

Удалить cluster полностью:

```powershell
kind delete cluster --name oms-cluster
```

Перед удалением сохраните секреты по `K8S_FULL_SETUP.md`, раздел 4.4, если они нужны после пересоздания.

### 1.3. Namespace и deployments

Создать или обновить namespace:

```powershell
kubectl apply -f platform/k8s/namespace.yaml
```

Посмотреть ресурсы namespace:

```powershell
kubectl -n oms get all
kubectl -n oms get deployments
```

Остановить все Deployment в namespace:

```powershell
kubectl -n oms scale deployment --all --replicas=0
```

Команда не останавливает StatefulSet `kafka` и `opensearch` и DaemonSet `prometheus-node-exporter`. Для полной остановки используйте порядок из `K8S_FULL_SETUP.md`, раздел 7.1.

Запустить все Deployment обратно:

```powershell
kubectl -n oms scale deployment --all --replicas=1
kubectl -n oms wait --for=condition=available deployment --all --timeout=300s
```

Перезапустить все Deployment:

```powershell
kubectl -n oms rollout restart deployment --all
kubectl -n oms rollout status deployment --all --timeout=300s
```

### 1.4. Отдельные OMS-сервисы

Перезапустить один сервис:

```powershell
kubectl -n oms rollout restart deployment/oms1
kubectl -n oms rollout status deployment/oms1
```

Остановить один сервис:

```powershell
kubectl -n oms scale deployment/oms1 --replicas=0
```

Запустить один сервис:

```powershell
kubectl -n oms scale deployment/oms1 --replicas=1
kubectl -n oms rollout status deployment/oms1
```

Удалить текущий pod сервиса, чтобы Kubernetes создал новый:

```powershell
kubectl -n oms delete pod -l app=oms1
```

Примеры для остальных сервисов:

```powershell
kubectl -n oms rollout restart deployment/oms2
kubectl -n oms rollout restart deployment/oms3
kubectl -n oms rollout restart deployment/oms4
kubectl -n oms rollout restart deployment/oms5
```

### 1.5. Обновить образ сервиса после изменения кода

Пересобрать образ, загрузить его в kind node и перезапустить deployment:

```powershell
docker build -t oms1:latest .\OMS1
kind load docker-image oms1:latest --name oms-cluster
kubectl -n oms rollout restart deployment/oms1
kubectl -n oms rollout status deployment/oms1
```

Аналогично для остальных сервисов, например OMS2:

```powershell
docker build -t oms2:latest .\OMS2
kind load docker-image oms2:latest --name oms-cluster
kubectl -n oms rollout restart deployment/oms2
```

`kind load docker-image` не сообщает об ошибке, если в node уже был образ с тем же тегом от прошлой сборки. Проверить соответствие можно скриптом:

```powershell
.\platform\scripts\compare-kind-images.ps1
```

## 2. Инфраструктура и UI

### 2.1. Kafka

Применить Kafka manifest:

```powershell
# Только при обновлении кластера, где Kafka ещё была Deployment.
# На новом кластере команда не нужна и ничего не удалит.
kubectl -n oms delete deployment/kafka --ignore-not-found
kubectl apply -f platform/k8s/kafka-dev.yaml
```

Kafka — StatefulSet с PVC `data-kafka-0`. Если в кластере остался старый Deployment `kafka`, удалите его до apply: Service не должен одновременно выбирать pod-ы Deployment и StatefulSet. Данные старого pod в `/tmp` не переносятся; топики пересоздаёт init-контейнер audit-consumer.

PVC `data-kafka-0` привязывается к статическому PV `kafka-data-pv` ёмкостью 5Gi. Данные лежат на host в `.runtime\kafka-data` и переживают рестарт pod и пересоздание kind-кластера. Если кластер создан до INFRA-OPS-0010 и PVC использует StorageClass `standard`, выполните перенос из раздела 7.7.

Перезапустить Kafka:

```powershell
kubectl -n oms rollout restart statefulset/kafka
kubectl -n oms rollout status statefulset/kafka
```

Остановить Kafka:

```powershell
kubectl -n oms scale statefulset/kafka --replicas=0
```

Запустить Kafka:

```powershell
kubectl -n oms scale statefulset/kafka --replicas=1
kubectl -n oms rollout status statefulset/kafka
```

Проверить pod, PVC, PV и service:

```powershell
kubectl -n oms get pods -l app=kafka
kubectl -n oms get pvc data-kafka-0
kubectl -n oms get pv kafka-data-pv
kubectl -n oms get svc kafka
kubectl -n oms logs statefulset/kafka --tail=100
```

Ожидаемо: PVC `data-kafka-0` в статусе `Bound`, PV `kafka-data-pv` в статусе `Bound`, `storageClassName=kafka-local`, `reclaimPolicy=Retain`.

### 2.2. Kafka UI через AKHQ

Применить AKHQ manifest:

```powershell
kubectl apply -f platform/k8s/kafka-ui.yaml
```

Проверить deployment и service:

```powershell
kubectl -n oms rollout status deployment/akhq
kubectl -n oms get pods -l app=akhq
kubectl -n oms get svc akhq
```

AKHQ подключается к Kafka service `kafka:9092`. Через Gateway UI доступен по адресу `http://kafka.oms.local`.

### 2.3. RabbitMQ Management UI

RabbitMQ использует image `rabbitmq:3.13-management`, management UI встроен в pod и открыт на service port `15672`.

Проверить service:

```powershell
kubectl -n oms get svc rabbitmq
```

Через Gateway UI доступен по адресу `http://rabbitmq.oms.local`.

Локальные credentials по умолчанию:

```text
user: oms
password: oms
```

RabbitMQ использует PVC `rabbitmq-data` ёмкостью 2Gi, смонтированный в `/var/lib/rabbitmq`. Deployment использует стратегию `Recreate`, потому что том RWO. Имя узла зафиксировано через `RABBITMQ_NODENAME=rabbit@localhost`, иначе RabbitMQ меняет каталог Mnesia при смене имени pod и очередь не переживает рестарт.

Проверить PVC, стратегию и имя узла:

```powershell
kubectl -n oms get pvc rabbitmq-data
kubectl -n oms get deploy rabbitmq -o jsonpath='{.spec.strategy.type}{"\n"}'
kubectl -n oms exec deployment/rabbitmq -- printenv RABBITMQ_NODENAME
```

Ожидаемо: PVC `Bound`, стратегия `Recreate`, `rabbit@localhost`.

Проверка сохранности очереди после рестарта pod описана в разделе 7.4. Для одного брокера фиксированного имени `rabbit@localhost` достаточно. Кластеризация нескольких брокеров требует StatefulSet с per-pod nodename и вынесена в backlog.

### 2.4. Mailhog

Mailhog использует PVC `mailhog-data` ёмкостью 1Gi, смонтированный в `/maildir`:

```text
MH_STORAGE=maildir
MH_MAILDIR_PATH=/maildir
```

Deployment использует стратегию `Recreate`. После рестарта pod письма остаются доступны в интерфейсе и через HTTP API.

Проверить PVC, переменные и mount:

```powershell
kubectl -n oms get pvc mailhog-data
kubectl -n oms get deploy mailhog -o jsonpath='{.spec.strategy.type}{"\n"}'
kubectl -n oms exec deployment/mailhog -- printenv MH_STORAGE MH_MAILDIR_PATH
kubectl -n oms exec deployment/mailhog -- df -h /maildir
```

Ожидаемо: PVC `Bound`, стратегия `Recreate`, `MH_STORAGE=maildir`, `MH_MAILDIR_PATH=/maildir`, `/maildir` смонтирован на PVC.

PVC Mailhog использует StorageClass `standard` и переживает рестарт pod, но не удаление kind-кластера.

### 2.5. Prometheus и метрики для Freelens

Установка OpenLens/Freelens, подключение к kubeconfig и настройка источника Prometheus описаны в `platform/docs/OPENLENS_GUIDE.md`.

Применить Prometheus manifest:

```powershell
kubectl apply -f platform/k8s/prometheus.yaml
```

Установка `metrics-server` и обязательный patch его args описаны в `K8S_FULL_SETUP.md`, раздел 3.7. При рестарте кластера `metrics-server` обычно сохраняется и переустановки не требует. Manifest применяют заново, если deployment отсутствует, `kubectl top` не работает или выполняется обновление версии. После любого `kubectl apply` нужен повторный patch: apply возвращает args из манифеста и удаляет `--kubelet-insecure-tls`. Команды и проверка — `K8S_FULL_SETUP.md`, раздел 7.2.3.

PVC `prometheus-data` привязан к статическому PV `prometheus-data-pv` ёмкостью 5Gi. TSDB лежит на host в `.runtime\prometheus-data` и переживает рестарт pod и пересоздание kind-кластера. Если кластер создан до INFRA-OPS-0010 и PVC использует StorageClass `standard`, выполните перенос из раздела 7.7.

Проверить deployments и service:

```powershell
kubectl -n oms get pvc prometheus-data
kubectl -n oms get pv prometheus-data-pv
kubectl -n oms get deployment prometheus kube-state-metrics
kubectl -n oms rollout status deployment/prometheus
kubectl -n oms rollout status deployment/kube-state-metrics
kubectl -n oms get svc prometheus prometheus-server kube-state-metrics prometheus-node-exporter
kubectl -n oms rollout status daemonset/prometheus-node-exporter
kubectl -n kube-system rollout status deployment/metrics-server
kubectl top nodes
kubectl top pods -A
```

Проверить targets Prometheus через Gateway: `http://prometheus.oms.local/targets`.

Проверить readiness:

```powershell
curl.exe http://prometheus.oms.local/-/ready
```

Проверить наличие метрик состояния workloads:

```text
kube_pod_status_phase
kube_deployment_status_replicas_available
```

Проверить доступность Prometheus для Freelens через Kubernetes API proxy:

```powershell
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/-/ready"
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=up"
```

Проверить CPU/RAM метрики и совместимые Lens labels:

```powershell
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=node_cpu_seconds_total"
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=container_cpu_usage_seconds_total%7Bpod_name%21%3D%22%22%2Ccontainer_name%21%3D%22%22%7D"
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=container_memory_working_set_bytes%7Bpod_name%21%3D%22%22%2Ccontainer_name%21%3D%22%22%7D"
```

Если графики Cluster CPU/Memory в Freelens пустые или в логах есть `Metrics not available`, проверьте DaemonSet node-exporter и его endpoints:

```powershell
kubectl -n oms get ds prometheus-node-exporter
kubectl -n oms get pods -l app=prometheus-node-exporter
kubectl -n oms get endpointslice -l kubernetes.io/service-name=prometheus-node-exporter
```

Если DaemonSet не найден (`NotFound`) или в `ENDPOINTS` стоит `<none>`, примените manifest заново:

```powershell
kubectl apply -f platform/k8s/prometheus.yaml
kubectl -n oms rollout status daemonset/prometheus-node-exporter --timeout=180s
kubectl -n oms get endpointslice -l kubernetes.io/service-name=prometheus-node-exporter
```

Причина обычно одна: `prometheus-node-exporter` — DaemonSet, и он не восстанавливается командой `kubectl -n oms scale deployment --all`. После полной остановки кластера его нужно применять отдельно, как описано в `K8S_FULL_SETUP.md`, раздел 7.2.5.

Проверить, что Prometheus действительно получает метрики узла:

```powershell
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=count(node_cpu_seconds_total)"
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=count(node_memory_MemTotal_bytes)"
```

Пустой `result: []` означает, что Prometheus не видит node-exporter, даже если pod в состоянии `Running`. Для single-node kind-кластера `count(node_memory_MemTotal_bytes)` должен вернуть `1`.

`kubectl top nodes` и `kubectl top pods` проверяют только `metrics-server`. Они не подтверждают, что Prometheus получает метрики для графиков Freelens.

Настройки источника Prometheus в Freelens и подключение к kubeconfig описаны в `platform/docs/OPENLENS_GUIDE.md`. Адрес источника — `oms/prometheus-server:80`, path prefix пустой, HTTPS выключен, метод `GET`.

### 2.6. Kafka topics и проверка

Topics создаёт init-контейнер `kafka-topics-init` в pod audit-consumer. Инвентарь топиков лежит в ConfigMap `kafka-topics-init` из `platform/k8s/kafka-dev.yaml`, а скрипт `init_topics.py` входит в образ `oms-audit-consumer`. Init-контейнер ждёт доступности брокера, создаёт отсутствующие topics, увеличивает число партиций до требуемого и применяет topic-level настройки. Существующие topics не удаляются; отсутствующие создаются заново.

| Topic | Партиции | Назначение |
| --- | --- | --- |
| `auth.user_logged_in` | 1 | вход пользователя |
| `auth.service_token_issued` | 1 | выдача service token |
| `employee.created` | 1 | создание сотрудника OMS2 |
| `notification.email_status` | 1 | результат отправки письма |
| `report.requested`, `report.cancelled` | 1 | жизненный цикл отчёта |
| `operations.client_created` | 1 | создание клиента OMS5 |
| `operations.performer.created`, `operations.performer.updated` | 1 | изменения исполнителя |
| `operations.performer.v1` | 3 | факты воронки исполнителя |
| `operations.shift.created` | 1 | создание смены |
| `operations.shift.status_changed` | 3 | смена статуса смены |
| `operations.shift.offer_campaign_created` | 1 | кампания офферов |
| `operations.shift.offer_sent`, `offer_viewed`, `offer_declined`, `offer_won`, `offer_lost` | 1 | жизненный цикл оффера |
| `operations.shift.performer_assigned` | 1 | назначение исполнителя |
| `operations.shift.closed` | 1 | закрытие смены |
| `operations.timesheet.submitted` | 1 | отправка табеля |
| `people.access.v1` | 3 | события доступа |
| `people.performer.v1` | 3 | снимок профиля исполнителя |
| `oms.audit.v1`, `oms.audit.v1.dlq` | 3 | audit pipeline, см. `AUDIT_PIPELINE.md` |

Topic `operations.performer.v1` публикует OMS5, читает OMS2 в consumer group `oms2.operations.performer`.

| Параметр | Значение |
| --- | --- |
| Партиции | 3 |
| Replication factor | 1 (dev) |
| `cleanup.policy` | `delete` |
| `retention.ms` | `604800000` (7 суток) |
| Ключ сообщения | `person_id` десятичной строкой |
| Compact | не включён |

Ключ `person_id` держит все факты одного исполнителя в одной партиции. Порядок сообщений не важен: OMS2 дедуплицирует по `event_id` и `assignment_id`, `aggregate_version` в этом потоке отсутствует. Этим поток отличается от `people.performer.v1`, где передаётся версия агрегата.

Типы событий:

- `operations.shift.assigned` — исполнитель принял предложение, назначение записано;
- `operations.shift.completed` — смена завершена (`close_reason=paid` или заполнен `assignment.completed_at`), а также закрыта без клиентского табеля с `failure_reason=client_timesheet_missing` и `completion_basis=client_timesheet_missing`; назначение при этом остаётся `completed`.

Проверить параметры topic:

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-topics.sh `
  --bootstrap-server localhost:9092 `
  --describe --topic operations.performer.v1
```

Ожидаемый вывод содержит `PartitionCount: 3`, `ReplicationFactor: 1`, `retention.ms=604800000`, `cleanup.policy=delete`.

Проверить, что два сообщения с одним `person_id` попадают в одну партицию:

```powershell
@(
  '1042:{"shift_id":"a"}'
  '1042:{"shift_id":"b"}'
) | kubectl -n oms exec -i statefulset/kafka -- /opt/kafka/bin/kafka-console-producer.sh `
  --bootstrap-server localhost:9092 `
  --topic operations.performer.v1 `
  --property parse.key=true `
  --property key.separator=:
```

Прочитать topic и вывести ключ и партицию:

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-console-consumer.sh `
  --bootstrap-server localhost:9092 `
  --topic operations.performer.v1 `
  --from-beginning `
  --property print.key=true `
  --property print.partition=true `
  --max-messages 2
```

Обе строки должны иметь одинаковый номер партиции.

Повторная инициализация. Init-контейнер запускается при каждом старте pod audit-consumer, поэтому достаточно перезапустить deployment:

```powershell
kubectl -n oms rollout restart deployment/audit-consumer
kubectl -n oms rollout status deployment/audit-consumer --timeout=300s
```

После повторного запуска число партиций не меняется, сообщения остаются в topic.

Если Kafka поднимается долго, init-контейнер остаётся в `Init:0/1` и повторяет подключение каждые 5 секунд. Проверить прогресс:

```powershell
kubectl -n oms logs deployment/audit-consumer -c kafka-topics-init
```

Недоступный брокер не приводит к падению: init-контейнер ждёт его в цикле подключения. Ошибкой завершаются отказ в создании topic и ошибка применения конфигурации. Логи содержат имя topic и применённую настройку.

## 3. Gateway API и Envoy Gateway

Первичная установка при развёртывании с нуля описана в `K8S_FULL_SETUP.md`, разделы 3.6 и 3.12. Ниже — обновление, перезапуск, остановка и проверки на работающем кластере.

Установить или обновить Envoy Gateway и CRD:

```powershell
kubectl apply --server-side -f https://github.com/envoyproxy/gateway/releases/download/latest/install.yaml
kubectl wait -n envoy-gateway-system --for=condition=Available deployment/envoy-gateway --timeout=300s
```

Применить Gateway, маршруты и CORS:

```powershell
kubectl apply -f platform/k8s/gateway/
kubectl wait -n oms --for=condition=Programmed gateway/oms-gateway --timeout=300s
```

Перезапустить контроллер Gateway:

```powershell
kubectl -n envoy-gateway-system rollout restart deployment/envoy-gateway
kubectl -n envoy-gateway-system rollout status deployment/envoy-gateway
```

Остановить контроллер Gateway:

```powershell
kubectl -n envoy-gateway-system scale deployment/envoy-gateway --replicas=0
```

Запустить контроллер Gateway:

```powershell
kubectl -n envoy-gateway-system scale deployment/envoy-gateway --replicas=1
kubectl -n envoy-gateway-system rollout status deployment/envoy-gateway
```

Проверить маршрутизацию:

```powershell
kubectl -n envoy-gateway-system get pods,svc
kubectl get gatewayclass eg
kubectl -n oms get gateway,httproute,securitypolicy
kubectl -n oms get httproute oms-api oms-api-anonymous oms-ops
curl.exe http://api.oms.test/health
curl.exe http://prometheus.oms.local/-/ready
curl.exe -i http://kafka.oms.local
curl.exe http://rabbitmq.oms.local
curl.exe http://mailhog.oms.local
```

Проверить CORS:

```powershell
curl.exe -i -X OPTIONS -H "Host: ops.oms.test" -H "Origin: http://localhost:8088" -H "Access-Control-Request-Method: POST" http://localhost/oms1/health
```

Ожидаемо в ответе: `access-control-allow-origin: http://localhost:8088`, `access-control-allow-credentials: true`.

Устройство Gateway API, порядок установки и удаления описаны в `platform/docs/GATEWAY_API.md`.

## 4. Проверка API и UI

### 4.1. Health, liveness и readiness

Операционные health-проверки доступны на `ops.oms.test` под префиксом `/omsN`. Публичный `api.oms.test/health` обслуживает только OMS1, поэтому для проверки всех сервисов он не подходит.

Проверить health, liveness и readiness OMS1–OMS5:

```powershell
foreach ($n in 1..5) {
    $service = "oms$n"
    foreach ($path in "health", "health/live", "health/ready") {
        curl.exe -s -o NUL -w "$service $path %{http_code}`n" "http://ops.oms.test/$service/$path"
    }
}
```

Ожидаемо: каждый вызов печатает `200`. Ответ `503` означает, что сервис не видит БД или Kafka; у OMS1 дополнительно проверяется JWT signing key, у OMS2 — ключи персональных данных.

Оба варианта URL работают во всех сервисах без редиректа: `/health` и `/health/`, `/health/live` и `/health/live/`, `/health/ready` и `/health/ready/`. В командах выше используется единый стиль без слэша на конце.

`curl.exe` обязателен: в PowerShell `curl` — это алиас `Invoke-WebRequest`, и `-w "%{http_code}"` с ним не работает.

### 4.2. Вспомогательные UI

```powershell
curl.exe http://prometheus.oms.local/-/ready
curl.exe -i http://kafka.oms.local
curl.exe http://rabbitmq.oms.local
curl.exe http://mailhog.oms.local
```

`kafka.oms.local` отвечает `307 Temporary Redirect` на `/ui`: пустое тело без `-i` или `-L` — это нормально. `smtp: not_checked` в readiness OMS4 тоже нормально, SMTP не входит в readiness-проверку.

Проверить Django admin OMS2:

```powershell
curl.exe -s -o NUL -w "%{http_code}`n" -H "Host: ops.oms.test" http://127.0.0.1/oms2/admin/
```

Ожидаемо: `302` (редирект на `/oms2/admin/login/`). Если получен `000`, Gateway ещё не применён: проверьте `kubectl -n oms get gateway,httproute` и `kubectl -n envoy-gateway-system get svc`.

Проверить статику Django admin:

```powershell
curl.exe -s -o NUL -w "%{http_code}`n" -H "Host: ops.oms.test" http://127.0.0.1/oms2/static/admin/css/base.css
```

Ожидаемо: `200`. Без маршрута `/oms2/static` страница входа открывается без CSS и JS.

### 4.3. OMS1 auth

Проверить health:

```powershell
curl.exe http://api.oms.test/health
```

Получить пользовательский JWT. Пароль `admin` задаётся переменной `ADMIN_INITIAL_PASSWORD` в `.env.k8s.oms1`; сочетание `admin/admin` работает только на пустой базе с дефолтным seed.

```powershell
$adminPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^ADMIN_INITIAL_PASSWORD=' }) -replace '^ADMIN_INITIAL_PASSWORD=', ''
$body = @{username="admin";password=$adminPassword} | ConvertTo-Json -Compress
$token = (curl.exe -s -X POST http://api.oms.test/v1/auth/token -H "Content-Type: application/json" -d $body | ConvertFrom-Json).access_token
$token
```

Ответ содержит `access_token`, `token_type` и `expires_at`; поля `expires_in` нет. Токен действует один час.

Все маршруты `/v1/...` на `api.oms.test`, кроме `/v1/auth/token`, `/v1/shift-offers` и `/health`, защищены JWT policy Gateway. Запрос без `Authorization: Bearer $token` получает `401` с телом `Jwt is missing` ещё до обращения к сервису. Переменная `$token` живёт в текущей сессии PowerShell.

### 4.4. OMS2 employee

OMS2 API требует пользовательский JWT в заголовке `Authorization`. Публичные пути версионированы: `http://api.oms.test/v1/...`.

Создание person требует роль `administrator` и обязательный заголовок `Idempotency-Key` в формате UUID:

```powershell
$person = @{surname="Иванов";firstname="Иван";patronymic="Иванович";gender="M"} | ConvertTo-Json -Compress
curl.exe -s -i -X POST http://api.oms.test/v1/people -H "Content-Type: application/json" -H "Authorization: Bearer $token" -H "Idempotency-Key: $([guid]::NewGuid())" -d $person
```

Ожидаемо: `201 Created`. Допустимые значения `gender`: `M`, `F`, `U`. Повтор с тем же `Idempotency-Key` возвращает сохранённый ответ, а не создаёт второй person.

### 4.5. OMS3 reports

OMS3 принимает только отчёт `shifts`; поля называются `reportType` и `filter` (camelCase). Отчёт `employee_summary` в текущей версии не реализован и останется в статусе `queued`.

```powershell
$report = @{reportType="shifts";filter=@{startsAtFrom="2026-01-01T00:00:00Z";startsAtTo="2026-01-31T23:59:59Z"}} | ConvertTo-Json -Compress -Depth 5
curl.exe -s -i -X POST http://api.oms.test/v1/report-tasks -H "Content-Type: application/json" -H "Authorization: Bearer $token" -d $report
```

Ожидаемо: `202 Accepted`, заголовок `Location: /v1/report-tasks/<task_id>` и `retry-after: 5`. Статус задачи проверять через `GET /v1/report-tasks/<task_id>`.

### 4.6. OMS4 notifications

```powershell
curl.exe -s -X POST http://api.oms.test/v1/notifications/email -H "Content-Type: application/json" -H "Authorization: Bearer $token" -d '{"to":"user@example.com","subject":"Test","body":"Test message"}'
```

Ожидаемо: `200 OK`. Очередь `oms4.email.send` разбирает `oms4-email-worker`, письмо появляется в MailHog UI `http://mailhog.oms.local` (или `http://localhost:8025` после `kubectl -n oms port-forward service/mailhog 8025:8025`).

### 4.7. OMS5 operations

```powershell
curl.exe -s -X POST http://api.oms.test/v1/clients -H "Content-Type: application/json" -H "Authorization: Bearer $token" -d '{"name":"ООО Клиент","external_id":"CLIENT-0001"}'
```

Ожидаемо: `201 Created`. OMS5 требует пользовательский JWT с ролью `manager`, `supervisor` или `administrator`; Gateway проверяет JWT до маршрутизации.

### 4.8. Postman

В проекте есть две коллекции:

```text
platform/contracts/postman_oms_public_collection.json
platform/contracts/postman_oms_ops_collection.json
```

Обе коллекции используют URL Gateway:

```text
api_base_url = http://api.oms.test   # public collection
ops_base_url = http://ops.oms.test   # ops collection
```

Публичные запросы находятся в public collection, операторские — в ops collection. Коллекции собираются из service-owned `api/openapi.yaml` генератором `platform/scripts/generate_openapi_bundles.py`. Полный workflow, состав bundles и правила изменения контрактов: `platform/docs/POSTMAN_OPENAPI_WORKFLOW.md`. Версионирование API и коммиты в несколько репозиториев: `platform/docs/API_VERSIONING_AND_REPO_COMMITS.md`. Проверки контрактов и bundles в CI: `platform/docs/CI_CHECKS.md`.

### 4.9. Swagger UI

Swagger UI не входит в обязательное развёртывание. Запуск двумя способами, обновление спецификаций и диагностика описаны в `platform/docs/SWAGGER_UPDATE_GUIDE.md`.

Docker-вариант открывает страницы на адресах `http://localhost:8088/` (public) и `http://localhost:8089/` (ops). `Try it out` обращается к Gateway на host-порту 80. Если кластер создан без `extraPortMappings`, `http://api.oms.test` не заработает; кластер нужно пересоздать по `K8S_FULL_SETUP.md`, раздел 3.4.

## 5. Проверка работоспособности сети внутри Kubernetes и kind

### 5.1. Проверить services, endpoints и DNS

```powershell
kubectl -n oms get svc
kubectl -n oms get endpointslice
kubectl -n oms get pods -o wide
```

Проверить DNS внутри кластера через временный debug pod:

```powershell
kubectl -n oms run netshoot --rm -it --image=nicolaka/netshoot --restart=Never -- nslookup kafka.oms.svc.cluster.local
kubectl -n oms run netshoot --rm -it --image=nicolaka/netshoot --restart=Never -- nslookup oms1.oms.svc.cluster.local
kubectl -n oms run netshoot --rm -it --image=nicolaka/netshoot --restart=Never -- nslookup oms2.oms.svc.cluster.local
```

Если `nicolaka/netshoot` не скачивается, используйте busybox:

```powershell
kubectl -n oms run busybox-dns --rm -it --image=busybox:1.36 --restart=Never -- nslookup kafka.oms.svc.cluster.local
```

### 5.2. Проверить TCP connectivity внутри кластера

Kafka:

```powershell
kubectl -n oms run netshoot --rm -it --image=nicolaka/netshoot --restart=Never -- nc -vz kafka.oms.svc.cluster.local 9092
```

OMS services:

```powershell
kubectl -n oms run netshoot --rm -it --image=nicolaka/netshoot --restart=Never -- curl -i http://oms1/health
kubectl -n oms run netshoot --rm -it --image=nicolaka/netshoot --restart=Never -- curl -i http://oms2/health
kubectl -n oms run netshoot --rm -it --image=nicolaka/netshoot --restart=Never -- curl -i http://oms3/health/ready
kubectl -n oms run netshoot --rm -it --image=nicolaka/netshoot --restart=Never -- curl -i http://oms4/health/ready
kubectl -n oms run netshoot --rm -it --image=nicolaka/netshoot --restart=Never -- curl -i http://oms5/health/ready
```

Postgres OMS2:

```powershell
kubectl -n oms run netshoot --rm -it --image=nicolaka/netshoot --restart=Never -- nc -vz oms2-postgres 5432
```

### 5.3. Проверить сеть kind node

Войти в kind node:

```powershell
docker exec -it oms-cluster-control-plane bash
```

Проверить container runtime images:

```powershell
docker exec oms-cluster-control-plane crictl images
docker exec oms-cluster-control-plane crictl ps
```

Проверить доступность портов Gateway на host:

```powershell
curl.exe http://localhost
curl.exe http://api.oms.test/health
```

Проверить сетевые правила и адреса внутри kind node:

```powershell
docker exec oms-cluster-control-plane ip addr
docker exec oms-cluster-control-plane ip route
```

### 5.4. Проверить CoreDNS

```powershell
kubectl -n kube-system get pods -l k8s-app=kube-dns
kubectl -n kube-system logs deployment/coredns --tail=100
kubectl -n kube-system rollout restart deployment/coredns
kubectl -n kube-system rollout status deployment/coredns
```

## 6. Подключение к shell отдельных pod

### 6.1. Через deployment

FastAPI-сервисы обычно имеют `/bin/sh`, а не обязательно `bash`:

```powershell
kubectl -n oms exec -it deployment/oms1 -- /bin/sh
kubectl -n oms exec -it deployment/oms3 -- /bin/sh
kubectl -n oms exec -it deployment/oms4 -- /bin/sh
kubectl -n oms exec -it deployment/oms5 -- /bin/sh
```

Django OMS2:

```powershell
kubectl -n oms exec -it deployment/oms2 -- /bin/sh
```

Kafka:

```powershell
kubectl -n oms exec -it statefulset/kafka -- /bin/bash
```

Postgres:

```powershell
kubectl -n oms exec -it deployment/oms2-postgres -- /bin/bash
```

Если `bash` отсутствует, используйте `/bin/sh`:

```powershell
kubectl -n oms exec -it statefulset/kafka -- /bin/sh
```

### 6.2. Через имя pod

Получить pod names:

```powershell
kubectl -n oms get pods
```

Подключиться:

```powershell
kubectl -n oms exec -it <pod-name> -- /bin/sh
```

Пример:

```powershell
kubectl -n oms exec -it oms3-xxxxxxxxxx-yyyyy -- /bin/sh
```

### 6.3. Выполнить одну команду в pod без интерактивного shell

```powershell
kubectl -n oms exec deployment/oms1 -- env
kubectl -n oms exec deployment/oms3 -- python -c "import socket; print(socket.gethostname())"
kubectl -n oms exec deployment/oms2 -- python manage.py showmigrations
kubectl -n oms exec deployment/oms2-postgres -- psql -U oms2 -d oms2 -c "select 1;"
```

Kafka CLI внутри Kafka pod:

```powershell
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list
kubectl -n oms exec statefulset/kafka -- /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --describe
```

### 6.4. Port-forward для отдельных сервисов

Если Gateway не работает, можно временно подключиться напрямую:

```powershell
kubectl -n oms port-forward service/oms1 8001:80
kubectl -n oms port-forward service/oms2 8002:80
kubectl -n oms port-forward service/oms3 8003:80
kubectl -n oms port-forward service/oms4 8004:80
kubectl -n oms port-forward service/oms5 8005:80
kubectl -n oms port-forward service/kafka 9092:9092
kubectl -n oms port-forward service/akhq 8080:80
kubectl -n oms port-forward service/rabbitmq 15672:15672
kubectl -n oms port-forward service/oms2-postgres 5432:5432
```

Остановить port-forward можно через `Ctrl+C` в терминале, где он запущен. Если процесс запущен в фоне, найти и остановить:

```powershell
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*port-forward*' } | Select-Object ProcessId,CommandLine
Stop-Process -Id <ProcessId> -Force
```

## 7. Постоянные данные

### 7.1. Проверить PVC и PV

```powershell
kubectl -n oms get pvc
kubectl get pv -o custom-columns='NAME:.metadata.name,PHASE:.status.phase,SC:.spec.storageClassName,CLAIM:.spec.claimRef.name,HOSTPATH:.spec.hostPath.path'
```

Для нового кластера ожидаемо:

- 11 PVC в статусе `Bound`: `oms1-postgres-data`–`oms5-postgres-data`, `oms3-reports-data`, `data-kafka-0`, `data-opensearch-0`, `prometheus-data`, `rabbitmq-data`, `mailhog-data`;
- 11 PV в статусе `Bound`;
- 9 статических PV с путями `/mnt/oms-data/...`: PostgreSQL, отчёты OMS3, Kafka, OpenSearch, Prometheus;
- 2 динамических PV для PVC `rabbitmq-data` и `mailhog-data` с путями вида `/var/local-path-provisioner/pvc-..._oms_rabbitmq-data` и `/var/local-path-provisioner/pvc-..._oms_mailhog-data`.

На кластере, созданном до INFRA-OPS-0010, Kafka, OpenSearch и Prometheus могут использовать динамические PV. Это исправляется переносом из раздела 7.7.

Полный YAML отдельного PV (`kubectl get pv <name> -o yaml`) нужен только для разбора деталей: `reclaimPolicy`, `nodeAffinity`, фактический `hostPath`.

### 7.2. Проверить файлы на host и mount в kind node

```powershell
Get-ChildItem -LiteralPath ".runtime\oms1-postgres-data"
Get-ChildItem -LiteralPath ".runtime\oms2-postgres-data"
Get-ChildItem -LiteralPath ".runtime\oms3-postgres-data"
Get-ChildItem -LiteralPath ".runtime\oms4-postgres-data"
Get-ChildItem -LiteralPath ".runtime\oms5-postgres-data"
Get-ChildItem -LiteralPath ".runtime\oms3-reports-data"
Get-ChildItem -LiteralPath ".runtime\kafka-data"
Get-ChildItem -LiteralPath ".runtime\opensearch-data"
Get-ChildItem -LiteralPath ".runtime\prometheus-data"
```

```powershell
docker exec oms-cluster-control-plane sh -c "mount | grep /mnt/oms-data"
```

Ожидаемо девять строк. Если строк меньше, `extraMounts` не применились: данные записываются внутрь kind node и пропадут при `kind delete cluster`.

### 7.3. Проверить RabbitMQ и Mailhog

```powershell
kubectl -n oms get pvc rabbitmq-data mailhog-data
kubectl -n oms get deploy rabbitmq mailhog -o jsonpath='{range .items[*]}{.metadata.name}{" strategy="}{.spec.strategy.type}{"\n"}{end}'
kubectl -n oms exec deployment/rabbitmq -- printenv RABBITMQ_NODENAME
kubectl -n oms exec deployment/rabbitmq -- rabbitmqctl list_queues name messages
kubectl -n oms exec deployment/mailhog -- df -h /maildir
```

Ожидаемо: оба PVC `Bound`, у обоих Deployment `strategy=Recreate`, `RABBITMQ_NODENAME=rabbit@localhost`, каталог `/maildir` смонтирован на PVC.

`RABBITMQ_NODENAME=rabbit@localhost` фиксирует имя узла, чтобы каталог Mnesia `rabbit@localhost` не зависел от имени pod. Без фиксированного имени очередь не переживает рестарт: RabbitMQ создаёт новый каталог `rabbit@<pod-name>`. Это решение для одного брокера; для кластера нужен StatefulSet с per-pod nodename.

### 7.4. Проверить сохранность после рестарта pod

RabbitMQ: объявить durable-очередь, опубликовать persistent-сообщение, удалить pod, дождаться готовности, проверить `messages`.

```powershell
kubectl -n oms exec deployment/rabbitmq -- rabbitmqadmin -u oms -p oms declare queue name=persist-check durable=true
kubectl -n oms exec deployment/rabbitmq -- rabbitmqadmin -u oms -p oms publish exchange=amq.default routing_key=persist-check payload=persist-me properties='{"delivery_mode":2}'
kubectl -n oms exec deployment/rabbitmq -- rabbitmqctl list_queues name messages
kubectl -n oms delete pod -l app=rabbitmq
kubectl -n oms wait --for=condition=Ready pod -l app=rabbitmq --timeout=180s
kubectl -n oms exec deployment/rabbitmq -- rabbitmqctl list_queues name messages
kubectl -n oms exec deployment/rabbitmq -- rabbitmqadmin -u oms -p oms delete queue name=persist-check
```

Mailhog: отправить письмо через SMTP `mailhog.oms.svc.cluster.local:1025`, проверить `total` в `http://mailhog.oms.svc.cluster.local:8025/api/v2/messages`, удалить pod и проверить повторно.

### 7.5. Проверить доступность БД

```powershell
kubectl -n oms exec deployment/oms1-postgres -- psql -U oms1 -d oms1 -t -c "select 1;"
curl.exe -s -o NUL -w "oms1 %{http_code}`n" http://ops.oms.test/oms1/health/ready
kubectl -n oms exec deployment/oms2-postgres -- psql -U oms2 -d oms2 -t -c "select 1;"
curl.exe -s -o NUL -w "oms2 %{http_code}`n" http://ops.oms.test/oms2/health/ready
kubectl -n oms exec deployment/oms3-postgres -- psql -U oms3 -d oms3 -t -c "select 1;"
curl.exe -s -o NUL -w "oms3 %{http_code}`n" http://ops.oms.test/oms3/health/ready
kubectl -n oms exec deployment/oms4-postgres -- psql -U oms4 -d oms4 -t -c "select 1;"
curl.exe -s -o NUL -w "oms4 %{http_code}`n" http://ops.oms.test/oms4/health/ready
kubectl -n oms exec deployment/oms5-postgres -- psql -U oms5 -d oms5 -t -c "select 1;"
curl.exe -s -o NUL -w "oms5 %{http_code}`n" http://ops.oms.test/oms5/health/ready
```

Ожидаемо: `psql` возвращает `1`, каждый `curl.exe` печатает `200`.

### 7.6. Пересоздать kind-кластер без потери данных

Данные OMS1–OMS5 Postgres, отчёты OMS3, Kafka, OpenSearch и Prometheus сохраняются, если не удалять каталоги `.runtime`. Порядок пересоздания — `K8S_FULL_SETUP.md`, раздел 6.

PVC `rabbitmq-data` и `mailhog-data` используют динамический local-path внутри kind node container. Они переживают рестарт pod, но при `kind delete cluster` данные RabbitMQ и Mailhog теряются. Если они нужны после пересоздания, выгрузите их отдельно до удаления кластера по разделу 7.8.

### 7.7. Перенести данные Kafka, OpenSearch и Prometheus с local-path на статические PV

Этот шаг нужен, если кластер создан до INFRA-OPS-0010 и PVC `data-kafka-0`, `data-opensearch-0`, `prometheus-data` всё ещё используют StorageClass `standard`.

Остановить workload:

```powershell
kubectl -n oms scale statefulset/kafka --replicas=0
kubectl -n oms scale statefulset/opensearch --replicas=0
kubectl -n oms scale deployment/prometheus --replicas=0
```

Найти каталоги старых PV на kind node:

```powershell
docker exec oms-cluster-control-plane sh -c "ls -1 /var/local-path-provisioner | grep -E 'data-kafka-0|data-opensearch-0|prometheus-data'"
```

Скопировать данные на host:

```powershell
docker cp "oms-cluster-control-plane:/var/local-path-provisioner/<kafka-pv-folder>/." ".runtime\kafka-data"
docker cp "oms-cluster-control-plane:/var/local-path-provisioner/<opensearch-pv-folder>/." ".runtime\opensearch-data"
docker cp "oms-cluster-control-plane:/var/local-path-provisioner/<prometheus-pv-folder>/." ".runtime\prometheus-data"
```

Удалить старые StatefulSet, PVC и PV. Reclaim policy старых динамических PV — `Delete`, поэтому копирование нужно выполнить до удаления PVC.

```powershell
kubectl -n oms delete statefulset kafka opensearch
kubectl -n oms delete pvc data-kafka-0 data-opensearch-0 prometheus-data
kubectl apply -f platform/k8s/kafka-dev.yaml
kubectl apply -f platform/k8s/opensearch-dev.yaml
kubectl apply -f platform/k8s/prometheus.yaml
kubectl -n oms rollout status statefulset/kafka --timeout=300s
kubectl -n oms rollout status statefulset/opensearch --timeout=300s
kubectl -n oms rollout status deployment/prometheus --timeout=180s
```

Проверить, что PVC привязались к статическим PV `kafka-data-pv`, `opensearch-data-pv`, `prometheus-data-pv`, а данные на месте: список топиков Kafka, индексы OpenSearch и `prometheus_tsdb_lowest_timestamp` не начинаются с момента перезапуска.

### 7.8. Вручную сохранить текущий kind local-path volume

Этот способ применяется к RabbitMQ, Mailhog и старым local-path volume Kafka, OpenSearch и Prometheus до перехода на статические PV. Если данные ещё находятся в старом kind local-path volume, остановите workload. Пример для OMS2 и Postgres:

```powershell
kubectl -n oms scale deployment/oms2 --replicas=0
kubectl -n oms scale deployment/oms2-postgres --replicas=0
```

Скопировать данные из kind node на host:

```powershell
docker cp "oms-cluster-control-plane:/var/local-path-provisioner/<pv-folder>/." ".runtime\oms2-postgres-data"
```

Вернуть сервисы:

```powershell
kubectl -n oms scale deployment/oms2-postgres --replicas=1
kubectl -n oms scale deployment/oms2 --replicas=1
```

## 8. Сброс dev-контура перед QA-прогоном

Перед приёмкой данных операторов и исполнителей схемы OMS1, OMS2 и OMS5 пересоздаются скриптом `platform/scripts/reset_dev_data.py`. Скрипт работает только с Kind-кластером (`kind` или `oms-cluster` в контексте) и namespace `oms`, требует `ALLOW_DEV_RESET=yes` и подтверждение `RESET`, не удаляет secrets, PVC, deployments и не трогает базы OMS3 и OMS4.

```powershell
$env:ALLOW_DEV_RESET="yes"
python platform/scripts/reset_dev_data.py
```

Порядок импорта QA-данных после сброса описан в `platform/docs/qa/OMS5-INT-0003_QA_shifts_import.md`. Проверка public/ops API на kind-стенде и полный API-сценарий: `platform/docs/qa/API-PUBLIC-OPS-KIND_QA.md` и `platform/docs/qa/OMS-API-FULL-FLOW_QA.md`.

## 9. Диагностика

### 9.1. Посмотреть pods

```powershell
kubectl -n oms get pods
```

### 9.2. Посмотреть events

```powershell
kubectl -n oms get events --sort-by=.lastTimestamp
```

### 9.3. Посмотреть логи сервиса

```powershell
kubectl -n oms logs deployment/oms1
kubectl -n oms logs deployment/oms2
kubectl -n oms logs deployment/oms3
kubectl -n oms logs deployment/oms4
kubectl -n oms logs deployment/oms5
kubectl -n oms logs statefulset/kafka
```

### 9.4. Посмотреть предыдущие логи после CrashLoopBackOff

```powershell
kubectl -n oms logs deployment/oms1 --previous
kubectl -n oms logs statefulset/kafka --previous
```

### 9.5. Описать pod

```powershell
kubectl -n oms describe pod -l app=oms1
kubectl -n oms describe pod -l app=kafka
```

### 9.6. Проверить Gateway

```powershell
kubectl get gatewayclass eg
kubectl -n oms get gateway,httproute,securitypolicy
kubectl -n oms describe gateway oms-gateway
kubectl -n oms get httproute oms-api oms-api-anonymous oms-ops
kubectl -n envoy-gateway-system logs deployment/envoy-gateway --tail=100
kubectl -n envoy-gateway-system get pods
```

Логи самого Envoy-прокси смотреть по pod из последней команды: `kubectl -n envoy-gateway-system logs <pod> --tail=100`.

### 9.7. Проверить audit pipeline и OpenSearch

```powershell
kubectl -n oms get pods -l app=audit-consumer
kubectl -n oms logs deployment/audit-consumer --tail=100
kubectl -n oms rollout status statefulset/opensearch --timeout=300s
kubectl -n oms port-forward svc/opensearch 9200:9200
```

После port-forward проверить здоровье кластера и индексы:

```powershell
curl.exe -s "http://localhost:9200/_cluster/health?pretty"
curl.exe -s "http://localhost:9200/_cat/indices/oms-audit-*?v&s=index"
```

Порядок проверки индексов, alias, ISM-политики, Dashboards, replay и восстановления описан в `platform/docs/OPENSEARCH_RUNBOOK.md`. Архитектура consumer, схема события и алерты — в `platform/docs/AUDIT_PIPELINE.md`.

## 10. Частые проблемы и решения

### 10.1. ImagePullBackOff для OMS1–OMS5

Причина: образ не загружен в kind.

Решение:

```powershell
kind load docker-image oms1:latest --name oms-cluster
kubectl -n oms rollout restart deployment oms1
```

### 10.2. `kind load` падает на Kafka или другом образе с attestation-манифестами

`kind load` вызывает `ctr images import --all-platforms` и завершается с `content digest ...: not found`. Импортировать образ без `--all-platforms`:

```powershell
docker save apache/kafka:3.7.0 | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
```

Либо скачать образ сразу внутри node:

```powershell
docker exec oms-cluster-control-plane crictl pull docker.io/apache/kafka:3.7.0
```

### 10.3. OMS2 initContainer падает на миграциях

Причина: Postgres ещё не готов.

В актуальном `OMS2/k8s/deployment.yaml` initContainer уже ждёт `oms2-postgres:5432`. Применить актуальный манифест:

```powershell
kubectl apply -f OMS2/k8s/deployment.yaml
kubectl -n oms rollout restart deployment oms2
```

### 10.4. OMS1 не становится Ready, `/health/ready` возвращает 503

Причина: в `oms1-secret` нет валидного `JWT_PRIVATE_KEY`, либо значение не является PEM RSA key. В теле ответа `/health/ready` это видно как `"jwt_config": {"status": "failed", "error": "TokenKeyError"}`. Переменная `JWT_SECRET_KEY` из старых инструкций не используется.

Проверить ключ внутри pod:

```powershell
kubectl -n oms exec deployment/oms1 -- python -c "from app.token_keys import active_signing_key; print(active_signing_key().kid)"
```

Если команда завершается с `TokenKeyError`, добавьте ключ скриптом `platform/scripts/ensure-oms1-jwt-key.ps1`, пересоздайте `oms1-secret` по разделу 3.8 и перезапустите pod:

```powershell
.\platform\scripts\ensure-oms1-jwt-key.ps1 -EnvFile "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
kubectl -n oms rollout restart deployment/oms1
kubectl -n oms rollout status deployment/oms1 --timeout=240s
```

Скрипт не меняет файл, если `JWT_PRIVATE_KEY` уже настроен. Повторная генерация ключа делает недействительными ранее выданные access tokens, но не затрагивает данные в PostgreSQL.

### 10.5. Gateway не переходит в Programmed

Причина: не установлен Envoy Gateway, не создана `GatewayClass` либо сервис Envoy остался типа `LoadBalancer` и в kind не получил адрес.

Решение:

```powershell
kubectl -n envoy-gateway-system get pods
kubectl get gatewayclass eg
kubectl -n oms describe gateway oms-gateway
kubectl -n envoy-gateway-system get svc
```

Сервис Envoy должен быть типа `NodePort` с портами `30080` (HTTP) и `30443` (HTTPS). Тип и порты задаются через `EnvoyProxy` в `platform/k8s/gateway/gateway.yaml`. Если сервис `LoadBalancer`, проверьте, что `Gateway` ссылается на `EnvoyProxy` в `infrastructure.parametersRef`, и примените манифесты заново. Если HTTPS listener в состоянии `ResolvedRefs=False`, проверьте наличие Secret `oms/oms-gateway-tls` и выпустите его скриптом `platform/scripts/ensure_kind_gateway_tls.ps1`.

### 10.6. `api.oms.test` не открывается

Проверить, что все семь записей `127.0.0.1` из `K8S_FULL_SETUP.md`, раздел 3.11, есть в `C:\Windows\System32\drivers\etc\hosts`.

Проверить DNS:

```powershell
ping api.oms.test
ping ops.oms.test
```

Проверить Gateway:

```powershell
kubectl -n envoy-gateway-system get pods
kubectl -n oms get gateway,httproute
curl.exe -i -H "Host: ops.oms.test" http://localhost/oms1/health
```

### 10.7. Gateway возвращает 404

Проверить, что применены манифесты `platform/k8s/gateway/`:

```powershell
kubectl -n oms get httproute
kubectl -n oms get httproute oms-api oms-api-anonymous oms-ops
```

Если маршрут в статусе `Accepted: False`, причина указана в `status.parents[].conditions`. Чаще всего `HTTPRoute` и `Gateway` находятся в разных namespace, а в `Gateway` разрешены только маршруты из своего namespace (`allowedRoutes.namespaces.from: Same`).

Проверить URL с правильным prefix:

```text
http://api.oms.test/health
http://api.oms.test/health/
```

### 10.8. Freelens показывает пустые графики Cluster CPU/Memory

`kubectl top` работает через `metrics-server`, а графики Freelens — через Prometheus и `prometheus-node-exporter`. Если node-exporter удалён или его Service не имеет endpoints, графики пустые.

Проверка DaemonSet, восстановление manifest и проверка метрик узла описаны в разделе 2.5.

### 10.9. Node-RED не подключается после пересоздания кластера

Если `docker start mynodered` завершается ошибкой `network kind not found`, подключите контейнер к новой сети:

```powershell
docker network connect kind mynodered
docker start mynodered
```

Если ошибка `already exists`, контейнер уже подключён. Проверка и настройка flow — в `platform/docs/NODE_RED_KIND_SETUP.md`.
