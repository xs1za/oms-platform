# Полная инструкция разворачивания OMS в Kubernetes с нуля

Инструкция рассчитана на локальную разработку в Windows 11 + Docker Desktop + kind + kubectl.

## 1. Что разворачивается

В Kubernetes разворачиваются:

- `OMS1` - сервис авторизации JWT.
- `OMS1 Postgres` - локальная PostgreSQL БД для `OMS1`.
- `OMS2` - сервис сотрудников Employee на Django.
- `OMS2 Postgres` - локальная PostGIS БД для `OMS2`.
- `OMS3` - сервис отчетов.
- `OMS4` - сервис уведомлений email.
- `OMS5` - сервис операционных сущностей: клиент, смена, исполнитель, табель.
- `Kafka` - локальный single-node Kafka для межсервисных событий.
- `RabbitMQ` - локальная очередь команд для lightweight workers, retry и DLQ.
- `MailHog` - локальный SMTP-сервер и web UI для проверки писем OMS4.
- `AKHQ` - web UI для просмотра Kafka topics, messages и consumer groups.
- `RabbitMQ Management UI` - встроенный web UI RabbitMQ.
- `Prometheus`, `kube-state-metrics`, `prometheus-node-exporter` и `metrics-server` - сбор метрик кластера для Freelens/OpenLens и Kubernetes Metrics API.
- `Envoy Gateway` с Gateway API - единая точка входа вместо `kubectl port-forward`.

### 1.1. Связанные документы

Полное развертывание и эксплуатация инфраструктуры описаны в нескольких документах. Ниже перечислены те, на которые опираются разделы этой инструкции:

- `platform/docs/DOCKER_TUNING.md` - лимиты памяти и логи Docker Desktop перед созданием кластера.
- `platform/docs/OPENLENS_GUIDE.md` - установка и настройка OpenLens/Freelens для kind-кластера `oms-cluster`.
- `platform/docs/GATEWAY_API.md` - устройство Gateway API, Envoy Gateway, порядок установки, проверки и удаления.
- `platform/docs/AUDIT_PIPELINE.md` - audit pipeline: Kafka `oms.audit.v1`, consumer, OpenSearch, ISM, replay и алерты.
- `platform/docs/OPENSEARCH_RUNBOOK.md` - эксплуатация OpenSearch и OpenSearch Dashboards: доступ, индексы, alias, ISM, диагностика и восстановление.
- `platform/docs/PROBLEM_EVENT_WORKERS_PRODUCTION_RUNBOOK.md` - production rollout workers повторной обработки problem events OMS3 и OMS4.
- `platform/docs/PROBLEM_EVENT_JSON_IMPORT.md` - разовый импорт legacy JSON problem events в PostgreSQL и удаление PVC.
- `platform/docs/NODE_RED_KIND_SETUP.md` - установка Node-RED, RabbitMQ flow и подключение к kind.
- `platform/docs/NODE_RED_PROBLEM_EVENTS_DASHBOARD.md` - панель problem events в Node-RED Dashboard 2.0.
- `platform/docs/POSTMAN_OPENAPI_WORKFLOW.md` - сборка OpenAPI bundles и Postman collections.
- `platform/docs/SWAGGER_UPDATE_GUIDE.md` - публикация OpenAPI в Swagger UI.
- `platform/docs/API_VERSIONING_AND_REPO_COMMITS.md` - версионирование API и коммиты в несколько репозиториев.
- `platform/docs/ARCHITECTURAL_DESIGN.md` - архитектурное описание сервисов и потоков.
- `platform/docs/OMS2_DATABASE_ERD.md` и `platform/docs/OMS5_DATABASE_ERD.md` - схемы данных OMS2 и OMS5.
- `platform/docs/CI_CHECKS.md` - CI-проверки контрактов, bundles и тестов сервисов.

Порядок применения этих документов при развертывании указан в соответствующих разделах ниже.

## 2. Предварительные требования

Должны быть установлены и доступны в PowerShell:

```powershell
docker version
kubectl version --client
kind version
```

`kubectl` должен быть не ниже 1.36: kind v0.33.0 создает кластер на Kubernetes 1.37.0, а допустимое расхождение версий клиента и сервера — один минор. Обновить клиент в Windows можно командой `choco upgrade kubernetes-cli` из PowerShell, запущенного от имени администратора.

Перед первым запуском кластера стоит применить рекомендуемые лимиты памяти и ограничения логов Docker Desktop: `platform/docs/DOCKER_TUNING.md`. Правка `.wslconfig` требует `wsl --shutdown`, поэтому удобнее сделать это до сборки образов.

Docker Desktop должен быть запущен. Запустить его из PowerShell можно так:

```powershell
Start-Process "C:\Program Files\Docker\Docker\Docker Desktop.exe"
docker version
```

Если `docker version` еще не отвечает, подождите завершения запуска Docker Desktop и повторите команду.

Docker Desktop Kubernetes можно отключить, чтобы не путаться с context. Для работы этой инструкции используется отдельный kind-кластер `oms-cluster`.

## 3. Перейти в каталог проекта

```powershell
cd D:\ProjectsDocker\extrawork
```

Если Docker Desktop еще не запущен, выполните команды из пункта 2.

Проверить структуру:

```powershell
dir OMS1
dir OMS2
dir OMS3
dir OMS4
dir OMS5
dir platform\k8s
```

## 4. Создать kind-кластер

Кластер создается из файла `platform/k8s/kind-cluster.yaml`. В нем уже настроены:

- имя кластера `oms-cluster`;
- проброс host-портов `80` и `443` на NodePort `30080` и `30443` внутри kind node: kind не выдает внешний адрес сервисам типа `LoadBalancer`, поэтому Envoy Gateway публикует вход через NodePort;
- host mount для постоянных данных OMS1 Postgres: `.runtime/oms1-postgres-data` -> `/mnt/oms-data/oms1-postgres-data` внутри kind node.
- host mount для постоянных данных OMS2 Postgres: `.runtime/oms2-postgres-data` -> `/mnt/oms-data/oms2-postgres-data` внутри kind node.
- host mount для постоянных данных OMS3 Postgres: `.runtime/oms3-postgres-data` -> `/mnt/oms-data/oms3-postgres-data` внутри kind node.
- host mount для постоянных данных OMS4 Postgres: `.runtime/oms4-postgres-data` -> `/mnt/oms-data/oms4-postgres-data` внутри kind node.
- host mount для постоянных данных OMS5 Postgres: `.runtime/oms5-postgres-data` -> `/mnt/oms-data/oms5-postgres-data` внутри kind node.
- host mount для файлов отчетов OMS3: `.runtime/oms3-reports-data` -> `/mnt/oms-data/oms3-reports-data` внутри kind node.

Перед созданием кластера создать host-папки для постоянных данных OMS1, OMS2, OMS3, OMS4 и OMS5 Postgres, а также файлов отчетов OMS3:

```powershell
New-Item -ItemType Directory -Path ".runtime\oms1-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms2-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms3-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms4-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms5-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms3-reports-data" -Force
```

Для `OMS1`-`OMS5`, PostgreSQL и сервисных клиентов рекомендуется хранить локальные значения Kubernetes Secret в одном файле `D:\ProjectsDocker\extrawork\.env.k8s.oms1` и не генерировать новые значения при каждом создании кластера. Файл `.env.k8s.oms1` добавлен в `.gitignore` и не должен коммититься.

Создать файл `.env.k8s.oms1`, если его еще нет:

```powershell
@'
# OMS1
POSTGRES_PASSWORD=change-me-oms1-postgres-password
ADMIN_INITIAL_PASSWORD=change-me-admin-password

# OMS2
OMS2_SECRET_KEY=change-me-oms2-secret-key
OMS2_POSTGRES_PASSWORD=change-me-oms2-postgres-password
OMS2_SERVICE_SECRET=change-me-oms2-service-secret
PERSON_DATA_ENCRYPTION_KEY=change-me-fernet-key
PERSON_IDENTIFIER_HMAC_KEY=change-me-identifier-hmac-key

# OMS3
OMS3_POSTGRES_PASSWORD=change-me-oms3-postgres-password
OMS3_SERVICE_SECRET=change-me-oms3-service-secret

# OMS4
OMS4_POSTGRES_PASSWORD=change-me-oms4-postgres-password
OMS4_SERVICE_SECRET=change-me-oms4-service-secret

# OMS5
OMS5_POSTGRES_PASSWORD=change-me-oms5-postgres-password
OMS5_SERVICE_SECRET=change-me-oms5-service-secret
OMS5_INTERNAL_SERVICE_SECRET=change-me-oms5-internal-service-secret
'@ | Set-Content -Encoding utf8 -Path "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
```

OMS1 подписывает access tokens алгоритмом RS256, поэтому переменная `JWT_SECRET_KEY` больше не используется. Вместо неё в `.env.k8s.oms1` нужен PEM private RSA key в `JWT_PRIVATE_KEY`. Не добавляйте ключ вручную: перед созданием `oms1-secret` в разделе 8 его создаёт скрипт `platform/scripts/ensure-oms1-jwt-key.ps1`. Скрипт записывает `JWT_PRIVATE_KEY` в блок `# OMS1` сразу после `ADMIN_INITIAL_PASSWORD`, поэтому в готовом файле на одну переменную больше, чем в примере выше. Ключ генерируется один раз, повторный запуск скрипта файл не меняет.

Проверить, что файл содержит все обязательные ключи PostgreSQL до создания Kubernetes Secret:

```powershell
$envFile = "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
$requiredKeys = @("POSTGRES_PASSWORD", "OMS2_POSTGRES_PASSWORD", "OMS3_POSTGRES_PASSWORD", "OMS4_POSTGRES_PASSWORD", "OMS5_POSTGRES_PASSWORD", "OMS5_INTERNAL_SERVICE_SECRET", "PERSON_DATA_ENCRYPTION_KEY", "PERSON_IDENTIFIER_HMAC_KEY")
$envValues = @{}
Get-Content $envFile | Where-Object { $_ -match '^[^#]+=.*$' } | ForEach-Object { $parts = $_ -split '=', 2; $envValues[$parts[0]] = $parts[1] }
$missingKeys = $requiredKeys | Where-Object { -not $envValues.ContainsKey($_) -or [string]::IsNullOrWhiteSpace($envValues[$_]) }
if ($missingKeys) { throw "В $envFile отсутствуют ключи: $($missingKeys -join ', ')" }
```

`PERSON_DATA_ENCRYPTION_KEY` и `PERSON_IDENTIFIER_HMAC_KEY` участвуют в проверке readiness OMS2: без них pod не станет `Ready` и будет отдавать 503 на `/health/ready/`. Placeholder-значения не подойдут. Первый ключ должен быть валидным ключом Fernet (44 символа, url-safe base64), второй - строкой не короче 32 байт. Сгенерировать настоящие значения один раз:

```powershell
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$encBytes = New-Object byte[] 32; $rng.GetBytes($encBytes)
$hmacBytes = New-Object byte[] 32; $rng.GetBytes($hmacBytes)
"PERSON_DATA_ENCRYPTION_KEY=$([Convert]::ToBase64String($encBytes).Replace('+','-').Replace('/','_'))"
"PERSON_IDENTIFIER_HMAC_KEY=$([Convert]::ToBase64String($hmacBytes))"
```

Вывод записать в `.env.k8s.oms1` вместо placeholder-значений. Ключи генерируются один раз: повторная генерация сделает уже сохранённые персональные данные нечитаемыми.

Если папки `.runtime\oms1-postgres-data`, `.runtime\oms2-postgres-data`, `.runtime\oms3-postgres-data`, `.runtime\oms4-postgres-data` или `.runtime\oms5-postgres-data` уже содержат данные и их нужно сохранить, значения `POSTGRES_PASSWORD`, `OMS2_POSTGRES_PASSWORD`, `OMS3_POSTGRES_PASSWORD`, `OMS4_POSTGRES_PASSWORD`, `OMS5_POSTGRES_PASSWORD`, `ADMIN_INITIAL_PASSWORD` и `OMS2_SERVICE_SECRET`-`OMS5_SERVICE_SECRET` должны быть теми же, что использовались при первичной инициализации. Пароли `POSTGRES_PASSWORD`, `OMS2_POSTGRES_PASSWORD`, `OMS3_POSTGRES_PASSWORD`, `OMS4_POSTGRES_PASSWORD` и `OMS5_POSTGRES_PASSWORD` должны совпадать с паролями пользователей PostgreSQL `oms1`, `oms2`, `oms3`, `oms4` и `oms5` соответственно; иначе соответствующий сервис не сможет подключиться к сохраненной базе данных.

Если старый кластер уже есть и его нужно пересоздать, сначала убедитесь, что `OMS4_POSTGRES_PASSWORD` совпадает с паролем пользователя `oms4` в сохраненной базе. Для нового кластера используйте значение из файла без публикации его в командах и документации.

Если старый кластер уже есть и его нужно пересоздать:

```powershell
kind delete cluster --name oms-cluster
```

Создать новый кластер:

```powershell
kind create cluster --config platform/k8s/kind-cluster.yaml
kubectl config use-context kind-oms-cluster
```

Проверить:

```powershell
kind get clusters
kubectl config current-context
kubectl get nodes --show-labels
```

Ожидаемо:

```text
oms-cluster
kind-oms-cluster
```

Node должна быть в состоянии `Ready`:

```powershell
kubectl get nodes
```

Проверить, что host mounts для данных OMS1, OMS2, OMS3, OMS4 и OMS5 Postgres, а также файлов отчетов OMS3 видны внутри kind node:

```powershell
docker exec oms-cluster-control-plane ls -la /mnt/oms-data/oms1-postgres-data
docker exec oms-cluster-control-plane ls -la /mnt/oms-data/oms2-postgres-data
docker exec oms-cluster-control-plane ls -la /mnt/oms-data/oms3-postgres-data
docker exec oms-cluster-control-plane ls -la /mnt/oms-data/oms4-postgres-data
docker exec oms-cluster-control-plane ls -la /mnt/oms-data/oms5-postgres-data
docker exec oms-cluster-control-plane ls -la /mnt/oms-data/oms3-reports-data
```

Важно: изменения `extraMounts` и `extraPortMappings` в `platform/k8s/kind-cluster.yaml` не применяются к уже созданному kind-кластеру. Docker фиксирует проброс портов при создании контейнера. Чтобы новые mount и порты (`80` -> `30080`, `443` -> `30443`) заработали, нужно пересоздать кластер: `kind delete cluster --name oms-cluster`, затем `kind create cluster --config platform/k8s/kind-cluster.yaml`.

## 5. Собрать Docker-образы микросервисов

Запускать сборку нужно из корневой папки проектов: `D:\ProjectsDocker\extrawork`. Команды ниже собирают образы без кэша. Если кэш нужен, уберите ключ `--no-cache`.

```powershell
docker build -t oms1:latest .\OMS1 --no-cache
docker build -t oms2:latest .\OMS2 --no-cache
docker build -t oms3:latest .\OMS3 --no-cache
docker build -t oms4:latest .\OMS4 --no-cache
docker build -t oms5:latest .\OMS5 --no-cache
```

## 6. Загрузить образы микросервисов и инфраструктурных компонентов в kind

kind-кластер не видит локальные Docker images автоматически. Их нужно загрузить в node:

```powershell
kind load docker-image oms1:latest --name oms-cluster
kind load docker-image oms2:latest --name oms-cluster
kind load docker-image oms3:latest --name oms-cluster
kind load docker-image oms4:latest --name oms-cluster
kind load docker-image oms5:latest --name oms-cluster
```

Инфраструктурные образы, включая Kafka, загружаются одинаково: сначала `docker pull`, затем импорт в node через `ctr`. `kind load` для этих инфраструктурных образов не используется: он вызывает `ctr images import --all-platforms`, а у образов с attestation-манифестами (например `apache/kafka`) импорт падает с `content digest ...: not found`.

```powershell
docker pull postgres:16.4-bookworm
docker pull postgis/postgis:16-3.4
docker pull rabbitmq:3.13-management
docker pull mailhog/mailhog:v1.0.1
docker pull tchiotludo/akhq:0.25.1
docker pull registry.k8s.io/kube-state-metrics/kube-state-metrics:v2.14.0
docker pull apache/kafka:3.7.0

docker save postgres:16.4-bookworm | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
docker save postgis/postgis:16-3.4 | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
docker save rabbitmq:3.13-management | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
docker save mailhog/mailhog:v1.0.1 | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
docker save tchiotludo/akhq:0.25.1 | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
docker save registry.k8s.io/kube-state-metrics/kube-state-metrics:v2.14.0 | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
docker save apache/kafka:3.7.0 | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
```

`docker save` работает только с образами, которые уже есть локально, и в registry не ходит. Без `docker pull` он завершится с `No such image`, а `ctr` получит пустой поток и напишет `unrecognized image format`.

### Проверить загруженные образы

Сырой список в node:

```powershell
docker exec oms-cluster-control-plane crictl images | findstr /I "oms rabbitmq akhq kube-state kafka postgres postgis mailhog"
```

Ожидаемо: пять образов `docker.io/library/oms1` ... `oms5` с тегом `latest` и семь инфраструктурных: `postgres`, `postgis`, `rabbitmq`, `mailhog`, `akhq`, `kube-state-metrics`, `apache/kafka`. Если audit pipeline уже развернут, в выводе будут еще `oms-audit-consumer` и `danielqsj/kafka-exporter`. Колонку `IMAGE ID` с локальным Docker не сравнивать: containerd 2.x отдает в CRI другой дайджест, поэтому ID не совпадут даже для одного и того же образа.

`kind load docker-image` не сообщает об ошибке, если в node уже был образ с тем же тегом от прошлой сборки. Проверить соответствие можно скриптом `platform/scripts/compare-kind-images.ps1`: он сравнивает diff_id слоев локального образа и образа в node.

```powershell
.\platform\scripts\compare-kind-images.ps1 -IncludeInfra
```

Ожидаемо (хеши зависят от сборки):

```text
Image                                                         Local        Kind         Status
oms1:latest                                                   cf60978cfff1 cf60978cfff1 OK
oms2:latest                                                   5d46a36ea21e 5d46a36ea21e OK
oms3:latest                                                   54bafebdb117 54bafebdb117 OK
oms4:latest                                                   100ef8c72cbf 100ef8c72cbf OK
oms5:latest                                                   81da5d9480ee 81da5d9480ee OK
postgres:16.4-bookworm                                        3197edfd16b8 3197edfd16b8 OK
postgis/postgis:16-3.4                                        b51052065f7a b51052065f7a OK
rabbitmq:3.13-management                                      eb67d69e7fbf eb67d69e7fbf OK
mailhog/mailhog:v1.0.1                                        5cdc79148a4e 5cdc79148a4e OK
tchiotludo/akhq:0.25.1                                        2960b043a101 2960b043a101 OK
registry.k8s.io/kube-state-metrics/kube-state-metrics:v2.14.0 91556f6bb625 91556f6bb625 OK
apache/kafka:3.7.0                                            631bcc4ed6ba 631bcc4ed6ba OK

Result: all compared images match.
```

Статусы:

- `OK` - содержимое совпадает;
- `MISMATCH` - в node лежит другая сборка, нужна повторная загрузка;
- `MISSING_IN_KIND` - образ не загружен в node;
- `ABSENT` - образа нет ни локально, ни в node: выполнить `docker build` или `docker pull`;
- `NODE_ONLY` - образ есть только в node (нормально, если образ скачан через `crictl pull`).

Перезагрузить проблемные образы и сразу перепроверить:

```powershell
.\platform\scripts\compare-kind-images.ps1 -Reload
```

Код выхода: `0` - все совпало, `1` - есть расхождения, `2` - Docker или node container недоступны.

## 7. Установить Envoy Gateway

Gateway API - это спецификация, для нее нужен контроллер. Используется Envoy Gateway: он поддерживает фильтр `URLRewrite` и CORS через `SecurityPolicy`.

Одна команда ставит CRD Gateway API, CRD Envoy Gateway и сам контроллер:

```powershell
kubectl apply --server-side -f https://github.com/envoyproxy/gateway/releases/download/latest/install.yaml
kubectl wait -n envoy-gateway-system --for=condition=Available deployment/envoy-gateway --timeout=300s
```

Проверить:

```powershell
kubectl -n envoy-gateway-system get pods
kubectl get crd | findstr "gateway.networking.k8s.io envoyproxy.io"
```

Ожидаемо: pod `envoy-gateway-...` в состоянии `Running`, CRD `gatewayclasses.gateway.networking.k8s.io`, `gateways.gateway.networking.k8s.io`, `httproutes.gateway.networking.k8s.io` и `envoyproxies.gateway.envoyproxy.io` присутствуют.

`install.yaml` не создает `GatewayClass`. Она создается вместе с `Gateway` из `platform/k8s/gateway/gateway.yaml` в разделе 10.

Если сеть до GitHub нестабильна, скачать manifest один раз и применять его из проекта:

```powershell
Invoke-WebRequest -Uri "https://github.com/envoyproxy/gateway/releases/download/latest/install.yaml" -OutFile "platform/k8s/envoy-gateway-install.yaml"
kubectl apply --server-side -f platform/k8s/envoy-gateway-install.yaml
kubectl wait -n envoy-gateway-system --for=condition=Available deployment/envoy-gateway --timeout=300s
```

## 8. Создать namespace и развернуть инфраструктуру

Создать namespace:

```powershell
kubectl apply -f platform/k8s/namespace.yaml
```

Развернуть Kafka, RabbitMQ, MailHog, Kafka UI, Prometheus и audit pipeline:

```powershell
kubectl apply -f platform/k8s/kafka-dev.yaml
kubectl apply -f platform/k8s/rabbitmq-dev.yaml
kubectl apply -f platform/k8s/mailhog.yaml
kubectl apply -f platform/k8s/kafka-ui.yaml
kubectl apply -f platform/k8s/prometheus.yaml
docker build -f platform/audit_consumer/Dockerfile -t oms-audit-consumer:latest platform
# Локально собранный образ без attestation-манифестов, поэтому kind load здесь работает.
kind load docker-image oms-audit-consumer:latest --name oms-cluster
kubectl apply -f platform/k8s/opensearch-dev.yaml
kubectl apply -f platform/k8s/opensearch-dashboards.yaml
kubectl apply -f platform/k8s/opensearch-init.yaml
kubectl apply -f platform/k8s/audit-consumer.yaml
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl -n kube-system patch deployment metrics-server --type='strategic' -p='{"spec":{"template":{"spec":{"containers":[{"name":"metrics-server","args":["--cert-dir=/tmp","--secure-port=10250","--kubelet-preferred-address-types=InternalIP,Hostname","--kubelet-use-node-status-port","--kubelet-insecure-tls","--metric-resolution=15s"]}]}}}}'
kubectl -n kube-system rollout status deployment/metrics-server --timeout=180s
```

Первый запуск OpenSearch занимает несколько минут. Дождитесь завершения init Job-ов, прежде чем проверять consumer:

```powershell
kubectl -n oms rollout status statefulset/opensearch --timeout=300s
kubectl -n oms wait --for=condition=complete job/opensearch-init --timeout=300s
kubectl -n oms wait --for=condition=complete job/opensearch-dashboards-init --timeout=300s
kubectl -n oms rollout status deployment/audit-consumer --timeout=180s
```

Архитектура audit pipeline, параметры топика `oms.audit.v1`, схема события, replay и алерты описаны в `platform/docs/AUDIT_PIPELINE.md`. Повседневная работа с OpenSearch и Dashboards, проверка индексов и alias, ISM-политика хранения 30 дней и диагностика consumer - в `platform/docs/OPENSEARCH_RUNBOOK.md`.

Развернуть микросервисы:

```powershell
$oms3PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS3_POSTGRES_PASSWORD=' }) -replace '^OMS3_POSTGRES_PASSWORD=', ''
$oms3ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS3_SERVICE_SECRET=' }) -replace '^OMS3_SERVICE_SECRET=', ''
$oms3PasswordForUrl = [Uri]::EscapeDataString($oms3PostgresPassword)
$oms2PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_POSTGRES_PASSWORD=' }) -replace '^OMS2_POSTGRES_PASSWORD=', ''
$oms2SecretKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_SECRET_KEY=' }) -replace '^OMS2_SECRET_KEY=', ''
$oms2ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_SERVICE_SECRET=' }) -replace '^OMS2_SERVICE_SECRET=', ''
$oms2PasswordForUrl = [Uri]::EscapeDataString($oms2PostgresPassword)
$oms2PersonalEncryptionKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^PERSON_DATA_ENCRYPTION_KEY=' }) -replace '^PERSON_DATA_ENCRYPTION_KEY=', ''
$oms2PersonalHmacKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^PERSON_IDENTIFIER_HMAC_KEY=' }) -replace '^PERSON_IDENTIFIER_HMAC_KEY=', ''
$oms4PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS4_POSTGRES_PASSWORD=' }) -replace '^OMS4_POSTGRES_PASSWORD=', ''
$oms4ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS4_SERVICE_SECRET=' }) -replace '^OMS4_SERVICE_SECRET=', ''
$oms4PasswordForUrl = [Uri]::EscapeDataString($oms4PostgresPassword)
$oms5PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_POSTGRES_PASSWORD=' }) -replace '^OMS5_POSTGRES_PASSWORD=', ''
$oms5ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_SERVICE_SECRET=' }) -replace '^OMS5_SERVICE_SECRET=', ''
$oms5InternalServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_INTERNAL_SERVICE_SECRET=' }) -replace '^OMS5_INTERNAL_SERVICE_SECRET=', ''
$oms5PasswordForUrl = [Uri]::EscapeDataString($oms5PostgresPassword)
.\platform\scripts\ensure-oms1-jwt-key.ps1 -EnvFile "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
kubectl -n oms create secret generic oms1-secret --from-env-file "D:\ProjectsDocker\extrawork\.env.k8s.oms1" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms2-secret `
  --from-literal=SECRET_KEY="$oms2SecretKey" `
  --from-literal=POSTGRES_PASSWORD="$oms2PostgresPassword" `
  --from-literal=DATABASE_URL="postgis://oms2:$oms2PasswordForUrl@oms2-postgres:5432/oms2" `
  --from-literal=SERVICE_CLIENT_SECRET="$oms2ServiceSecret" `
  --from-literal=PERSON_DATA_ENCRYPTION_KEY="$oms2PersonalEncryptionKey" `
  --from-literal=PERSON_IDENTIFIER_HMAC_KEY="$oms2PersonalHmacKey" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms3-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms3ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms3PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms3:$oms3PasswordForUrl@oms3-postgres:5432/oms3" `
  --from-literal=OMS5_INTERNAL_SERVICE_SECRET="$oms5InternalServiceSecret" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms4-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms4ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms4PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms4:$oms4PasswordForUrl@oms4-postgres:5432/oms4" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms5-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms5ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms5PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms5:$oms5PasswordForUrl@oms5-postgres:5432/oms5" `
  --from-literal=OMS2_SERVICE_SECRET="$oms2ServiceSecret" `
  --from-literal=OMS5_INTERNAL_SERVICE_SECRET="$oms5InternalServiceSecret" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f OMS1/k8s/
kubectl apply -f OMS2/k8s/configmap.yaml -f OMS2/k8s/postgres.yaml -f OMS2/k8s/deployment.yaml -f OMS2/k8s/operations-consumer.yaml -f OMS2/k8s/outbox-worker.yaml -f OMS2/k8s/service.yaml
kubectl apply -f OMS3/k8s/
kubectl apply -f OMS4/k8s/configmap.yaml -f OMS4/k8s/postgres.yaml -f OMS4/k8s/deployment.yaml -f OMS4/k8s/service.yaml
kubectl apply -f OMS5/k8s/
```

`oms3-secret` содержит `OMS5_INTERNAL_SERVICE_SECRET`, `oms5-secret` — `OMS2_SERVICE_SECRET` и `OMS5_INTERNAL_SERVICE_SECRET`. Без этих ключей внутренние маршруты OMS3 → OMS5 и OMS2 → OMS5 возвращают `401`, а Kind E2E падает на чтении Secret. Для существующего кластера `OMS5_INTERNAL_SERVICE_SECRET` добавляется по разделу 24.5.

Смена начальных паролей, service secrets, `OMS2_SECRET_KEY` и паролей PostgreSQL, а также сохранение и восстановление secrets описаны в разделе 24. При первом развертывании менять ничего не нужно: значения из `.env.k8s.oms1` уже применены.

Проверить pods:

```powershell
kubectl -n oms get pods -w
```

Ожидаемое итоговое состояние:

```text
kafka                      1/1   Running
rabbitmq                   1/1   Running
mailhog                    1/1   Running
akhq                       1/1   Running
prometheus                 1/1   Running
kube-state-metrics         1/1   Running
prometheus-node-exporter   1/1   Running
opensearch-0               1/1   Running
opensearch-dashboards      1/1   Running
opensearch-exporter        1/1   Running
audit-consumer             1/1   Running
kafka-audit-lag-exporter   1/1   Running
oms1                       1/1   Running
oms1-postgres              1/1   Running
oms2                       1/1   Running
oms2-operations-consumer   1/1   Running
oms2-outbox-worker         1/1   Running
oms2-postgres              1/1   Running
oms3                       1/1   Running
oms3-problem-event-worker  1/1   Running
oms3-problem-event-relay   1/1   Running
oms3-audit-relay           1/1   Running
oms3-postgres              1/1   Running
oms4                       1/1   Running
oms4-email-worker          1/1   Running
oms4-problem-event-worker  1/1   Running
oms4-problem-event-relay   1/1   Running
oms4-audit-relay           1/1   Running
oms4-postgres              1/1   Running
oms5                       1/1   Running
oms5-postgres              1/1   Running
```

`oms3-problem-event-worker` и `oms4-problem-event-worker` читают RabbitMQ queues `problem-events.reprocess` / `problem-events.reprocess.manual` и выполняют повторную обработку Kafka problem events. Production rollout этих workers описан отдельно:

```text
platform/docs/PROBLEM_EVENT_WORKERS_PRODUCTION_RUNBOOK.md
```

Разовый импорт старого JSON-хранилища problem events и удаление PVC `oms3-problem-events-pvc` / `oms4-problem-events-pvc` описаны в `platform/docs/PROBLEM_EVENT_JSON_IMPORT.md`.

Проверить services:

```powershell
kubectl -n oms get svc
```

### 8.1. Создать Django superuser для OMS2 admin

После первого разворачивания новой БД нужно создать пользователя для Django admin. Django-проект уже находится в `OMS2`, поэтому команду `django-admin startproject ...` выполнять не нужно.

Создать или обновить superuser `admin/admin` в работающем OMS2 pod. Это отдельный Django-пользователь OMS2; пароль администратора OMS1 меняется отдельно в разделе 24:

```powershell
kubectl -n oms exec deployment/oms2 -- python manage.py shell -c "from django.contrib.auth import get_user_model; User=get_user_model(); u, created = User.objects.get_or_create(username='admin', defaults={'email':'admin@example.local','is_staff':True,'is_superuser':True}); u.is_staff=True; u.is_superuser=True; u.set_password('admin'); u.save(); print('created' if created else 'updated')"
```

Ожидаемый вывод:

```text
created
```

или, если пользователь уже существовал и пароль был обновлен:

```text
updated
```

Django admin станет доступен по адресу:

```text
http://ops.oms.test/oms2/admin/
```

Важно: на этом шаге адрес еще не работает. Он открывается после раздела 9 (записи в hosts) и раздела 10 (применение Gateway API). Проверка Django admin входит в раздел 11.

### 8.2. Установить Node-RED

Node-RED работает вне kind отдельным Docker-контейнером. Установка контейнера, подключение к Docker-сети `kind`, определение IP узла и NodePort RabbitMQ, установка модуля AMQP, импорт RabbitMQ flow, настройка узла `RabbitMQ OMS Broker` и проверка описаны в отдельном документе:

`platform/docs/NODE_RED_KIND_SETUP.md` (разделы 1-11).

Выполнить его до перехода к разделу 9. На этом шаге Gateway ещё не установлен, поэтому панель problem events не импортируется.

Панель problem events устанавливается после разделов 10-11, когда Gateway `ops.oms.test` уже работает:

`platform/docs/NODE_RED_PROBLEM_EVENTS_DASHBOARD.md`

Порядок строгий: сначала `NODE_RED_KIND_SETUP.md`, затем `NODE_RED_PROBLEM_EVENTS_DASHBOARD.md`.

Инфраструктура и сервисы развернуты. Дальше — hosts (9), Gateway API (10) и проверка доступа (11). Точка завершения развертывания нового кластера — раздел 11.1.

## 9. Настроить локальный DNS через hosts

Откройте файл от имени администратора:

```text
C:\Windows\System32\drivers\etc\hosts
```

Добавьте строку:

```text
127.0.0.1 api.oms.test
127.0.0.1 ops.oms.test
127.0.0.1 prometheus.oms.local
127.0.0.1 kafka.oms.local
127.0.0.1 rabbitmq.oms.local
127.0.0.1 mailhog.oms.local
```

Проверить:

```powershell
ping api.oms.test
ping ops.oms.test
ping prometheus.oms.local
ping kafka.oms.local
ping rabbitmq.oms.local
ping mailhog.oms.local
```

Должно резолвиться в `127.0.0.1`.

## 10. Применить Gateway API

```powershell
kubectl apply -f platform/k8s/gateway/
kubectl wait -n oms --for=condition=Programmed gateway/oms-gateway --timeout=300s
```

Проверить:

```powershell
kubectl get gatewayclass eg
kubectl -n oms get gateway,httproute
```

Ожидаемо:

```text
NAME                                            CLASS   ADDRESS      PROGRAMMED   AGE
gateway.gateway.networking.k8s.io/oms-gateway   eg      172.18.0.2   True         14s

NAME                                                    HOSTNAMES                  AGE
httproute.gateway.networking.k8s.io/kafka-ui            ["kafka.oms.local"]        14s
httproute.gateway.networking.k8s.io/mailhog             ["mailhog.oms.local"]      14s
httproute.gateway.networking.k8s.io/oms-api             ["api.oms.test"]           14s
httproute.gateway.networking.k8s.io/oms-api-anonymous   ["api.oms.test"]           14s
httproute.gateway.networking.k8s.io/oms-ops             ["ops.oms.test"]           14s
httproute.gateway.networking.k8s.io/oms-ops-health      ["ops.oms.test"]           14s
httproute.gateway.networking.k8s.io/prometheus          ["prometheus.oms.local"]   14s
httproute.gateway.networking.k8s.io/rabbitmq            ["rabbitmq.oms.local"]     14s
```

Маршруты заданы в `platform/k8s/gateway/httproutes.yaml`, CORS для API - в `platform/k8s/gateway/securitypolicy-cors.yaml`.

Устройство Gateway API, порядок установки и проверки описаны в `platform/docs/GATEWAY_API.md`.

## 11. Проверить доступ без port-forward

Теперь отдельные терминалы с `kubectl port-forward` не нужны.

Операционные health-проверки доступны на `ops.oms.test` под префиксом `/omsN`. Публичный `api.oms.test/health` обслуживает только OMS1, поэтому для проверки всех сервисов он не подходит.

Проверить health endpoints OMS1-OMS5:

```powershell
curl.exe -s -o NUL -w "oms1 %{http_code}`n" http://ops.oms.test/oms1/health
curl.exe -s -o NUL -w "oms2 %{http_code}`n" http://ops.oms.test/oms2/health
curl.exe -s -o NUL -w "oms3 %{http_code}`n" http://ops.oms.test/oms3/health
curl.exe -s -o NUL -w "oms4 %{http_code}`n" http://ops.oms.test/oms4/health
curl.exe -s -o NUL -w "oms5 %{http_code}`n" http://ops.oms.test/oms5/health
```

Ожидаемые ответы: каждый вызов печатает `200`.

Проверить liveness endpoints OMS1-OMS5:

```powershell
curl.exe -s -o NUL -w "oms1 %{http_code}`n" http://ops.oms.test/oms1/health/live
curl.exe -s -o NUL -w "oms2 %{http_code}`n" http://ops.oms.test/oms2/health/live
curl.exe -s -o NUL -w "oms3 %{http_code}`n" http://ops.oms.test/oms3/health/live
curl.exe -s -o NUL -w "oms4 %{http_code}`n" http://ops.oms.test/oms4/health/live
curl.exe -s -o NUL -w "oms5 %{http_code}`n" http://ops.oms.test/oms5/health/live
```

Ожидаемо: каждый вызов печатает `200`.

Проверить readiness endpoints с проверкой зависимостей OMS1-OMS5:

```powershell
curl.exe -s -o NUL -w "oms1 %{http_code}`n" http://ops.oms.test/oms1/health/ready
curl.exe -s -o NUL -w "oms2 %{http_code}`n" http://ops.oms.test/oms2/health/ready
curl.exe -s -o NUL -w "oms3 %{http_code}`n" http://ops.oms.test/oms3/health/ready
curl.exe -s -o NUL -w "oms4 %{http_code}`n" http://ops.oms.test/oms4/health/ready
curl.exe -s -o NUL -w "oms5 %{http_code}`n" http://ops.oms.test/oms5/health/ready
```

Ожидаемо: каждый вызов печатает `200`. Ответ `503` означает, что сервис не видит БД или Kafka; у OMS1 дополнительно проверяется JWT signing key, у OMS2 - ключи персональных данных.

Оба варианта URL работают во всех сервисах без редиректа: `/health` и `/health/`, `/health/live` и `/health/live/`, `/health/ready` и `/health/ready/`. В командах выше используется единый стиль без слэша на конце.

Проверить вспомогательные UI:

```powershell
curl.exe http://prometheus.oms.local/-/ready
curl.exe -i http://kafka.oms.local
curl.exe http://rabbitmq.oms.local
curl.exe http://mailhog.oms.local
```

Проверить Django admin OMS2:

```powershell
curl.exe -s -o NUL -w "%{http_code}`n" -H "Host: ops.oms.test" http://127.0.0.1/oms2/admin/
```

Ожидаемо: `302` (редирект на страницу входа `/oms2/admin/login/`). Если получен `000`, Gateway еще не применен: проверить `kubectl -n oms get gateway,httproute` и `kubectl -n envoy-gateway-system get svc`.

Проверить статику Django admin. Без маршрута `/oms2/static` страница входа открывается без CSS и JS:

```powershell
curl.exe -s -o NUL -w "%{http_code}`n" -H "Host: ops.oms.test" http://127.0.0.1/oms2/static/admin/css/base.css
```

Ожидаемо: `200`.

### 11.1. Кластер создан

Если все pod-ы `1/1 Running`, Gateway `Programmed=True`, а health/live/ready endpoints вернули `200`, развертывание нового кластера завершено. Дальше — проверка API (12), Postman (13) и обслуживание (14+).

Проверить, что internal service secrets попали в OMS3 и OMS5:

```powershell
kubectl -n oms exec deploy/oms5 -- python -c "from app.settings import settings; print(len(settings.oms2_service_secret or ''), len(settings.oms5_internal_service_secret or ''))"
kubectl -n oms exec deploy/oms3 -- python -c "from app.settings import settings; print(len(settings.oms5_internal_service_secret or ''))"
```

Ожидаемо: OMS5 печатает два числа больше `0`, OMS3 - одно число больше `0`. Если получен `0`, пересоздать `oms3-secret` и `oms5-secret` по разделу 8 и перезапустить `deployment/oms3` и `deployment/oms5`.

Смена паролей и secrets в эту точку не входит: она описана в разделе 24.

### 11.2. Установить панель problem events

Node-RED уже установлен по `platform/docs/NODE_RED_KIND_SETUP.md`, Gateway работает. Панель problem events устанавливается отдельным flow по документу:

`platform/docs/NODE_RED_PROBLEM_EVENTS_DASHBOARD.md`

Документ описывает модуль Dashboard 2.0, импорт `platform/k8s/node_red/Node-RED_dashboard_problem_events.json`, адрес `http://localhost:1880/ops/problem-events`, проверку и troubleshooting. Панель не входит в обязательную точку завершения кластера из раздела 11.1; её можно установить позже. Порядок остаётся тем же: сначала `NODE_RED_KIND_SETUP.md`, затем `NODE_RED_PROBLEM_EVENTS_DASHBOARD.md`.

## 12. Основные API через Gateway

Публичный API доступен по `http://api.oms.test/v1/...`; имена OMS1–OMS5 в публичных URL не используются. Gateway маршрутизирует `/v1/...` по доменным префиксам. Health-проверки в этом разделе остаются операционными и используют `/omsN/health`.

Все маршруты `/v1/...` на `api.oms.test`, кроме `/v1/auth/token`, `/v1/shift-offers` и `/health`, защищены JWT policy Gateway. Запрос без `Authorization: Bearer $token` получает `401` с телом `Jwt is missing` еще до обращения к сервису. Токен получают в блоке OMS1 ниже; переменная `$token` живет в текущей сессии PowerShell.

### OMS1 auth

Проверить health:

```powershell
curl.exe http://api.oms.test/health
```

Получить пользовательский JWT. Пароль `admin` задается переменной `ADMIN_INITIAL_PASSWORD` в `.env.k8s.oms1`; сочетание `admin/admin` работает только на пустой базе с дефолтным seed.

```powershell
$adminPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^ADMIN_INITIAL_PASSWORD=' }) -replace '^ADMIN_INITIAL_PASSWORD=', ''
$body = @{username="admin";password=$adminPassword} | ConvertTo-Json -Compress
$token = (curl.exe -s -X POST http://api.oms.test/v1/auth/token -H "Content-Type: application/json" -d $body | ConvertFrom-Json).access_token
$token
```

Ответ содержит `access_token`, `token_type` и `expires_at`; поля `expires_in` нет. Токен действует один час.

### OMS2 employee

OMS2 API требует пользовательский JWT в заголовке `Authorization`. Публичные пути версионированы: `http://api.oms.test/v1/...`.

Создание person:

```powershell
$person = @{surname="Иванов";firstname="Иван";patronymic="Иванович";gender="M"} | ConvertTo-Json -Compress
curl.exe -s -X POST http://api.oms.test/v1/people -H "Content-Type: application/json" -H "Authorization: Bearer $token" -d $person
```

Допустимые значения `gender`: `M`, `F`, `U`.

### OMS3 reports

OMS3 принимает только отчет `shifts`; поля называются `reportType` и `filter` (camelCase). Отчет `employee_summary` в текущей версии не реализован и останется в статусе `queued`.

```powershell
$report = @{reportType="shifts";filter=@{startsAtFrom="2026-01-01T00:00:00Z";startsAtTo="2026-01-31T23:59:59Z"}} | ConvertTo-Json -Compress -Depth 5
curl.exe -s -i -X POST http://api.oms.test/v1/report-tasks -H "Content-Type: application/json" -H "Authorization: Bearer $token" -d $report
```

Ожидаемо: `202 Accepted`, заголовок `Location: /v1/report-tasks/<task_id>` и `retry-after: 5`. Статус задачи проверять через `GET /v1/report-tasks/<task_id>`.

### OMS4 notifications

```powershell
curl.exe -s -X POST http://api.oms.test/v1/notifications/email -H "Content-Type: application/json" -H "Authorization: Bearer $token" -d '{"to":"user@example.com","subject":"Test","body":"Test message"}'
```

Ожидаемо: `200 OK`. Очередь `oms4.email.send` разбирает `oms4-email-worker`, письмо появляется в MailHog UI `http://mailhog.oms.local` (или `http://localhost:8025` после `kubectl -n oms port-forward service/mailhog 8025:8025`).

### OMS5 operations

```powershell
curl.exe -s -X POST http://api.oms.test/v1/clients -H "Content-Type: application/json" -H "Authorization: Bearer $token" -d '{"name":"ООО Клиент","external_id":"CLIENT-0001"}'
```

Ожидаемо: `201 Created`. OMS5 требует пользовательский JWT с ролью `manager`, `supervisor` или `administrator`; Gateway проверяет JWT до маршрутизации.

## 13. Postman

В проекте есть две коллекции:

```text
platform/contracts/postman_oms_public_collection.json
platform/contracts/postman_oms_ops_collection.json
```

Обе используют переменные:

```text
api_base_url = http://api.oms.test
ops_base_url = http://ops.oms.test
```

Публичные запросы находятся в public collection, операторские — в ops collection. Коллекции собираются из service-owned `api/openapi.yaml` генератором `platform/scripts/generate_openapi_bundles.py`. Полный workflow, состав bundles и правила изменения контрактов: `platform/docs/POSTMAN_OPENAPI_WORKFLOW.md`. Версионирование API и коммиты в несколько репозиториев: `platform/docs/API_VERSIONING_AND_REPO_COMMITS.md`. Проверки контрактов и bundles в CI: `platform/docs/CI_CHECKS.md`.

## 14. Постоянные данные OMS1, OMS2, OMS3, OMS4 и OMS5 Postgres

OMS1, OMS2, OMS3, OMS4 и OMS5 Postgres используют статические `PersistentVolume`, которые хранят данные не внутри pod и не внутри временного local-path volume kind, а в host-папках проекта:

```text
D:\ProjectsDocker\extrawork\.runtime\oms1-postgres-data
D:\ProjectsDocker\extrawork\.runtime\oms2-postgres-data
D:\ProjectsDocker\extrawork\.runtime\oms3-postgres-data
D:\ProjectsDocker\extrawork\.runtime\oms4-postgres-data
D:\ProjectsDocker\extrawork\.runtime\oms5-postgres-data
D:\ProjectsDocker\extrawork\.runtime\oms3-reports-data
```

Эти папки монтируются в kind node через `platform/k8s/kind-cluster.yaml`:

```text
host:      D:\ProjectsDocker\extrawork\.runtime\oms1-postgres-data
kind node: /mnt/oms-data/oms1-postgres-data
pod:       /var/lib/postgresql/data

host:      D:\ProjectsDocker\extrawork\.runtime\oms3-postgres-data
kind node: /mnt/oms-data/oms3-postgres-data
pod:       /var/lib/postgresql/data

host:      D:\ProjectsDocker\extrawork\.runtime\oms4-postgres-data
kind node: /mnt/oms-data/oms4-postgres-data
pod:       /var/lib/postgresql/data

host:      D:\ProjectsDocker\extrawork\.runtime\oms3-reports-data
kind node: /mnt/oms-data/oms3-reports-data
pod:       /data/reports

host:      D:\ProjectsDocker\extrawork\.runtime\oms2-postgres-data
kind node: /mnt/oms-data/oms2-postgres-data
pod:       /var/lib/postgresql/data

host:      D:\ProjectsDocker\extrawork\.runtime\oms5-postgres-data
kind node: /mnt/oms-data/oms5-postgres-data
pod:       /var/lib/postgresql/data
```

Файлы данных не коммитятся в Git. Папка `.runtime/` добавлена в `.gitignore`.

### Проверить PVC/PV

```powershell
kubectl -n oms get pvc
kubectl get pv -o custom-columns='NAME:.metadata.name,PHASE:.status.phase,CLAIM:.spec.claimRef.name,HOSTPATH:.spec.hostPath.path'
```

Ожидаемо: семь PVC (`oms1-postgres-data` ... `oms5-postgres-data`, `oms3-reports-data`, `data-opensearch-0`) и семь PV в статусе `Bound`. У шести статических PV в колонке `HOSTPATH` пути `/mnt/oms-data/oms1-postgres-data` ... `/mnt/oms-data/oms3-reports-data`, то есть данные идут на host, а не внутрь kind node. У динамического PV для `data-opensearch-0` в `HOSTPATH` будет путь вида `/var/local-path-provisioner/pvc-..._oms_data-opensearch-0`: его создает local-path provisioner из StorageClass `standard`.

Полный YAML отдельного PV (`kubectl get pv <name> -o yaml`) для проверки не нужен. Он полезен только когда надо разобрать детали: `reclaimPolicy`, `nodeAffinity`, фактический `hostPath`.

### Проверить файлы на host

```powershell
Get-ChildItem -LiteralPath ".runtime\oms1-postgres-data"
Get-ChildItem -LiteralPath ".runtime\oms2-postgres-data"
Get-ChildItem -LiteralPath ".runtime\oms3-postgres-data"
Get-ChildItem -LiteralPath ".runtime\oms4-postgres-data"
Get-ChildItem -LiteralPath ".runtime\oms5-postgres-data"
Get-ChildItem -LiteralPath ".runtime\oms3-reports-data"
```

### Проверить mount внутри kind node

```powershell
docker exec oms-cluster-control-plane ls -la /mnt/oms-data/oms1-postgres-data
docker exec oms-cluster-control-plane ls -la /mnt/oms-data/oms2-postgres-data
docker exec oms-cluster-control-plane ls -la /mnt/oms-data/oms3-postgres-data
docker exec oms-cluster-control-plane ls -la /mnt/oms-data/oms4-postgres-data
docker exec oms-cluster-control-plane ls -la /mnt/oms-data/oms5-postgres-data
docker exec oms-cluster-control-plane ls -la /mnt/oms-data/oms3-reports-data
```

### Проверить доступность БД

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

Оба варианта URL отвечают одинаково: `/health/ready` и `/health/ready/` возвращают `200` или `503` без редиректа. То же для `/health` и `/health/live`.

Использовать именно `curl.exe`: в PowerShell `curl` - это алиас `Invoke-WebRequest`, и `-w "%{http_code}"` с ним не работает.

### Пересоздание kind-кластера без потери данных OMS1, OMS2, OMS3, OMS4 и OMS5

Данные сохранятся, если не удалять папку:

```text
.runtime\oms1-postgres-data
.runtime\oms2-postgres-data
.runtime\oms3-postgres-data
.runtime\oms4-postgres-data
.runtime\oms5-postgres-data
.runtime\oms3-reports-data
```

Порядок:

```powershell
kind delete cluster --name oms-cluster
New-Item -ItemType Directory -Path ".runtime\oms1-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms2-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms3-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms4-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms5-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms3-reports-data" -Force
kind create cluster --config platform/k8s/kind-cluster.yaml
kubectl config use-context kind-oms-cluster
```

Затем применить manifests:

```powershell
kubectl apply -f platform/k8s/namespace.yaml
kubectl apply -f platform/k8s/kafka-dev.yaml
kubectl apply -f platform/k8s/rabbitmq-dev.yaml
kubectl apply -f platform/k8s/prometheus.yaml
kubectl apply -f OMS2/k8s/postgres.yaml
kubectl apply -f OMS2/k8s/configmap.yaml -f OMS2/k8s/deployment.yaml -f OMS2/k8s/operations-consumer.yaml -f OMS2/k8s/outbox-worker.yaml -f OMS2/k8s/service.yaml
```

Postgres pod подключит существующие файлы из `.runtime\oms2-postgres-data` автоматически.

### Ручной backup текущего kind local-path volume

Если данные еще находятся в старом kind local-path volume, остановить OMS2 и Postgres:

```powershell
kubectl -n oms scale deployment/oms2 --replicas=0
kubectl -n oms scale deployment/oms2-postgres --replicas=0
```

Скопировать данные из kind node на host:

```powershell
docker cp "oms-cluster-control-plane:/var/local-path-provisioner/<pv-folder>" ".runtime\oms2-postgres-data"
```

Вернуть сервисы:

```powershell
kubectl -n oms scale deployment/oms2-postgres --replicas=1
kubectl -n oms scale deployment/oms2 --replicas=1
```

## 15. Правильное завершение работы перед перезагрузкой или выключением ПК

Если нужно перезагрузить Windows, выйти из Docker Desktop или выключить host PC, не закрывайте Docker Desktop сразу при работающем kind-кластере. Сначала остановите Node-RED, workloads и kind node container. Это снижает риск зависания Docker Desktop на `Quit` и дает Postgres время корректно завершить работу.

### Вариант A. Остановить работу и сохранить kind-кластер

Используйте этот вариант для обычной перезагрузки ПК. Kubernetes objects сохраняются внутри kind node container, а данные OMS1, OMS2, OMS3, OMS4 и OMS5 Postgres и файлы отчетов OMS3 остаются на host в `.runtime\oms1-postgres-data`, `.runtime\oms2-postgres-data`, `.runtime\oms3-postgres-data`, `.runtime\oms4-postgres-data`, `.runtime\oms5-postgres-data` и `.runtime\oms3-reports-data`.

Перейти в каталог проекта:

```powershell
cd D:\ProjectsDocker\extrawork
kubectl config use-context kind-oms-cluster
```

Проверить текущее состояние:

```powershell
kubectl -n oms get pods
kubectl -n oms get pvc
```

Остановить прикладные сервисы, чтобы они перестали обращаться к Kafka и Postgres:

```powershell
kubectl -n oms scale deployment/oms1 --replicas=0
kubectl -n oms scale deployment/oms2 --replicas=0
kubectl -n oms scale deployment/oms2-operations-consumer --replicas=0
kubectl -n oms scale deployment/oms2-outbox-worker --replicas=0
kubectl -n oms scale deployment/oms3 --replicas=0
kubectl -n oms scale deployment/oms4 --replicas=0
kubectl -n oms scale deployment/oms5 --replicas=0
```

Команды `oms2-operations-consumer` и `oms2-outbox-worker` останавливают deployment-ы, которые создают pod-ы `oms2-operations-consumer-78bbc56d8b-*` и `oms2-outbox-worker-84668cfbbf-*`. Масштабировать нужно deployment, а не отдельный pod: удаленный pod deployment создаст заново.

Node-RED работает как отдельный Docker container вне kind и не управляется через `kubectl`:

```powershell
docker stop mynodered
docker ps -a --filter "name=mynodered"
```

Остановить workers, audit pipeline и инфраструктурные сервисы после приложений:

```powershell
kubectl -n oms scale deployment/oms3-problem-event-worker --replicas=0
kubectl -n oms scale deployment/oms3-problem-event-relay --replicas=0
kubectl -n oms scale deployment/oms3-audit-relay --replicas=0
kubectl -n oms scale deployment/oms4-email-worker --replicas=0
kubectl -n oms scale deployment/oms4-problem-event-worker --replicas=0
kubectl -n oms scale deployment/oms4-problem-event-relay --replicas=0
kubectl -n oms scale deployment/oms4-audit-relay --replicas=0
kubectl -n oms scale deployment/audit-consumer --replicas=0
kubectl -n oms scale deployment/kafka-audit-lag-exporter --replicas=0
kubectl -n oms scale deployment/opensearch-exporter --replicas=0
kubectl -n oms scale deployment/opensearch-dashboards --replicas=0
kubectl -n oms scale statefulset/opensearch --replicas=0
kubectl -n oms scale deployment/akhq --replicas=0
kubectl -n oms scale statefulset/kafka --replicas=0
kubectl -n oms scale deployment/rabbitmq --replicas=0
kubectl -n oms scale deployment/mailhog --replicas=0
kubectl -n oms scale deployment/prometheus --replicas=0
kubectl -n oms scale deployment/kube-state-metrics --replicas=0
kubectl -n oms scale deployment/oms1-postgres --replicas=0
kubectl -n oms scale deployment/oms2-postgres --replicas=0
kubectl -n oms scale deployment/oms3-postgres --replicas=0
kubectl -n oms scale deployment/oms4-postgres --replicas=0
kubectl -n oms scale deployment/oms5-postgres --replicas=0

# DaemonSet нельзя остановить через scale deployment и нельзя вернуть
# командой kubectl scale deployment --all. При запуске его нужно
# применить заново по разделу 16.4.
kubectl -n oms delete daemonset prometheus-node-exporter
```

Kafka — это StatefulSet, поэтому `kubectl -n oms scale deployment --all --replicas=0` её не остановит. Команда выше выключает её отдельно, а PVC `data-kafka-0` сохраняет топики, сообщения и offsets consumer-групп между запусками.

`prometheus-node-exporter` — это DaemonSet, а не Deployment. Команда `kubectl -n oms scale deployment --all --replicas=1` из раздела 16.5 не восстанавливает его и не запускает pod node-exporter. Если после запуска пропустить раздел 16.4, Prometheus останется без метрик `node_cpu_seconds_total` и `node_memory_*`. В Freelens графики Cluster CPU/Memory будут пустыми, а в логах появится `Metrics not available`. Метрики `kubectl top` при этом продолжат работать, потому что их отдает `metrics-server`, а не Prometheus.

Дождаться удаления pod-ов в namespace `oms`:

```powershell
kubectl -n oms get pods -w
```

Когда pod-ов в `oms` больше нет или все нужные pod-ы уже terminating/removed, остановить kind node container:

```powershell
docker stop oms-cluster-control-plane
```

Проверить, что container остановлен:

```powershell
docker ps -a --filter "name=oms-cluster-control-plane"
```

После этого можно делать `Quit` в Docker Desktop или перезагружать Windows.

### Вариант B. Полностью удалить kind-кластер

Используйте этот вариант, если кластер нужно пересоздать с нуля или Docker Desktop нестабилен. Kubernetes objects будут удалены, но данные OMS1, OMS2, OMS3, OMS4 и OMS5 Postgres, а также файлы отчетов OMS3 сохранятся, если не удалять папки `.runtime\oms1-postgres-data`, `.runtime\oms2-postgres-data`, `.runtime\oms3-postgres-data`, `.runtime\oms4-postgres-data`, `.runtime\oms5-postgres-data` и `.runtime\oms3-reports-data`.

```powershell
cd D:\ProjectsDocker\extrawork
kubectl config use-context kind-oms-cluster
# Остановить OMS-сервисы и Postgres перед удалением кластера
kubectl -n oms scale deployment/oms1 --replicas=0
kubectl -n oms scale deployment/oms1-postgres --replicas=0
kubectl -n oms scale deployment/oms2 --replicas=0
kubectl -n oms scale deployment/oms2-operations-consumer --replicas=0
kubectl -n oms scale deployment/oms2-outbox-worker --replicas=0
kubectl -n oms scale deployment/oms2-postgres --replicas=0
kubectl -n oms scale deployment/oms3 --replicas=0
kubectl -n oms scale deployment/oms3-postgres --replicas=0
kubectl -n oms scale deployment/oms4 --replicas=0
kubectl -n oms scale deployment/oms4-postgres --replicas=0
kubectl -n oms scale deployment/oms5 --replicas=0
kubectl -n oms scale deployment/oms5-postgres --replicas=0
docker stop mynodered
kind delete cluster --name oms-cluster
```

После удаления кластера можно выходить из Docker Desktop или перезагружать ПК. Для следующего запуска создайте кластер заново по шагам 4-10 или быстрому сценарию из раздела 23.

### Если Docker Desktop уже завис на quit

Если Docker Desktop уже завис и Docker CLI возвращает `500 Internal Server Error` для `dockerDesktopLinuxEngine`, значит backend находится в полузавершенном состоянии. Попробуйте в отдельном PowerShell:

```powershell
wsl --shutdown
```

Если окно Docker Desktop все еще не закрывается, завершите процессы через Task Manager:

```text
Docker Desktop
com.docker.backend
```

После принудительного завершения запустите Docker Desktop заново и проверьте:

```powershell
docker version
wsl -l -v
kind get clusters
```

Важно: перед удалением кластера сохраните `oms1-secret`, `oms2-secret`, `oms3-secret`, `oms4-secret` и `oms5-secret` в `.env.k8s.oms1` скриптом `platform/scripts/save-k8s-secrets.ps1` (раздел 24.4). Не удаляйте `.runtime\oms1-postgres-data`, `.runtime\oms2-postgres-data`, `.runtime\oms3-postgres-data`, `.runtime\oms4-postgres-data`, `.runtime\oms5-postgres-data` и `.runtime\oms3-reports-data`, если нужно сохранить базы данных и файлы отчетов OMS1, OMS2, OMS3, OMS4 и OMS5.

## 16. Запуск после перезагрузки компьютера или Docker Desktop

После перезагрузки Windows или Docker Desktop kind-кластер может быть остановлен вместе с Docker container `oms-cluster-control-plane`.

### 16.1. Проверить Docker и kind

```powershell
docker ps
kind get clusters
kubectl config current-context
kubectl get nodes
```

Ожидаемо:

```text
oms-cluster
kind-oms-cluster
```

Если context не выбран:

```powershell
kubectl config use-context kind-oms-cluster
```

Если `kind get clusters` не показывает `oms-cluster`, кластер удален или Docker потерял контейнер kind node. Нужно создать кластер заново по шагам 4-10 или выполнить быстрый сценарий из раздела 23.

### 16.2. Поднять существующий kind node container

Проверить состояние kind node container:

```powershell
docker ps -a --filter "name=oms-cluster-control-plane"
```

Если контейнер существует и уже запущен, `STATUS` будет вида:

```text
Up ...
```

Если контейнер существует, но остановлен, `STATUS` будет вида:

```text
Exited ...
```

Запустить контейнер, только если он еще не запущен:

```powershell
if (-not (docker ps --filter "name=oms-cluster-control-plane" --format "{{.Names}}")) { docker start oms-cluster-control-plane }
```

Ожидаемый вывод:

```text
# Сценарий 1: контейнер уже запущен, например Docker Desktop поднял его автоматически.
# Команда ничего не выводит.

# Сценарий 2: контейнер был остановлен и сейчас запущен командой docker start.
oms-cluster-control-plane
```

После этого выбрать context и проверить node:

```powershell
kubectl config use-context kind-oms-cluster
kubectl get nodes
```

Ожидаемо:

```text
NAME                        STATUS   ROLES           AGE   VERSION
oms-cluster-control-plane   Ready    control-plane   ...   ...
```

### 16.3. Проверить и дождаться системных pod

```powershell
kubectl get pods -A
kubectl wait -n envoy-gateway-system --for=condition=Available deployment/envoy-gateway --timeout=180s
kubectl get nodes --no-headers | Where-Object { $_ -notmatch ' Ready ' } | ForEach-Object { throw "Kubernetes node is not Ready: $_" }
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl -n kube-system patch deployment metrics-server --type='strategic' -p='{"spec":{"template":{"spec":{"containers":[{"name":"metrics-server","args":["--cert-dir=/tmp","--secure-port=10250","--kubelet-preferred-address-types=InternalIP,Hostname","--kubelet-use-node-status-port","--kubelet-insecure-tls","--metric-resolution=15s"]}]}}}}'
kubectl -n kube-system rollout status deployment/metrics-server --timeout=180s
```

`metrics-server` отвечает за `kubectl top` и live-потребление pod/node. Графики Cluster CPU/Memory в Freelens строятся по Prometheus, поэтому одного `metrics-server` недостаточно. Prometheus и node-exporter восстанавливаются отдельным шагом 16.4.

### 16.4. Восстановить Prometheus и метрики для Freelens

`prometheus-node-exporter` - это DaemonSet. При остановке из раздела 15 он удаляется, а `kubectl scale deployment --all` не создает его заново. Без node-exporter Prometheus не получает метрики `node_cpu_seconds_total` и `node_memory_*`, поэтому Freelens показывает пустые графики Cluster CPU/Memory или `Metrics not available`. Deployment-ы `prometheus` и `kube-state-metrics` тоже могли остаться с replicas `0`.

Применить manifest и дождаться rollout:

```powershell
kubectl apply -f platform/k8s/prometheus.yaml
kubectl -n oms rollout status deployment/prometheus --timeout=180s
kubectl -n oms rollout status deployment/kube-state-metrics --timeout=180s
kubectl -n oms rollout status daemonset/prometheus-node-exporter --timeout=180s
```

Проверить, что DaemonSet создал pod, а service получил endpoint:

```powershell
kubectl -n oms get ds prometheus-node-exporter
kubectl -n oms get pods -l app=prometheus-node-exporter
kubectl -n oms get endpointslice -l kubernetes.io/service-name=prometheus-node-exporter
```

Ожидаемо: `DESIRED` и `READY` равны `1`, pod в состоянии `Running`, в `ENDPOINTS` указан адрес вида `<pod-ip>:9100`, а не `<none>`.

Проверить, что Prometheus получает метрики узла:

```powershell
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/-/ready"
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=count(node_memory_MemTotal_bytes)"
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=count(node_cpu_seconds_total)"
```

Ожидаемо: readiness возвращает `Prometheus Server is Ready.`. `count(node_memory_MemTotal_bytes)` возвращает `1`, то есть Prometheus видит единственный узел kind-кластера. `count(node_cpu_seconds_total)` возвращает непустой result; его значение равно числу CPU-series и не должно быть `0` или пустым. В Freelens графики Cluster CPU/Memory заполняются в течение 1-2 минут.

### 16.5. Запустить все workloads повторно

Если namespace и deployments существуют, поднять replicas всех deployment-ов обратно до `1`. Это обязательно после корректного завершения из пункта 15, потому что там deployments были остановлены через `scale --replicas=0`. Команда `deployment --all` включает все PostgreSQL deployment-ы, OMS-сервисы, workers и системные приложения namespace `oms`.

```powershell
kubectl -n oms scale deployment --all --replicas=1
kubectl -n oms wait --for=condition=available deployment --all --timeout=300s
```

OpenSearch и Kafka — это StatefulSet, поэтому `deployment --all` их не поднимает. Вернуть их отдельно и дождаться готовности:

```powershell
kubectl -n oms scale statefulset/opensearch --replicas=1
kubectl -n oms rollout status statefulset/opensearch --timeout=300s
kubectl -n oms scale statefulset/kafka --replicas=1
kubectl -n oms rollout status statefulset/kafka --timeout=300s
```

`oms2-operations-consumer` и `oms2-outbox-worker` входят в `deployment --all`. Если нужно поднять или проверить их отдельно:

```powershell
kubectl -n oms scale deployment/oms2-operations-consumer --replicas=1
kubectl -n oms scale deployment/oms2-outbox-worker --replicas=1
kubectl -n oms rollout status deployment/oms2-operations-consumer --timeout=180s
kubectl -n oms rollout status deployment/oms2-outbox-worker --timeout=180s
```

Если DaemonSet `prometheus-node-exporter` отсутствует, применить manifest еще раз и дождаться rollout:

```powershell
kubectl apply -f platform/k8s/prometheus.yaml
kubectl -n oms rollout status daemonset/prometheus-node-exporter --timeout=180s
```

Если перед запуском `kubectl -n oms get pods` показывает:

```text
No resources found in oms namespace.
```

это нормально для сценария после корректной остановки: deployments существуют, но их replicas равны `0`.

Дождаться готовности:

```powershell
kubectl -n oms get pods -w
```

Проверить, что стандартные и Prometheus-метрики доступны после восстановления:

```powershell
kubectl top nodes
kubectl top pods -A
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/-/ready"
```

Ожидаемо в итоге:

```text
kafka-...           1/1   Running
rabbitmq-...        1/1   Running
akhq-...            1/1   Running
prometheus-...      1/1   Running
kube-state-metrics-... 1/1 Running
oms1-...            1/1   Running
oms2-...            1/1   Running
oms2-operations-consumer-... 1/1 Running
oms2-outbox-worker-... 1/1 Running
oms2-postgres-...   1/1   Running
oms3-...            1/1   Running
oms3-postgres-...   1/1   Running
oms4-...            1/1   Running
oms4-postgres-...   1/1   Running
oms5-...            1/1   Running
prometheus-node-exporter-... 1/1 Running
```

Если deployments отсутствуют, применить манифесты заново:

```powershell
kubectl apply -f platform/k8s/namespace.yaml
kubectl apply -f platform/k8s/kafka-dev.yaml
kubectl apply -f platform/k8s/rabbitmq-dev.yaml
kubectl apply -f platform/k8s/mailhog.yaml
kubectl apply -f platform/k8s/kafka-ui.yaml
kubectl apply -f platform/k8s/prometheus.yaml
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl -n kube-system patch deployment metrics-server --type='strategic' -p='{"spec":{"template":{"spec":{"containers":[{"name":"metrics-server","args":["--cert-dir=/tmp","--secure-port=10250","--kubelet-preferred-address-types=InternalIP,Hostname","--kubelet-use-node-status-port","--kubelet-insecure-tls","--metric-resolution=15s"]}]}}}}'
kubectl -n kube-system rollout status deployment/metrics-server --timeout=180s
$oms2PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_POSTGRES_PASSWORD=' }) -replace '^OMS2_POSTGRES_PASSWORD=', ''
$oms2SecretKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_SECRET_KEY=' }) -replace '^OMS2_SECRET_KEY=', ''
$oms2ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_SERVICE_SECRET=' }) -replace '^OMS2_SERVICE_SECRET=', ''
$oms2PasswordForUrl = [Uri]::EscapeDataString($oms2PostgresPassword)
$oms2PersonalEncryptionKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^PERSON_DATA_ENCRYPTION_KEY=' }) -replace '^PERSON_DATA_ENCRYPTION_KEY=', ''
$oms2PersonalHmacKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^PERSON_IDENTIFIER_HMAC_KEY=' }) -replace '^PERSON_IDENTIFIER_HMAC_KEY=', ''
$oms3PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS3_POSTGRES_PASSWORD=' }) -replace '^OMS3_POSTGRES_PASSWORD=', ''
$oms3ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS3_SERVICE_SECRET=' }) -replace '^OMS3_SERVICE_SECRET=', ''
$oms3PasswordForUrl = [Uri]::EscapeDataString($oms3PostgresPassword)
$oms4PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS4_POSTGRES_PASSWORD=' }) -replace '^OMS4_POSTGRES_PASSWORD=', ''
$oms4ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS4_SERVICE_SECRET=' }) -replace '^OMS4_SERVICE_SECRET=', ''
$oms4PasswordForUrl = [Uri]::EscapeDataString($oms4PostgresPassword)
$oms5PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_POSTGRES_PASSWORD=' }) -replace '^OMS5_POSTGRES_PASSWORD=', ''
$oms5ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_SERVICE_SECRET=' }) -replace '^OMS5_SERVICE_SECRET=', ''
$oms5InternalServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_INTERNAL_SERVICE_SECRET=' }) -replace '^OMS5_INTERNAL_SERVICE_SECRET=', ''
$oms5PasswordForUrl = [Uri]::EscapeDataString($oms5PostgresPassword)
.\platform\scripts\ensure-oms1-jwt-key.ps1 -EnvFile "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
kubectl -n oms create secret generic oms1-secret --from-env-file "D:\ProjectsDocker\extrawork\.env.k8s.oms1" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms2-secret `
  --from-literal=SECRET_KEY="$oms2SecretKey" `
  --from-literal=POSTGRES_PASSWORD="$oms2PostgresPassword" `
  --from-literal=DATABASE_URL="postgis://oms2:$oms2PasswordForUrl@oms2-postgres:5432/oms2" `
  --from-literal=SERVICE_CLIENT_SECRET="$oms2ServiceSecret" `
  --from-literal=PERSON_DATA_ENCRYPTION_KEY="$oms2PersonalEncryptionKey" `
  --from-literal=PERSON_IDENTIFIER_HMAC_KEY="$oms2PersonalHmacKey" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms3-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms3ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms3PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms3:$oms3PasswordForUrl@oms3-postgres:5432/oms3" `
  --from-literal=OMS5_INTERNAL_SERVICE_SECRET="$oms5InternalServiceSecret" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms4-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms4ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms4PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms4:$oms4PasswordForUrl@oms4-postgres:5432/oms4" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms5-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms5ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms5PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms5:$oms5PasswordForUrl@oms5-postgres:5432/oms5" `
  --from-literal=OMS2_SERVICE_SECRET="$oms2ServiceSecret" `
  --from-literal=OMS5_INTERNAL_SERVICE_SECRET="$oms5InternalServiceSecret" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f OMS1/k8s/
kubectl apply -f OMS2/k8s/configmap.yaml -f OMS2/k8s/postgres.yaml -f OMS2/k8s/deployment.yaml -f OMS2/k8s/operations-consumer.yaml -f OMS2/k8s/outbox-worker.yaml -f OMS2/k8s/service.yaml
kubectl apply -f OMS3/k8s/
kubectl apply -f OMS4/k8s/configmap.yaml -f OMS4/k8s/postgres.yaml -f OMS4/k8s/deployment.yaml -f OMS4/k8s/service.yaml
kubectl apply -f OMS5/k8s/
kubectl apply -f platform/k8s/gateway/
kubectl wait -n oms --for=condition=Programmed gateway/oms-gateway --timeout=300s
```

### 16.6. Проверить Gateway и hosts

```powershell
ping api.oms.test
ping ops.oms.test
kubectl -n envoy-gateway-system get pods
kubectl -n oms get gateway,httproute
curl.exe -s -o NUL -w "oms1 %{http_code}`n" http://ops.oms.test/oms1/health
curl.exe -s -o NUL -w "oms2 %{http_code}`n" http://ops.oms.test/oms2/health
curl.exe -s -o NUL -w "oms3 %{http_code}`n" http://ops.oms.test/oms3/health
curl.exe -s -o NUL -w "oms4 %{http_code}`n" http://ops.oms.test/oms4/health
curl.exe -s -o NUL -w "oms5 %{http_code}`n" http://ops.oms.test/oms5/health
```

Ожидаемо: каждый вызов печатает `200`.

### 16.7. Запустить Node-RED

Node-RED работает вне kind как отдельный Docker container `mynodered`:

```powershell
docker start mynodered
docker ps --filter "name=mynodered"
curl.exe -s -o NUL -w "%{http_code}`n" http://localhost:1880
```

Если контейнера нет (после чистого развертывания или удаления), создать его по разделу 8.2.

Ожидаемо: container в состоянии `Up ... (healthy)`, HTTP `200`.

Если после полного удаления и пересоздания кластера `docker start` завершается ошибкой `network kind not found`, подключить контейнер к новой сети и запустить снова:

```powershell
docker network connect kind mynodered
docker start mynodered
```

`docker network connect` для уже подключенного контейнера возвращает ошибку `already exists`; это нормально.

Проверка панели problem events выполняется после её установки по `platform/docs/NODE_RED_PROBLEM_EVENTS_DASHBOARD.md`.

## 17. Управление Kubernetes, kind, Kafka, Gateway и pod

### 17.1. Kubernetes context

Посмотреть context:

```powershell
kubectl config get-contexts
kubectl config current-context
```

Выбрать kind context:

```powershell
kubectl config use-context kind-oms-cluster
```

### 17.2. kind cluster

Посмотреть clusters:

```powershell
kind get clusters
```

Создать cluster:

```powershell
kind create cluster --config platform/k8s/kind-cluster.yaml
```

Остановить kind node container без удаления кластера:

```powershell
docker stop oms-cluster-control-plane
```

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

### 17.3. Namespace OMS

Создать или обновить namespace:

```powershell
kubectl apply -f platform/k8s/namespace.yaml
```

Посмотреть ресурсы namespace:

```powershell
kubectl -n oms get all
kubectl -n oms get deployments
```

Остановить все deployments в namespace через scale to zero:

```powershell
kubectl -n oms scale deployment --all --replicas=0
```

Запустить все deployments обратно, включая OMS1-OMS5, PostgreSQL и workers:

```powershell
kubectl -n oms scale deployment --all --replicas=1
kubectl -n oms wait --for=condition=available deployment --all --timeout=300s
```

Перезапустить все deployments:

```powershell
kubectl -n oms rollout restart deployment --all
kubectl -n oms rollout status deployment --all --timeout=300s
```

### 17.4. Kafka

Применить Kafka manifest:

```powershell
# Только при обновлении кластера, где Kafka ещё была Deployment.
# На новом кластере команда не нужна и ничего не удалит.
kubectl -n oms delete deployment/kafka --ignore-not-found
kubectl apply -f platform/k8s/kafka-dev.yaml
```

Kafka теперь StatefulSet с PVC `data-kafka-0`. Если в кластере остался старый Deployment `kafka`, удалите его до apply: Service не должен одновременно выбирать pod-ы Deployment и StatefulSet. Данные старого pod в `/tmp` не переносятся; топики пересоздаёт init-контейнер audit-consumer.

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

Проверить Kafka pod и service:

```powershell
kubectl -n oms get pods -l app=kafka
kubectl -n oms get svc kafka
kubectl -n oms logs statefulset/kafka --tail=100
```

### 17.4.1. Kafka UI через AKHQ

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

AKHQ подключается к Kafka service `kafka:9092`. Через Gateway UI доступен по адресу:

```text
http://kafka.oms.local
```

### 17.4.2. RabbitMQ management UI

RabbitMQ использует image `rabbitmq:3.13-management`, поэтому management UI уже встроен в pod и открыт service port `15672`.

Проверить service:

```powershell
kubectl -n oms get svc rabbitmq
```

Через Gateway UI доступен по адресу:

```text
http://rabbitmq.oms.local
```

Локальные credentials по умолчанию:

```text
user: oms
password: oms
```

### 17.4.3. Prometheus и метрики для Freelens

Установка OpenLens/Freelens, подключение к kubeconfig и настройка источника Prometheus описаны в `platform/docs/OPENLENS_GUIDE.md`.

Применить Prometheus manifest:

```powershell
kubectl apply -f platform/k8s/prometheus.yaml
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl -n kube-system patch deployment metrics-server --type='strategic' -p='{"spec":{"template":{"spec":{"containers":[{"name":"metrics-server","args":["--cert-dir=/tmp","--secure-port=10250","--kubelet-preferred-address-types=InternalIP,Hostname","--kubelet-use-node-status-port","--kubelet-insecure-tls","--metric-resolution=15s"]}]}}}}'
kubectl -n kube-system rollout status deployment/metrics-server --timeout=180s
```

Проверить deployments и service:

```powershell
kubectl -n oms get deployment prometheus kube-state-metrics
kubectl -n oms rollout status deployment/prometheus
kubectl -n oms rollout status deployment/kube-state-metrics
kubectl -n oms get svc prometheus prometheus-server kube-state-metrics prometheus-node-exporter
kubectl -n oms rollout status daemonset/prometheus-node-exporter
kubectl -n kube-system rollout status deployment/metrics-server
kubectl top nodes
kubectl top pods -A
```

Проверить targets Prometheus через Gateway:

```text
http://prometheus.oms.local/targets
```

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

Проверить наличие CPU/RAM метрик и совместимых Lens labels:

```powershell
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=node_cpu_seconds_total"
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=container_cpu_usage_seconds_total%7Bpod_name%21%3D%22%22%2Ccontainer_name%21%3D%22%22%7D"
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=container_memory_working_set_bytes%7Bpod_name%21%3D%22%22%2Ccontainer_name%21%3D%22%22%7D"
```

Если графики Cluster CPU/Memory в Freelens пустые или в логах есть `Metrics not available`, проверить DaemonSet node-exporter и его endpoints:

```powershell
kubectl -n oms get ds prometheus-node-exporter
kubectl -n oms get pods -l app=prometheus-node-exporter
kubectl -n oms get endpointslice -l kubernetes.io/service-name=prometheus-node-exporter
```

Если DaemonSet не найден (`NotFound`) или в `ENDPOINTS` стоит `<none>`, применить manifest заново:

```powershell
kubectl apply -f platform/k8s/prometheus.yaml
kubectl -n oms rollout status daemonset/prometheus-node-exporter --timeout=180s
kubectl -n oms get endpointslice -l kubernetes.io/service-name=prometheus-node-exporter
```

Причина обычно одна: `prometheus-node-exporter` — это DaemonSet, и он не восстанавливается командой `kubectl -n oms scale deployment --all`. После перезапуска кластера его нужно применять отдельно, как описано в разделе 16.4.

Проверить, что Prometheus действительно получает метрики узла:

```powershell
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=count(node_cpu_seconds_total)"
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=count(node_memory_MemTotal_bytes)"
```

Пустой `result: []` означает, что Prometheus не видит node-exporter, даже если pod находится в состоянии `Running`. В этом случае проверить endpoints и targets на `http://prometheus.oms.local/targets`. Для single-node kind-кластера `count(node_memory_MemTotal_bytes)` должен вернуть `1`.

`kubectl top nodes` и `kubectl top pods` проверяют только `metrics-server`. Они не подтверждают, что Prometheus получает метрики для графиков Freelens.

Freelens settings:

```text
PROMETHEUS: Helm
PROMETHEUS SERVICE ADDRESS: oms/prometheus-server:80
CUSTOM PATH PREFIX: пусто
PROMETHEUS HTTPS REQUESTS: выключено
PROMETHEUS REQUEST METHOD: GET
```

### 17.4.4. Kafka topics и проверка

Topics создаёт init-контейнер `kafka-topics-init` в pod audit-consumer. Инвентарь топиков лежит в ConfigMap `kafka-topics-init` из `platform/k8s/kafka-dev.yaml`, а скрипт `init_topics.py` входит в образ `oms-audit-consumer`. Init-контейнер ждёт доступности брокера, создаёт отсутствующие topics, увеличивает число партиций до требуемого и применяет topic-level настройки. Существующие topic-ы не удаляются; отсутствующие создаются заново.

| Topic                                     | Партиции | Назначение                    |
| ----------------------------------------- | -------- | ----------------------------- |
| `auth.user_logged_in`                     | 1        | вход пользователя             |
| `auth.service_token_issued`               | 1        | выдача service token          |
| `employee.created`                        | 1        | создание сотрудника OMS2      |
| `notification.email_status`               | 1        | результат отправки письма     |
| `report.requested`, `report.cancelled`    | 1        | жизненный цикл отчёта         |
| `operations.*` (кроме перечисленных ниже) | 1        | операционные уведомления OMS5 |
| `operations.performer.v1`                 | 3        | факты воронки исполнителя     |
| `operations.shift.status_changed`         | 3        | смена статуса смены           |
| `people.access.v1`                        | 3        | события доступа               |
| `people.performer.v1`                     | 3        | снимок профиля исполнителя    |

Topic `operations.performer.v1` публикует OMS5, читает OMS2 в consumer group `oms2.operations.performer`.

| Параметр           | Значение                       |
| ------------------ | ------------------------------ |
| Партиции           | 3                              |
| Replication factor | 1 (dev)                        |
| `cleanup.policy`   | `delete`                       |
| `retention.ms`     | `604800000` (7 суток)          |
| Ключ сообщения     | `person_id` десятичной строкой |
| Compact            | не включён                     |

Ключ `person_id` держит все факты одного исполнителя в одной партиции. Порядок сообщений не важен: OMS2 дедуплицирует по `event_id` и `assignment_id`, `aggregate_version` в этом потоке отсутствует. Этим поток отличается от `people.performer.v1`, где передаётся версия агрегата.

Типы событий:

- `operations.shift.assigned` — исполнитель принял предложение, назначение записано;
- `operations.shift.completed` — смена перешла в `A60_SETTLE` или закрыта с `close_reason=paid`.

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

### 17.5. Gateway API и Envoy Gateway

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

### 17.6. Отдельные OMS-сервисы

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

### 17.7. Обновление образа сервиса после изменения кода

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

## 18. Проверка работоспособности сети внутри Kubernetes и kind

### 18.1. Проверить services, endpoints и DNS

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

### 18.2. Проверить TCP connectivity внутри кластера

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

### 18.3. Проверить сеть kind node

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

### 18.4. Проверить CoreDNS

```powershell
kubectl -n kube-system get pods -l k8s-app=kube-dns
kubectl -n kube-system logs deployment/coredns --tail=100
kubectl -n kube-system rollout restart deployment/coredns
kubectl -n kube-system rollout status deployment/coredns
```

## 19. Подключение к Bash/шеллу отдельных pod

### 19.1. Через deployment

FastAPI services обычно имеют `/bin/sh`, а не обязательно `bash`:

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

### 19.2. Через имя pod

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

### 19.3. Выполнить одну команду в pod без интерактивного shell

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

### 19.4. Port-forward для отдельных сервисов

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

## 20. Диагностика

### Посмотреть pods

```powershell
kubectl -n oms get pods
```

### Посмотреть events

```powershell
kubectl -n oms get events --sort-by=.lastTimestamp
```

### Посмотреть логи сервиса

```powershell
kubectl -n oms logs deployment/oms1
kubectl -n oms logs deployment/oms2
kubectl -n oms logs deployment/oms3
kubectl -n oms logs deployment/oms4
kubectl -n oms logs deployment/oms5
kubectl -n oms logs statefulset/kafka
```

### Посмотреть предыдущие логи после CrashLoopBackOff

```powershell
kubectl -n oms logs deployment/oms1 --previous
kubectl -n oms logs statefulset/kafka --previous
```

### Описать pod

```powershell
kubectl -n oms describe pod -l app=oms1
kubectl -n oms describe pod -l app=kafka
```

### Проверить Gateway

```powershell
kubectl get gatewayclass eg
kubectl -n oms get gateway,httproute,securitypolicy
kubectl -n oms describe gateway oms-gateway
kubectl -n oms get httproute oms-api oms-api-anonymous oms-ops
kubectl -n envoy-gateway-system logs deployment/envoy-gateway --tail=100
kubectl -n envoy-gateway-system get pods
```

Логи самого Envoy-прокси смотреть по pod из последней команды: `kubectl -n envoy-gateway-system logs <pod> --tail=100`.

### Проверить audit pipeline и OpenSearch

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

Порядок проверки индексов, alias, ISM-политики, Dashboards, replay и восстановления описан в `platform/docs/OPENSEARCH_RUNBOOK.md`. Архитектура consumer, схема события и алерты - в `platform/docs/AUDIT_PIPELINE.md`.

## 21. Частые проблемы и решения

### ImagePullBackOff для OMS1-OMS5

Причина: образ не загружен в kind.

Решение:

```powershell
kind load docker-image oms1:latest --name oms-cluster
kubectl -n oms rollout restart deployment oms1
```

### `kind load` падает на Kafka или другом образе с attestation-манифестами

`kind load` вызывает `ctr images import --all-platforms` и завершается с `content digest ...: not found`. Импортировать образ без `--all-platforms`:

```powershell
docker save apache/kafka:3.7.0 | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
```

Либо скачать образ сразу внутри node:

```powershell
docker exec oms-cluster-control-plane crictl pull docker.io/apache/kafka:3.7.0
```

### OMS2 initContainer падает на миграциях

Причина: Postgres еще не готов.

В актуальном `OMS2/k8s/deployment.yaml` initContainer уже ждет `oms2-postgres:5432`. Применить актуальный манифест:

```powershell
kubectl apply -f OMS2/k8s/deployment.yaml
kubectl -n oms rollout restart deployment oms2
```

### OMS1 не становится Ready, `/health/ready` возвращает 503

Причина: в `oms1-secret` нет валидного `JWT_PRIVATE_KEY`, либо значение не является PEM RSA key. В теле ответа `/health/ready` это видно как `"jwt_config": {"status": "failed", "error": "TokenKeyError"}`. Переменная `JWT_SECRET_KEY` из старых инструкций не используется.

Проверить ключ внутри pod:

```powershell
kubectl -n oms exec deployment/oms1 -- python -c "from app.token_keys import active_signing_key; print(active_signing_key().kid)"
```

Если команда завершается с `TokenKeyError`, добавить ключ и пересоздать `oms1-secret`:

```powershell
.\platform\scripts\ensure-oms1-jwt-key.ps1 -EnvFile "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
kubectl -n oms create secret generic oms1-secret --from-env-file "D:\ProjectsDocker\extrawork\.env.k8s.oms1" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms rollout restart deployment/oms1
kubectl -n oms rollout status deployment/oms1 --timeout=240s
```

Скрипт не меняет файл, если `JWT_PRIVATE_KEY` уже настроен. Повторная генерация ключа делает недействительными ранее выданные access tokens, но не затрагивает данные в PostgreSQL.

### Gateway не переходит в Programmed

Причина: не установлен Envoy Gateway, не создана `GatewayClass` либо сервис Envoy остался типа `LoadBalancer` и в kind не получил адрес.

Решение:

```powershell
kubectl -n envoy-gateway-system get pods
kubectl get gatewayclass eg
kubectl -n oms describe gateway oms-gateway
kubectl -n envoy-gateway-system get svc
```

Сервис Envoy должен быть типа `NodePort` с портом `30080`. Тип задается через `EnvoyProxy` в `platform/k8s/gateway/gateway.yaml`. Если сервис `LoadBalancer`, проверить, что `Gateway` ссылается на `EnvoyProxy` в `infrastructure.parametersRef`, и применить манифесты заново.

### `api.oms.test` не открывается

Проверить hosts:

```text
127.0.0.1 api.oms.test
127.0.0.1 ops.oms.test
127.0.0.1 prometheus.oms.local
127.0.0.1 kafka.oms.local
127.0.0.1 rabbitmq.oms.local
```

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

### Gateway возвращает 404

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

## 22. Полная очистка

### 22.1. Удалить Node-RED

Node-RED работает вне kind, поэтому `kind delete cluster` его не удаляет. Контейнер `mynodered` и volume `node_red_data` удаляются по инструкции:

`platform/docs/NODE_RED_KIND_SETUP.md`, раздел 13.

Удаление volume необратимо: вместе с ним пропадают flows, credentials и установленные модули. После очистки Node-RED создается заново по `platform/docs/NODE_RED_KIND_SETUP.md`, разделы 1-2.

### 22.2. Удалить namespace и кластер

Gateway API и Envoy Gateway отдельно удалять не нужно: они входят в kind и удаляются вместе с кластером. Если нужен демонтаж Gateway без удаления кластера, команды есть в `platform/docs/GATEWAY_API.md`, раздел «Удаление».

Удалить namespace приложения:

```powershell
kubectl delete namespace oms
```

Удалить весь kind-кластер:

```powershell
kind delete cluster --name oms-cluster
```

После удаления кластера нужно заново выполнить шаги создания кластера, установки Envoy Gateway, загрузки образов и деплоя.

## 23. Быстрый полный сценарий

Связанные разделы:

- Node-RED: сначала установка и настройка по `platform/docs/NODE_RED_KIND_SETUP.md` (разделы 1-11), затем панель problem events по `platform/docs/NODE_RED_PROBLEM_EVENTS_DASHBOARD.md` после применения Gateway.
- Gateway API устанавливается шагами ниже; подробная инструкция: `platform/docs/GATEWAY_API.md`, раздел «Порядок».
- Audit pipeline и OpenSearch разворачиваются вместе с инфраструктурой; архитектура и replay: `platform/docs/AUDIT_PIPELINE.md`, эксплуатация и диагностика: `platform/docs/OPENSEARCH_RUNBOOK.md`.
- OpenLens/Freelens для просмотра кластера и графиков Prometheus: `platform/docs/OPENLENS_GUIDE.md`.
- Postman collections и OpenAPI bundles пересобираются по `platform/docs/POSTMAN_OPENAPI_WORKFLOW.md`.

Swagger UI не входит в быстрый сценарий. После проверки API его нужно запустить отдельно по `platform/docs/SWAGGER_UPDATE_GUIDE.md`; две страницы откроются на адресах `http://localhost:8088/` и `http://localhost:8089/`

Если образы уже собраны:

```powershell
cd D:\ProjectsDocker\extrawork

kind delete cluster --name oms-cluster
New-Item -ItemType Directory -Path ".runtime\oms1-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms2-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms3-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms4-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms5-postgres-data" -Force
New-Item -ItemType Directory -Path ".runtime\oms3-reports-data" -Force
kind create cluster --config platform/k8s/kind-cluster.yaml
kubectl config use-context kind-oms-cluster

docker exec oms-cluster-control-plane sh -c "mount | grep /mnt/oms-data"

kind load docker-image oms1:latest --name oms-cluster
kind load docker-image oms2:latest --name oms-cluster
kind load docker-image oms3:latest --name oms-cluster
kind load docker-image oms4:latest --name oms-cluster
kind load docker-image oms5:latest --name oms-cluster
docker pull postgres:16.4-bookworm
docker pull postgis/postgis:16-3.4
docker pull rabbitmq:3.13-management
docker pull mailhog/mailhog:v1.0.1
docker pull tchiotludo/akhq:0.25.1
docker pull registry.k8s.io/kube-state-metrics/kube-state-metrics:v2.14.0
docker pull apache/kafka:3.7.0
docker save postgres:16.4-bookworm | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
docker save postgis/postgis:16-3.4 | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
docker save rabbitmq:3.13-management | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
docker save mailhog/mailhog:v1.0.1 | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
docker save tchiotludo/akhq:0.25.1 | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
docker save registry.k8s.io/kube-state-metrics/kube-state-metrics:v2.14.0 | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
docker save apache/kafka:3.7.0 | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
.\platform\scripts\compare-kind-images.ps1 -IncludeInfra

kubectl apply --server-side -f https://github.com/envoyproxy/gateway/releases/download/latest/install.yaml
kubectl wait -n envoy-gateway-system --for=condition=Available deployment/envoy-gateway --timeout=300s

kubectl apply -f platform/k8s/namespace.yaml
kubectl apply -f platform/k8s/kafka-dev.yaml
kubectl apply -f platform/k8s/rabbitmq-dev.yaml
kubectl apply -f platform/k8s/mailhog.yaml
kubectl apply -f platform/k8s/kafka-ui.yaml
kubectl apply -f platform/k8s/prometheus.yaml
docker build -f platform/audit_consumer/Dockerfile -t oms-audit-consumer:latest platform
kind load docker-image oms-audit-consumer:latest --name oms-cluster
kubectl apply -f platform/k8s/opensearch-dev.yaml
kubectl apply -f platform/k8s/opensearch-dashboards.yaml
kubectl apply -f platform/k8s/opensearch-init.yaml
kubectl apply -f platform/k8s/audit-consumer.yaml
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl -n kube-system patch deployment metrics-server --type='strategic' -p='{"spec":{"template":{"spec":{"containers":[{"name":"metrics-server","args":["--cert-dir=/tmp","--secure-port=10250","--kubelet-preferred-address-types=InternalIP,Hostname","--kubelet-use-node-status-port","--kubelet-insecure-tls","--metric-resolution=15s"]}]}}}}'
kubectl -n kube-system rollout status deployment/metrics-server --timeout=180s
kubectl -n oms rollout status deployment/prometheus --timeout=180s
kubectl -n oms rollout status deployment/kube-state-metrics --timeout=180s
kubectl -n oms rollout status deployment/mailhog --timeout=180s
kubectl -n oms rollout status daemonset/prometheus-node-exporter --timeout=180s
kubectl -n oms rollout status statefulset/opensearch --timeout=300s
kubectl -n oms wait --for=condition=complete job/opensearch-init --timeout=300s
kubectl -n oms wait --for=condition=complete job/opensearch-dashboards-init --timeout=300s
kubectl -n oms rollout status deployment/audit-consumer --timeout=180s
$oms2PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_POSTGRES_PASSWORD=' }) -replace '^OMS2_POSTGRES_PASSWORD=', ''
$oms2SecretKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_SECRET_KEY=' }) -replace '^OMS2_SECRET_KEY=', ''
$oms2ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_SERVICE_SECRET=' }) -replace '^OMS2_SERVICE_SECRET=', ''
$oms2PasswordForUrl = [Uri]::EscapeDataString($oms2PostgresPassword)
$oms2PersonalEncryptionKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^PERSON_DATA_ENCRYPTION_KEY=' }) -replace '^PERSON_DATA_ENCRYPTION_KEY=', ''
$oms2PersonalHmacKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^PERSON_IDENTIFIER_HMAC_KEY=' }) -replace '^PERSON_IDENTIFIER_HMAC_KEY=', ''
$oms3PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS3_POSTGRES_PASSWORD=' }) -replace '^OMS3_POSTGRES_PASSWORD=', ''
$oms3ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS3_SERVICE_SECRET=' }) -replace '^OMS3_SERVICE_SECRET=', ''
$oms3PasswordForUrl = [Uri]::EscapeDataString($oms3PostgresPassword)
$oms4PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS4_POSTGRES_PASSWORD=' }) -replace '^OMS4_POSTGRES_PASSWORD=', ''
$oms4ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS4_SERVICE_SECRET=' }) -replace '^OMS4_SERVICE_SECRET=', ''
$oms4PasswordForUrl = [Uri]::EscapeDataString($oms4PostgresPassword)
$oms5PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_POSTGRES_PASSWORD=' }) -replace '^OMS5_POSTGRES_PASSWORD=', ''
$oms5ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_SERVICE_SECRET=' }) -replace '^OMS5_SERVICE_SECRET=', ''
$oms5InternalServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_INTERNAL_SERVICE_SECRET=' }) -replace '^OMS5_INTERNAL_SERVICE_SECRET=', ''
$oms5PasswordForUrl = [Uri]::EscapeDataString($oms5PostgresPassword)
.\platform\scripts\ensure-oms1-jwt-key.ps1 -EnvFile "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
kubectl -n oms create secret generic oms1-secret --from-env-file "D:\ProjectsDocker\extrawork\.env.k8s.oms1" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms2-secret `
  --from-literal=SECRET_KEY="$oms2SecretKey" `
  --from-literal=POSTGRES_PASSWORD="$oms2PostgresPassword" `
  --from-literal=DATABASE_URL="postgis://oms2:$oms2PasswordForUrl@oms2-postgres:5432/oms2" `
  --from-literal=SERVICE_CLIENT_SECRET="$oms2ServiceSecret" `
  --from-literal=PERSON_DATA_ENCRYPTION_KEY="$oms2PersonalEncryptionKey" `
  --from-literal=PERSON_IDENTIFIER_HMAC_KEY="$oms2PersonalHmacKey" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms3-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms3ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms3PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms3:$oms3PasswordForUrl@oms3-postgres:5432/oms3" `
  --from-literal=OMS5_INTERNAL_SERVICE_SECRET="$oms5InternalServiceSecret" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms4-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms4ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms4PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms4:$oms4PasswordForUrl@oms4-postgres:5432/oms4" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms5-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms5ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms5PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms5:$oms5PasswordForUrl@oms5-postgres:5432/oms5" `
  --from-literal=OMS2_SERVICE_SECRET="$oms2ServiceSecret" `
  --from-literal=OMS5_INTERNAL_SERVICE_SECRET="$oms5InternalServiceSecret" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f OMS1/k8s/
kubectl apply -f OMS2/k8s/configmap.yaml -f OMS2/k8s/postgres.yaml -f OMS2/k8s/deployment.yaml -f OMS2/k8s/operations-consumer.yaml -f OMS2/k8s/outbox-worker.yaml -f OMS2/k8s/service.yaml
kubectl apply -f OMS3/k8s/
kubectl apply -f OMS4/k8s/configmap.yaml -f OMS4/k8s/postgres.yaml -f OMS4/k8s/deployment.yaml -f OMS4/k8s/service.yaml
kubectl apply -f OMS5/k8s/
kubectl apply -f platform/k8s/gateway/
kubectl wait -n oms --for=condition=Programmed gateway/oms-gateway --timeout=300s
kubectl -n oms wait --for=condition=available deployment --all --timeout=300s

kubectl -n oms get pods
kubectl -n oms get svc prometheus kube-state-metrics
kubectl -n oms get ds prometheus-node-exporter
kubectl -n oms get endpointslice -l kubernetes.io/service-name=prometheus-node-exporter
kubectl -n oms get gateway,httproute
```

В выводе `mount | grep /mnt/oms-data` должно быть шесть строк: `oms1-postgres-data`, `oms2-postgres-data`, `oms3-postgres-data`, `oms4-postgres-data`, `oms5-postgres-data` и `oms3-reports-data`. Если строк меньше, `extraMounts` не применились: папки в `.runtime` останутся пустыми, а PostgreSQL запишет данные внутрь kind node, и они пропадут при следующем `kind delete cluster`.

Проверки ниже требуют записей в `hosts` из раздела 9, включая `mailhog.oms.local`. `kafka.oms.local` отвечает `307 Temporary Redirect` на `/ui`: пустое тело без `-i` или `-L` — это нормально. `smtp: not_checked` в readiness OMS4 тоже нормально, SMTP не входит в readiness-проверку.

Проверка:

```powershell
curl.exe -s -o NUL -w "oms1 %{http_code}`n" http://ops.oms.test/oms1/health
curl.exe -s -o NUL -w "oms2 %{http_code}`n" http://ops.oms.test/oms2/health
curl.exe -s -o NUL -w "oms3 %{http_code}`n" http://ops.oms.test/oms3/health
curl.exe -s -o NUL -w "oms4 %{http_code}`n" http://ops.oms.test/oms4/health
curl.exe -s -o NUL -w "oms5 %{http_code}`n" http://ops.oms.test/oms5/health
curl.exe -s -o NUL -w "oms1 ready %{http_code}`n" http://ops.oms.test/oms1/health/ready
curl.exe -s -o NUL -w "oms2 ready %{http_code}`n" http://ops.oms.test/oms2/health/ready
curl.exe -s -o NUL -w "oms3 ready %{http_code}`n" http://ops.oms.test/oms3/health/ready
curl.exe -s -o NUL -w "oms4 ready %{http_code}`n" http://ops.oms.test/oms4/health/ready
curl.exe -s -o NUL -w "oms5 ready %{http_code}`n" http://ops.oms.test/oms5/health/ready
curl.exe http://prometheus.oms.local/-/ready
curl.exe -i http://kafka.oms.local
```

Web UI

```
http://rabbitmq.oms.local
```

```
http://mailhog.oms.local
```

Если все проверки выше успешны, развертывание завершено. Та же точка завершения, что и в разделе 11.1.

---

## 24. Смена паролей и секретов

Все операции ниже выполняются на уже работающем кластере. При первом развертывании менять ничего не нужно: значения из `.env.k8s.oms1` уже применены в разделе 8.

### 24.1. Сменить пароль admin и service secrets OMS1

Значения `ADMIN_INITIAL_PASSWORD` и `OMS2_SERVICE_SECRET`-`OMS5_SERVICE_SECRET` используются seed-командой только при создании отсутствующих записей в пустой БД. Если пользователь `admin` или service client уже есть в PostgreSQL, изменение `.env.k8s.oms1` не меняет hash в таблицах `users` и `service_clients`.

Чтобы сменить пароль `admin` после первичной инициализации БД, выполнить management-команду внутри `OMS1`:

```powershell
kubectl -n oms exec deployment/oms1 -- python -m app.set_user_password admin "new-admin-password"
```

После успешной смены обновить локальный `.env.k8s.oms1`, чтобы значение сохранилось для следующего пересоздания кластера:

```env
ADMIN_INITIAL_PASSWORD=new-admin-password
```

Чтобы сменить service secret для сервисного клиента, выполнить management-команду:

```powershell
kubectl -n oms exec deployment/oms1 -- python -m app.set_service_secret OMS2 "new-oms2-secret"
kubectl -n oms exec deployment/oms1 -- python -m app.set_service_secret OMS3 "new-oms3-secret"
kubectl -n oms exec deployment/oms1 -- python -m app.set_service_secret OMS4 "new-oms4-secret"
kubectl -n oms exec deployment/oms1 -- python -m app.set_service_secret OMS5 "new-oms5-secret"
```

После успешной смены обновить соответствующие значения в `.env.k8s.oms1`:

```env
OMS2_SERVICE_SECRET=new-oms2-secret
OMS3_SERVICE_SECRET=new-oms3-secret
OMS4_SERVICE_SECRET=new-oms4-secret
OMS5_SERVICE_SECRET=new-oms5-secret
```

Также обновить Kubernetes Secrets сервисов-клиентов, чтобы сами `OMS2`-`OMS5` использовали новые plaintext secrets при обращении к `OMS1`:

```powershell
kubectl -n oms patch secret oms2-secret --type merge -p '{"stringData":{"SERVICE_CLIENT_SECRET":"new-oms2-secret"}}'
kubectl -n oms patch secret oms3-secret --type merge -p '{"stringData":{"SERVICE_CLIENT_SECRET":"new-oms3-secret"}}'
kubectl -n oms patch secret oms4-secret --type merge -p '{"stringData":{"SERVICE_CLIENT_SECRET":"new-oms4-secret"}}'
kubectl -n oms patch secret oms5-secret --type merge -p '{"stringData":{"SERVICE_CLIENT_SECRET":"new-oms5-secret"}}'
```

Перезапустить сервисы и worker-ы, чтобы pod-ы перечитали env:

```powershell
kubectl -n oms rollout restart deployment/oms2
kubectl -n oms rollout restart deployment/oms2-operations-consumer
kubectl -n oms rollout restart deployment/oms2-outbox-worker
kubectl -n oms rollout restart deployment/oms3
kubectl -n oms rollout restart deployment/oms3-problem-event-worker
kubectl -n oms rollout restart deployment/oms3-problem-event-relay
kubectl -n oms rollout restart deployment/oms3-audit-relay
kubectl -n oms rollout restart deployment/oms4
kubectl -n oms rollout restart deployment/oms4-email-worker
kubectl -n oms rollout restart deployment/oms4-problem-event-worker
kubectl -n oms rollout restart deployment/oms4-problem-event-relay
kubectl -n oms rollout restart deployment/oms4-audit-relay
kubectl -n oms rollout restart deployment/oms5
```

### 24.2. Сменить `OMS2_SECRET_KEY`

`OMS2_SECRET_KEY` — криптографический ключ Django OMS2, а не пароль PostgreSQL. Его изменение не требует изменения роли `oms2` в базе данных, но делает недействительными существующие Django-сессии, CSRF-токены и другие подписанные значения.

Сгенерировать новое значение, сохранить его в `.env.k8s.oms1`, пересоздать `oms2-secret` со всеми необходимыми ключами и перезапустить OMS2:

```powershell
$envFile = "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
$bytes = New-Object byte[] 64
[Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
$newOms2SecretKey = [Convert]::ToBase64String($bytes)
$envLines = Get-Content $envFile
if ($envLines -match '^OMS2_SECRET_KEY=') {
  $envLines = $envLines -replace '^OMS2_SECRET_KEY=.*$', "OMS2_SECRET_KEY=$newOms2SecretKey"
} else {
  $envLines += "OMS2_SECRET_KEY=$newOms2SecretKey"
}
$envLines | Set-Content -Encoding utf8 -Path $envFile

$oms2PostgresPassword = (Get-Content $envFile | Where-Object { $_ -match '^OMS2_POSTGRES_PASSWORD=' }) -replace '^OMS2_POSTGRES_PASSWORD=', ''
$oms2ServiceSecret = (Get-Content $envFile | Where-Object { $_ -match '^OMS2_SERVICE_SECRET=' }) -replace '^OMS2_SERVICE_SECRET=', ''
$oms2PasswordForUrl = [Uri]::EscapeDataString($oms2PostgresPassword)
$oms2PersonalEncryptionKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^PERSON_DATA_ENCRYPTION_KEY=' }) -replace '^PERSON_DATA_ENCRYPTION_KEY=', ''
$oms2PersonalHmacKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^PERSON_IDENTIFIER_HMAC_KEY=' }) -replace '^PERSON_IDENTIFIER_HMAC_KEY=', ''
kubectl -n oms create secret generic oms2-secret `
  --from-literal=SECRET_KEY="$newOms2SecretKey" `
  --from-literal=POSTGRES_PASSWORD="$oms2PostgresPassword" `
  --from-literal=DATABASE_URL="postgis://oms2:$oms2PasswordForUrl@oms2-postgres:5432/oms2" `
  --from-literal=SERVICE_CLIENT_SECRET="$oms2ServiceSecret" `
  --from-literal=PERSON_DATA_ENCRYPTION_KEY="$oms2PersonalEncryptionKey" `
  --from-literal=PERSON_IDENTIFIER_HMAC_KEY="$oms2PersonalHmacKey" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms rollout restart deployment/oms2
kubectl -n oms rollout status deployment/oms2 --timeout=240s
```

После перезапуска проверить `GET http://ops.oms.test/oms2/health/ready` (адрес заработает после разделов 9 и 10; до этого проверять через `kubectl -n oms port-forward service/oms2 8002:80` и `http://localhost:8002/health/ready`) и повторно войти в OMS2. Не удалять PVC и не менять `OMS2_POSTGRES_PASSWORD` в рамках этой операции.

---

### 24.3. Сменить пароли PostgreSQL OMS2-OMS5

`POSTGRES_PASSWORD`, `OMS2_POSTGRES_PASSWORD`, `OMS3_POSTGRES_PASSWORD`, `OMS4_POSTGRES_PASSWORD` и `OMS5_POSTGRES_PASSWORD` применяются соответствующим PostgreSQL только при первой инициализации пустых папок `.runtime\oms1-postgres-data`, `.runtime\oms2-postgres-data`, `.runtime\oms3-postgres-data`, `.runtime\oms4-postgres-data` и `.runtime\oms5-postgres-data`. Если папка уже содержит данные, смена значения в Kubernetes Secret не меняет пароль существующего пользователя БД. Для сохранения данных используйте прежние значения паролей. Для чистого старта удалите содержимое соответствующей папки до запуска PostgreSQL.

`oms2-postgres`, `oms3-postgres`, `oms4-postgres` и `oms5-postgres` перечитывают `POSTGRES_PASSWORD` из соответствующего Secret при запуске POD. Рестарт не меняет пароль уже инициализированного пользователя PostgreSQL. Для смены пароля каждого сервиса необходимо отдельно изменить пароль в базе, обновить соответствующую переменную в `D:\ProjectsDocker\extrawork\.env.k8s.oms1`, пересоздать Secret и перезапустить PostgreSQL и связанные сервисы.

---

Для смены пароля пользователя PostgreSQL `oms2` сначала замените значение `OMS2_POSTGRES_PASSWORD` в `D:\ProjectsDocker\extrawork\.env.k8s.oms1`. Не удаляйте PVC `oms2-postgres-data`. Затем выполните:

```powershell
$oms2PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_POSTGRES_PASSWORD=' }) -replace '^OMS2_POSTGRES_PASSWORD=', ''
$oms2PasswordSql = $oms2PostgresPassword.Replace("'", "''")
kubectl -n oms exec deployment/oms2-postgres -- psql -U oms2 -d oms2 -c "ALTER ROLE oms2 PASSWORD '$oms2PasswordSql';"
$oms2SecretKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_SECRET_KEY=' }) -replace '^OMS2_SECRET_KEY=', ''
$oms2ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_SERVICE_SECRET=' }) -replace '^OMS2_SERVICE_SECRET=', ''
$oms2PasswordForUrl = [Uri]::EscapeDataString($oms2PostgresPassword)
$oms2PersonalEncryptionKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^PERSON_DATA_ENCRYPTION_KEY=' }) -replace '^PERSON_DATA_ENCRYPTION_KEY=', ''
$oms2PersonalHmacKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^PERSON_IDENTIFIER_HMAC_KEY=' }) -replace '^PERSON_IDENTIFIER_HMAC_KEY=', ''
kubectl -n oms create secret generic oms2-secret `
  --from-literal=SECRET_KEY="$oms2SecretKey" `
  --from-literal=POSTGRES_PASSWORD="$oms2PostgresPassword" `
  --from-literal=DATABASE_URL="postgis://oms2:$oms2PasswordForUrl@oms2-postgres:5432/oms2" `
  --from-literal=SERVICE_CLIENT_SECRET="$oms2ServiceSecret" `
  --from-literal=PERSON_DATA_ENCRYPTION_KEY="$oms2PersonalEncryptionKey" `
  --from-literal=PERSON_IDENTIFIER_HMAC_KEY="$oms2PersonalHmacKey" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms rollout restart deployment/oms2-postgres
kubectl -n oms rollout restart deployment/oms2
kubectl -n oms rollout restart deployment/oms2-operations-consumer
kubectl -n oms rollout restart deployment/oms2-outbox-worker
```

После изменения проверить, что `OMS2_POSTGRES_PASSWORD` в файле, пароль пользователя `oms2` в базе, ключ `POSTGRES_PASSWORD` в `oms2-secret` и пароль в `DATABASE_URL` совпадают.

---

Для смены пароля пользователя PostgreSQL `oms3` сначала замените значение `OMS3_POSTGRES_PASSWORD` в `D:\ProjectsDocker\extrawork\.env.k8s.oms1`. Не удаляйте PVC `oms3-postgres-data`. Затем выполните:

```powershell
$oms3PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS3_POSTGRES_PASSWORD=' }) -replace '^OMS3_POSTGRES_PASSWORD=', ''
$oms3PasswordSql = $oms3PostgresPassword.Replace("'", "''")
kubectl -n oms exec deployment/oms3-postgres -- psql -U oms3 -d oms3 -c "ALTER ROLE oms3 PASSWORD '$oms3PasswordSql';"
$oms3ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS3_SERVICE_SECRET=' }) -replace '^OMS3_SERVICE_SECRET=', ''
$oms5InternalServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_INTERNAL_SERVICE_SECRET=' }) -replace '^OMS5_INTERNAL_SERVICE_SECRET=', ''
$oms3PasswordForUrl = [Uri]::EscapeDataString($oms3PostgresPassword)
kubectl -n oms create secret generic oms3-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms3ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms3PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms3:$oms3PasswordForUrl@oms3-postgres:5432/oms3" `
  --from-literal=OMS5_INTERNAL_SERVICE_SECRET="$oms5InternalServiceSecret" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms rollout restart deployment/oms3-postgres
kubectl -n oms rollout restart deployment/oms3
kubectl -n oms rollout restart deployment/oms3-problem-event-worker
kubectl -n oms rollout restart deployment/oms3-problem-event-relay
kubectl -n oms rollout restart deployment/oms3-audit-relay
```

После изменения проверить, что `OMS3_POSTGRES_PASSWORD` в файле, пароль пользователя `oms3` в базе, ключ `POSTGRES_PASSWORD` в `oms3-secret` и пароль в `DATABASE_URL` совпадают. Смена значения только в Kubernetes Secret не изменяет пароль уже инициализированной базы.

---

Для смены пароля пользователя PostgreSQL `oms4` сначала замените значение `OMS4_POSTGRES_PASSWORD` в `D:\ProjectsDocker\extrawork\.env.k8s.oms1`. Не удаляйте PVC `oms4-postgres-data`. Затем выполните:

```powershell
$oms4PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS4_POSTGRES_PASSWORD=' }) -replace '^OMS4_POSTGRES_PASSWORD=', ''
$oms4PasswordSql = $oms4PostgresPassword.Replace("'", "''")
kubectl -n oms exec deployment/oms4-postgres -- psql -U oms4 -d oms4 -c "ALTER ROLE oms4 PASSWORD '$oms4PasswordSql';"
$oms4ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS4_SERVICE_SECRET=' }) -replace '^OMS4_SERVICE_SECRET=', ''
$oms4PasswordForUrl = [Uri]::EscapeDataString($oms4PostgresPassword)
kubectl -n oms create secret generic oms4-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms4ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms4PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms4:$oms4PasswordForUrl@oms4-postgres:5432/oms4" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms rollout restart deployment/oms4-postgres
kubectl -n oms rollout restart deployment/oms4
kubectl -n oms rollout restart deployment/oms4-email-worker
kubectl -n oms rollout restart deployment/oms4-problem-event-worker
kubectl -n oms rollout restart deployment/oms4-problem-event-relay
kubectl -n oms rollout restart deployment/oms4-audit-relay
```

После изменения проверить, что `OMS4_POSTGRES_PASSWORD` в файле, пароль пользователя `oms4` в базе, ключ `POSTGRES_PASSWORD` в `oms4-secret` и пароль в `DATABASE_URL` совпадают. Смена значения только в Kubernetes Secret не изменяет пароль уже инициализированной базы.

---

Для смены пароля пользователя PostgreSQL `oms5` сначала замените значение `OMS5_POSTGRES_PASSWORD` в `D:\ProjectsDocker\extrawork\.env.k8s.oms1`. Не удаляйте PVC `oms5-postgres-data`. Затем выполните:

```powershell
$oms5PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_POSTGRES_PASSWORD=' }) -replace '^OMS5_POSTGRES_PASSWORD=', ''
$oms5PasswordSql = $oms5PostgresPassword.Replace("'", "''")
kubectl -n oms exec deployment/oms5-postgres -- psql -U oms5 -d oms5 -c "ALTER ROLE oms5 PASSWORD '$oms5PasswordSql';"
$oms5ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_SERVICE_SECRET=' }) -replace '^OMS5_SERVICE_SECRET=', ''
$oms5InternalServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_INTERNAL_SERVICE_SECRET=' }) -replace '^OMS5_INTERNAL_SERVICE_SECRET=', ''
$oms2ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_SERVICE_SECRET=' }) -replace '^OMS2_SERVICE_SECRET=', ''
$oms5PasswordForUrl = [Uri]::EscapeDataString($oms5PostgresPassword)
kubectl -n oms create secret generic oms5-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms5ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms5PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms5:$oms5PasswordForUrl@oms5-postgres:5432/oms5" `
  --from-literal=OMS2_SERVICE_SECRET="$oms2ServiceSecret" `
  --from-literal=OMS5_INTERNAL_SERVICE_SECRET="$oms5InternalServiceSecret" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms rollout restart deployment/oms5-postgres
kubectl -n oms rollout restart deployment/oms5
```

После изменения проверить, что `OMS5_POSTGRES_PASSWORD` в файле, пароль пользователя `oms5` в базе, ключ `POSTGRES_PASSWORD` в `oms5-secret` и пароль в `DATABASE_URL` совпадают. Смена значения только в Kubernetes Secret не изменяет пароль уже инициализированной базы.

Затем пересоздать Kubernetes Secret и перезапустить `OMS1`, чтобы runtime env соответствовал локальному файлу:

```powershell
.\platform\scripts\ensure-oms1-jwt-key.ps1 -EnvFile "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
kubectl -n oms create secret generic oms1-secret --from-env-file "D:\ProjectsDocker\extrawork\.env.k8s.oms1" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms rollout restart deployment/oms1
kubectl -n oms rollout status deployment/oms1 --timeout=240s
```

Management-команды не выводят plaintext password/secret в logs; они пересчитывают hash и сохраняют только hash в PostgreSQL.

---

### 24.4. Сохранить и восстановить secrets

Перед удалением сервисов или kind-кластера при сохранении данных сохранить текущие значения `oms1-secret`, `oms2-secret`, `oms3-secret`, `oms4-secret` и `oms5-secret` в локальный файл `.env.k8s.oms1`:

```powershell
.\platform\scripts\save-k8s-secrets.ps1 -EnvFile "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
```

Скрипт читает перечисленные Secret, обновляет известные ключи в существующем `.env.k8s.oms1`, сохраняет остальные строки файла и создает резервную копию `.env.k8s.oms1.bak.<timestamp>`. Устаревшую строку `JWT_SECRET_KEY` скрипт удаляет из файла; резервная копия сохраняет прежнее содержимое. Чтобы убрать ключ и из текущего `oms1-secret`, после сохранения пересоздайте Secret по разделу 8. Значения в консоль не выводятся. Если какой-то ключ отсутствует в Secret, скрипт сохраняет доступные ключи и завершается с кодом `1`, перечисляя отсутствующие имена.

После пересоздания кластера восстановить secret из этого файла:

```powershell
$oms3PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS3_POSTGRES_PASSWORD=' }) -replace '^OMS3_POSTGRES_PASSWORD=', ''
$oms3ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS3_SERVICE_SECRET=' }) -replace '^OMS3_SERVICE_SECRET=', ''
$oms3PasswordForUrl = [Uri]::EscapeDataString($oms3PostgresPassword)
$oms2PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_POSTGRES_PASSWORD=' }) -replace '^OMS2_POSTGRES_PASSWORD=', ''
$oms2SecretKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_SECRET_KEY=' }) -replace '^OMS2_SECRET_KEY=', ''
$oms2ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS2_SERVICE_SECRET=' }) -replace '^OMS2_SERVICE_SECRET=', ''
$oms2PasswordForUrl = [Uri]::EscapeDataString($oms2PostgresPassword)
$oms2PersonalEncryptionKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^PERSON_DATA_ENCRYPTION_KEY=' }) -replace '^PERSON_DATA_ENCRYPTION_KEY=', ''
$oms2PersonalHmacKey = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^PERSON_IDENTIFIER_HMAC_KEY=' }) -replace '^PERSON_IDENTIFIER_HMAC_KEY=', ''
$oms4PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS4_POSTGRES_PASSWORD=' }) -replace '^OMS4_POSTGRES_PASSWORD=', ''
$oms4ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS4_SERVICE_SECRET=' }) -replace '^OMS4_SERVICE_SECRET=', ''
$oms4PasswordForUrl = [Uri]::EscapeDataString($oms4PostgresPassword)
$oms5PostgresPassword = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_POSTGRES_PASSWORD=' }) -replace '^OMS5_POSTGRES_PASSWORD=', ''
$oms5ServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_SERVICE_SECRET=' }) -replace '^OMS5_SERVICE_SECRET=', ''
$oms5InternalServiceSecret = (Get-Content "D:\ProjectsDocker\extrawork\.env.k8s.oms1" | Where-Object { $_ -match '^OMS5_INTERNAL_SERVICE_SECRET=' }) -replace '^OMS5_INTERNAL_SERVICE_SECRET=', ''
$oms5PasswordForUrl = [Uri]::EscapeDataString($oms5PostgresPassword)
.\platform\scripts\ensure-oms1-jwt-key.ps1 -EnvFile "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
kubectl -n oms create secret generic oms1-secret --from-env-file "D:\ProjectsDocker\extrawork\.env.k8s.oms1" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms2-secret `
  --from-literal=SECRET_KEY="$oms2SecretKey" `
  --from-literal=POSTGRES_PASSWORD="$oms2PostgresPassword" `
  --from-literal=DATABASE_URL="postgis://oms2:$oms2PasswordForUrl@oms2-postgres:5432/oms2" `
  --from-literal=SERVICE_CLIENT_SECRET="$oms2ServiceSecret" `
  --from-literal=PERSON_DATA_ENCRYPTION_KEY="$oms2PersonalEncryptionKey" `
  --from-literal=PERSON_IDENTIFIER_HMAC_KEY="$oms2PersonalHmacKey" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms3-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms3ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms3PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms3:$oms3PasswordForUrl@oms3-postgres:5432/oms3" `
  --from-literal=OMS5_INTERNAL_SERVICE_SECRET="$oms5InternalServiceSecret" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms4-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms4ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms4PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms4:$oms4PasswordForUrl@oms4-postgres:5432/oms4" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n oms create secret generic oms5-secret `
  --from-literal=SERVICE_CLIENT_SECRET="$oms5ServiceSecret" `
  --from-literal=POSTGRES_PASSWORD="$oms5PostgresPassword" `
  --from-literal=DATABASE_URL="postgresql://oms5:$oms5PasswordForUrl@oms5-postgres:5432/oms5" `
  --from-literal=OMS2_SERVICE_SECRET="$oms2ServiceSecret" `
  --from-literal=OMS5_INTERNAL_SERVICE_SECRET="$oms5InternalServiceSecret" `
  --dry-run=client -o yaml | kubectl apply -f -
```

`oms2-secret`, `oms3-secret`, `oms4-secret` и `oms5-secret` должны быть восстановлены до запуска соответствующих `postgres.yaml` и `deployment.yaml`. Значения `OMS2_POSTGRES_PASSWORD`, `OMS3_POSTGRES_PASSWORD`, `OMS4_POSTGRES_PASSWORD` и `OMS5_POSTGRES_PASSWORD` в `.env.k8s.oms1` должны совпадать с паролями пользователей в сохраненных базах.

Если `oms1-secret` был создан до перехода OMS1 на RS256 и не содержит `JWT_PRIVATE_KEY`, `save-k8s-secrets.ps1` сохранит остальные ключи, завершится с кодом `1` и перечислит отсутствующий ключ. Добавьте ключ скриптом `platform/scripts/ensure-oms1-jwt-key.ps1`, пересоздайте `oms1-secret` по разделу 8 и повторно запустите сохранение secrets. После этого `JWT_PRIVATE_KEY` хранится в `.env.k8s.oms1` вместе с остальными значениями.

### 24.5. Добавить или сменить OMS5_INTERNAL_SERVICE_SECRET

`OMS5_INTERNAL_SERVICE_SECRET` защищает внутренние вызовы OMS3 → OMS5. Значение должно совпадать в `oms3-secret` и `oms5-secret`. Для нового кластера ключ создается в разделе 8. Для существующего кластера используйте скрипт:

```powershell
.\platform\scripts\ensure-oms5-internal-secret.ps1 -EnvFile "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
```

Скрипт берет значение из `.env.k8s.oms1`. Если ключа нет, значение пустое или содержит placeholder, скрипт генерирует 32 случайных байта, обновляет `.env.k8s.oms1` и создает backup файла. Затем скрипт записывает одно и то же значение в `oms3-secret` и `oms5-secret`, перезапускает `deployment/oms3` и `deployment/oms5` и проверяет, что настройка видна в обоих pod.

Проверить план без изменений:

```powershell
.\platform\scripts\ensure-oms5-internal-secret.ps1 -DryRun
```

Сменить значение принудительно:

```powershell
.\platform\scripts\ensure-oms5-internal-secret.ps1 -Rotate
```

При смене значения OMS3 и OMS5 перезапускаются. На время rollout возможен короткий `401` на внутренних вызовах OMS3 → OMS5: старый pod OMS3 еще использует прежний токен, а новый pod OMS5 уже ожидает новый. В dev-кластере с одной репликой это окно равно времени рестарта.

Проверка после выполнения:

```powershell
kubectl -n oms exec deploy/oms5 -- python -c "from app.settings import settings; print(len(settings.oms5_internal_service_secret or ''))"
kubectl -n oms exec deploy/oms3 -- python -c "from app.settings import settings; print(len(settings.oms5_internal_service_secret or ''))"
```

Оба значения должны быть больше `0`. После этого повторно запустите `platform/scripts/save-k8s-secrets.ps1`, чтобы сохранить полный набор ключей.

## 25. Сброс dev-контура перед QA-прогоном

Перед приёмкой данных операторов и исполнителей схемы OMS1, OMS2 и OMS5 пересоздаются скриптом `platform/docs/qa/reset_dev_data.py`. Скрипт работает только с Kind-кластером (`kind` или `oms-cluster` в контексте) и namespace `oms`, требует `ALLOW_DEV_RESET=yes` и подтверждение `RESET`, не удаляет secrets, PVC, deployments и не трогает базы OMS3 и OMS4.

```powershell
$env:ALLOW_DEV_RESET="yes"
python platform/docs/qa/reset_dev_data.py
```

Порядок импорта QA-данных после сброса описан в `platform/docs/qa/OMS5-INT-0003_QA_shifts_import.md`. Проверка public/ops API на kind-стенде и полный API-сценарий: `platform/docs/qa/API-PUBLIC-OPS-KIND_QA.md` и `platform/docs/qa/OMS-API-FULL-FLOW_QA.md`.
