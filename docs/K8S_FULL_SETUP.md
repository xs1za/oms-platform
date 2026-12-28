# Развёртывание OMS в Kubernetes с нуля

Инструкция описывает локальный стенд на Windows 11: Docker Desktop, kind и kubectl. Она покрывает развёртывание, смену паролей и секретов, полную очистку, быстрый повторный запуск и правила остановки.

Повседневные операции, проверки API, диагностика и частые проблемы вынесены в `platform/docs/K8S_OPERATIONS.md`. В этом файле остаётся только то, что нужно для создания стенда и управления его жизненным циклом.

## 1. Что разворачивается

В Kubernetes разворачиваются:

- `OMS1` — сервис авторизации JWT.
- `OMS1 Postgres` — локальная PostgreSQL БД для `OMS1`.
- `OMS2` — сервис сотрудников Employee на Django.
- `OMS2 Postgres` — локальная PostGIS БД для `OMS2`.
- `OMS3` — сервис отчётов.
- `OMS4` — сервис уведомлений email.
- `OMS5` — сервис операционных сущностей: клиент, смена, исполнитель, табель.
- `PWA` — статическое SPA исполнителя (`pwa/k8s/deployment.yaml`), Service `pwa:80` для Gateway.
- `Kafka` — локальный single-node Kafka для межсервисных событий.
- `RabbitMQ` — локальная очередь команд для lightweight workers, retry и DLQ.
- `MailHog` — локальный SMTP-сервер и web UI для проверки писем OMS4.
- `AKHQ` — web UI для просмотра Kafka topics, messages и consumer groups.
- `RabbitMQ Management UI` — встроенный web UI RabbitMQ.
- `Prometheus`, `kube-state-metrics`, `prometheus-node-exporter` и `metrics-server` — метрики кластера для Freelens/OpenLens и Kubernetes Metrics API.
- `OpenSearch`, `OpenSearch Dashboards` и audit pipeline — хранение и просмотр audit-событий.
- `Envoy Gateway` с Gateway API — единая точка входа вместо `kubectl port-forward`.

Все образы локальные. Helm для dev-стенда не используется.

### 1.1. Связанные документы

- `platform/docs/K8S_OPERATIONS.md` — управление ресурсами, проверки API, сеть, диагностика, постоянные данные и частые проблемы.
- `platform/docs/DOCKER_TUNING.md` — лимиты памяти и логов Docker Desktop перед созданием кластера.
- `platform/docs/OPENLENS_GUIDE.md` — установка и настройка OpenLens/Freelens для kind-кластера `oms-cluster`.
- `platform/docs/GATEWAY_API.md` — устройство Gateway API, Envoy Gateway, порядок установки, проверки и удаления.
- `platform/docs/AUDIT_PIPELINE.md` — audit pipeline: Kafka `oms.audit.v1`, consumer, OpenSearch, ISM, replay и алерты.
- `platform/docs/OPENSEARCH_RUNBOOK.md` — эксплуатация OpenSearch и OpenSearch Dashboards.
- `platform/docs/PROBLEM_EVENT_WORKERS_PRODUCTION_RUNBOOK.md` — production rollout workers повторной обработки problem events OMS3 и OMS4.
- `platform/docs/PROBLEM_EVENT_JSON_IMPORT.md` — разовый импорт legacy JSON problem events и удаление PVC.
- `platform/docs/NODE_RED_KIND_SETUP.md` — установка Node-RED, RabbitMQ flow и подключение к kind.
- `platform/docs/NODE_RED_PROBLEM_EVENTS_DASHBOARD.md` — панель problem events в Node-RED Dashboard 2.0.
- `platform/docs/POSTMAN_OPENAPI_WORKFLOW.md` — сборка OpenAPI bundles и Postman collections.
- `platform/docs/SWAGGER_UPDATE_GUIDE.md` — публикация OpenAPI в Swagger UI.
- `platform/docs/API_VERSIONING_AND_REPO_COMMITS.md` — версионирование API и коммиты в несколько репозиториев.
- `platform/docs/ARCHITECTURAL_DESIGN.md` — архитектурное описание сервисов и потоков.
- `platform/docs/OMS2_DATABASE_ERD.md` и `platform/docs/OMS5_DATABASE_ERD.md` — схемы данных OMS2 и OMS5.
- `platform/docs/CI_CHECKS.md` — CI-проверки контрактов, bundles и тестов сервисов.

## 2. Предварительные требования

Должны быть установлены и доступны в PowerShell:

```powershell
docker version
kubectl version --client
kind version
```

`kubectl` должен быть не ниже 1.36. kind v0.33.0 создаёт кластер на Kubernetes 1.37.0, а допустимое расхождение версий клиента и сервера — один минор. Обновить клиент в Windows можно командой `choco upgrade kubernetes-cli` из PowerShell, запущенного от имени администратора.

Перед первым запуском кластера примените рекомендуемые лимиты памяти и ограничения логов Docker Desktop: `platform/docs/DOCKER_TUNING.md`. Правка `.wslconfig` требует `wsl --shutdown`, поэтому удобнее сделать это до сборки образов.

Docker Desktop должен быть запущен:

```powershell
Start-Process "C:\Program Files\Docker\Docker\Docker Desktop.exe"
docker version
```

Если `docker version` ещё не отвечает, дождитесь завершения запуска Docker Desktop и повторите команду.

Docker Desktop Kubernetes можно отключить, чтобы не путаться с context. Для этой инструкции используется отдельный kind-кластер `oms-cluster`.

## 3. Развёртывание с нуля

Шаги 3.1–3.13 выполняются по порядку на пустом кластере. Если кластер уже существует и его нужно пересоздать, сначала выполните очистку из раздела 5, затем быстрый старт из раздела 6.

### 3.1. Каталог проекта и постоянные данные

```powershell
cd D:\ProjectsDocker\extrawork
```

Проверить структуру:

```powershell
dir OMS1
dir OMS2
dir OMS3
dir OMS4
dir OMS5
dir platform\k8s
```

Постоянные данные хранятся в host-папках проекта и монтируются в kind node через `platform/k8s/kind-cluster.yaml`. Создайте каталоги до создания кластера:

```powershell
$dataDirs = @(
    ".runtime\oms1-postgres-data"
    ".runtime\oms2-postgres-data"
    ".runtime\oms3-postgres-data"
    ".runtime\oms4-postgres-data"
    ".runtime\oms5-postgres-data"
    ".runtime\oms3-reports-data"
    ".runtime\kafka-data"
    ".runtime\opensearch-data"
    ".runtime\prometheus-data"
)
foreach ($dir in $dataDirs) {
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
}
```

| Host path | kind node path | Pod path |
| --- | --- | --- |
| `.runtime\oms1-postgres-data` | `/mnt/oms-data/oms1-postgres-data` | `/var/lib/postgresql/data` |
| `.runtime\oms2-postgres-data` | `/mnt/oms-data/oms2-postgres-data` | `/var/lib/postgresql/data` |
| `.runtime\oms3-postgres-data` | `/mnt/oms-data/oms3-postgres-data` | `/var/lib/postgresql/data` |
| `.runtime\oms4-postgres-data` | `/mnt/oms-data/oms4-postgres-data` | `/var/lib/postgresql/data` |
| `.runtime\oms5-postgres-data` | `/mnt/oms-data/oms5-postgres-data` | `/var/lib/postgresql/data` |
| `.runtime\oms3-reports-data` | `/mnt/oms-data/oms3-reports-data` | `/data/reports` |
| `.runtime\kafka-data` | `/mnt/oms-data/kafka-data` | `/var/lib/kafka/data` |
| `.runtime\opensearch-data` | `/mnt/oms-data/opensearch-data` | `/usr/share/opensearch/data` |
| `.runtime\prometheus-data` | `/mnt/oms-data/prometheus-data` | `/prometheus` |

RabbitMQ и Mailhog хранят данные в PVC `rabbitmq-data` и `mailhog-data` на StorageClass `standard`. Эти каталоги находятся внутри kind node container: они переживают рестарт pod, но не `kind delete cluster`.

Файлы данных не коммитятся в Git. Папка `.runtime/` добавлена в `.gitignore`.

### 3.2. Файл `.env.k8s.oms1`

Для OMS1–OMS5, PostgreSQL и сервисных клиентов локальные значения Kubernetes Secret хранятся в одном файле `D:\ProjectsDocker\extrawork\.env.k8s.oms1`. Файл добавлен в `.gitignore` и не должен коммититься.

Создайте файл, если его ещё нет:

```powershell
$envFile = "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
if (-not (Test-Path -LiteralPath $envFile)) {
@'
# OMS1
POSTGRES_PASSWORD=change-me-oms1-postgres-password
ADMIN_INITIAL_PASSWORD=change-me-admin-password
REDIS_PASSWORD=change-me-oms1-login-rate-limit-redis-password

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
'@ | Set-Content -Encoding utf8 -Path $envFile
}
```

Файл должен быть в UTF-8 без BOM: `kubectl create secret --from-env-file` не разбирает BOM и может принять первую строку за ключ без значения. PowerShell 7 (`pwsh`) пишет UTF-8 без BOM. В Windows PowerShell 5.1 `Set-Content -Encoding utf8` добавляет BOM, поэтому сохраняйте файл так, где `$lines` — массив строк:

```powershell
[IO.File]::WriteAllLines($envFile, $lines, (New-Object System.Text.UTF8Encoding($false)))
```

OMS1 подписывает access tokens алгоритмом RS256, поэтому `JWT_SECRET_KEY` больше не используется. Вместо него в `.env.k8s.oms1` нужен PEM private RSA key в `JWT_PRIVATE_KEY`. Ключ создаёт скрипт `platform/scripts/ensure-oms1-jwt-key.ps1` в разделе 3.3. Он записывает `JWT_PRIVATE_KEY` в блок `# OMS1` сразу после `ADMIN_INITIAL_PASSWORD`, поэтому в готовом файле на одну переменную больше, чем в шаблоне выше. Повторный запуск скрипта файл не меняет.

Для дальнейших команд определите функцию чтения:

```powershell
$envFile = "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
function Get-OmsEnvValue {
    param([Parameter(Mandatory)][string]$Key)
    $line = Get-Content -LiteralPath $envFile |
        Where-Object { $_ -match "^$([regex]::Escape($Key))=" } |
        Select-Object -First 1
    if (-not $line) { throw "В $envFile нет ключа $Key" }
    return ($line -split '=', 2)[1]
}
```

Проверить, что файл содержит все обязательные ключи:

```powershell
$requiredKeys = @(
    "POSTGRES_PASSWORD"
    "ADMIN_INITIAL_PASSWORD"
    "OMS2_SECRET_KEY"
    "OMS2_POSTGRES_PASSWORD"
    "OMS2_SERVICE_SECRET"
    "PERSON_DATA_ENCRYPTION_KEY"
    "PERSON_IDENTIFIER_HMAC_KEY"
    "OMS3_POSTGRES_PASSWORD"
    "OMS3_SERVICE_SECRET"
    "OMS4_POSTGRES_PASSWORD"
    "OMS4_SERVICE_SECRET"
    "OMS5_POSTGRES_PASSWORD"
    "OMS5_SERVICE_SECRET"
    "OMS5_INTERNAL_SERVICE_SECRET"
)
$missingKeys = $requiredKeys | Where-Object {
    try { [string]::IsNullOrWhiteSpace((Get-OmsEnvValue $_)) } catch { $true }
}
if ($missingKeys) { throw "В $envFile отсутствуют ключи: $($missingKeys -join ', ')" }
```

`PERSON_DATA_ENCRYPTION_KEY` и `PERSON_IDENTIFIER_HMAC_KEY` участвуют в проверке readiness OMS2: без них pod не станет `Ready` и будет отдавать 503 на `/health/ready/`. Placeholder-значения не подойдут. Первый ключ должен быть валидным ключом Fernet (44 символа, url-safe base64), второй — строкой не короче 32 байт. Сгенерируйте настоящие значения один раз и запишите их в файл:

```powershell
# Выполнить только при первой настройке файла.
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$encBytes = New-Object byte[] 32
$hmacBytes = New-Object byte[] 32
$rng.GetBytes($encBytes)
$rng.GetBytes($hmacBytes)
$encKey = [Convert]::ToBase64String($encBytes).Replace('+','-').Replace('/','_')
$hmacKey = [Convert]::ToBase64String($hmacBytes)
$lines = Get-Content -LiteralPath $envFile
$lines = $lines -replace '^PERSON_DATA_ENCRYPTION_KEY=.*$', "PERSON_DATA_ENCRYPTION_KEY=$encKey"
$lines = $lines -replace '^PERSON_IDENTIFIER_HMAC_KEY=.*$', "PERSON_IDENTIFIER_HMAC_KEY=$hmacKey"
$lines | Set-Content -Encoding utf8 -Path $envFile
```

Ключи генерируются один раз: повторная генерация сделает уже сохранённые персональные данные нечитаемыми.

Если папки `.runtime\oms1-postgres-data`–`.runtime\oms5-postgres-data` уже содержат данные, значения `POSTGRES_PASSWORD`, `OMS2_POSTGRES_PASSWORD`–`OMS5_POSTGRES_PASSWORD`, `ADMIN_INITIAL_PASSWORD` и `OMS2_SERVICE_SECRET`–`OMS5_SERVICE_SECRET` должны быть теми же, что использовались при первичной инициализации. Пароли PostgreSQL должны совпадать с паролями пользователей `oms1`–`oms5`; иначе соответствующий сервис не подключится к сохранённой базе.

Для локального dev-стенда placeholder-пароли из шаблона допустимы. Для любого стенда с реальными данными замените их на сгенерированные значения до создания Kubernetes Secret.

### 3.3. JWT signing key OMS1

Скрипт создаёт PEM private RSA key и записывает его в `JWT_PRIVATE_KEY`:

```powershell
.\platform\scripts\ensure-oms1-jwt-key.ps1 -EnvFile "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
```

Скрипт идемпотентен: если `JWT_PRIVATE_KEY` уже настроен, файл не меняется. Повторная генерация ключа делает недействительными ранее выданные access tokens, но не затрагивает данные в PostgreSQL.

### 3.4. Создать kind-кластер

Кластер создаётся из файла `platform/k8s/kind-cluster.yaml`. В нём настроены:

- имя кластера `oms-cluster`;
- проброс host-портов `80` и `443` на NodePort `30080` и `30443` внутри kind node; HTTP listener использует `30080`, HTTPS listener — `30443`;
- host mounts для постоянных данных из таблицы раздела 3.1.

Если `kind get clusters` уже показывает `oms-cluster`, новый кластер не создавайте: переходите к разделу 3.5. Для пересоздания используйте разделы 5 и 6.

Создать кластер:

```powershell
kind create cluster --config platform/k8s/kind-cluster.yaml
kubectl config use-context kind-oms-cluster
```

Проверить:

```powershell
kind get clusters
kubectl config current-context
kubectl get nodes
```

Ожидаемо: кластер `oms-cluster`, context `kind-oms-cluster`, node `oms-cluster-control-plane` в состоянии `Ready`.

Проверить, что host mounts видны внутри kind node:

```powershell
docker exec oms-cluster-control-plane sh -c "mount | grep /mnt/oms-data"
```

Ожидаемо девять строк: `oms1-postgres-data`, `oms2-postgres-data`, `oms3-postgres-data`, `oms4-postgres-data`, `oms5-postgres-data`, `oms3-reports-data`, `kafka-data`, `opensearch-data`, `prometheus-data`. Если строк меньше, `extraMounts` не применились: PostgreSQL, Kafka, OpenSearch и Prometheus запишут данные внутрь kind node, и они пропадут при следующем `kind delete cluster`.

Изменения `extraMounts` и `extraPortMappings` в `platform/k8s/kind-cluster.yaml` не применяются к уже созданному кластеру. Docker фиксирует проброс портов и mounts при создании контейнера. Для новых портов или каталогов кластер нужно пересоздать.

### 3.5. Собрать и загрузить Docker-образы

Сборка выполняется из корневой папки проектов `D:\ProjectsDocker\extrawork`. Команды собирают образы без кэша; если кэш нужен, уберите `--no-cache`.

```powershell
docker build -t oms1:latest .\OMS1 --no-cache
docker build -t oms2:latest .\OMS2 --no-cache
docker build -t oms3:latest .\OMS3 --no-cache
docker build -t oms4:latest .\OMS4 --no-cache
docker build -t oms5:latest .\OMS5 --no-cache
```

kind-кластер не видит локальные Docker images автоматически. Загрузить образы сервисов в node:

```powershell
foreach ($image in @("oms1:latest", "oms2:latest", "oms3:latest", "oms4:latest", "oms5:latest")) {
    kind load docker-image $image --name oms-cluster
}
```

Инфраструктурные образы загружаются иначе: сначала `docker pull`, затем импорт в node через `ctr`. `kind load` для них не используется: он вызывает `ctr images import --all-platforms`, а у образов с attestation-манифестами (например `apache/kafka`) импорт падает с `content digest ...: not found`.

```powershell
$infraImages = @(
    "postgres:16.4-bookworm"
    "postgis/postgis:16-3.4"
    "rabbitmq:3.13-management"
    "mailhog/mailhog:v1.0.1"
    "tchiotludo/akhq:0.25.1"
    "registry.k8s.io/kube-state-metrics/kube-state-metrics:v2.14.0"
    "apache/kafka:3.7.0"
    "redis:7.4.2-alpine"
    "oliver006/redis_exporter:v1.67.0"
)
foreach ($image in $infraImages) {
    docker pull $image
    docker save $image | docker exec --privileged -i oms-cluster-control-plane ctr --namespace=k8s.io images import --snapshotter=overlayfs -
}
```

`docker save` работает только с образами, которые уже есть локально, и в registry не ходит. Без `docker pull` он завершится с `No such image`, а `ctr` получит пустой поток и напишет `unrecognized image format`.

Остальные инфраструктурные образы в этот список не входят: `prom/prometheus:v2.55.1`, `quay.io/prometheus/node-exporter:v1.8.2`, `opensearchproject/opensearch:2.19.0`, `opensearchproject/opensearch-dashboards:2.19.0`, `danielqsj/kafka-exporter:v1.8.0`, `prometheuscommunity/elasticsearch-exporter:v1.8.0` и `curlimages/curl:8.10.1`. Их скачивает kubelet при первом `kubectl apply` в разделе 3.7, поэтому kind node должен иметь доступ к registry. Для стенда без интернета добавьте эти образы в `$infraImages` и выполните цикл выше.

Проверить список в node:

```powershell
docker exec oms-cluster-control-plane crictl images | findstr /I "oms rabbitmq akhq kube-state kafka postgres postgis mailhog"
```

Ожидаемо: пять образов `oms1`–`oms5` с тегом `latest` и семь инфраструктурных: `postgres`, `postgis`, `rabbitmq`, `mailhog`, `akhq`, `kube-state-metrics`, `apache/kafka`. `oms-audit-consumer` появится после раздела 3.7.

Сравнить локальные образы и образы в node:

```powershell
.\platform\scripts\compare-kind-images.ps1 -IncludeInfra
```

Скрипт сравнивает diff_id слоёв, а не image ID: containerd 2.x отдаёт в CRI другой дайджест. Статусы:

- `OK` — содержимое совпадает;
- `MISMATCH` — в node лежит другая сборка, нужна повторная загрузка;
- `MISSING_IN_KIND` — образ не загружен в node;
- `ABSENT` — образа нет ни локально, ни в node: выполнить `docker build` или `docker pull`;
- `NODE_ONLY` — образ есть только в node.

Перезагрузить проблемные образы и сразу перепроверить:

```powershell
.\platform\scripts\compare-kind-images.ps1 -Reload
```

Код выхода: `0` — все совпало, `1` — есть расхождения, `2` — Docker или node container недоступны.

### 3.6. Установить Envoy Gateway

Gateway API — это спецификация, для неё нужен контроллер. Используется Envoy Gateway: он поддерживает фильтр `URLRewrite`, CORS и JWT authentication через `SecurityPolicy`.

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

`install.yaml` не создаёт `GatewayClass`. Она создаётся вместе с `Gateway` из `platform/k8s/gateway/gateway.yaml` в разделе 3.12.

Если сеть до GitHub нестабильна, скачайте manifest один раз и применяйте его из проекта:

```powershell
Invoke-WebRequest -Uri "https://github.com/envoyproxy/gateway/releases/download/latest/install.yaml" -OutFile "platform/k8s/envoy-gateway-install.yaml"
kubectl apply --server-side -f platform/k8s/envoy-gateway-install.yaml
kubectl wait -n envoy-gateway-system --for=condition=Available deployment/envoy-gateway --timeout=300s
```

### 3.7. Создать namespace и развернуть инфраструктуру

```powershell
kubectl apply -f platform/k8s/namespace.yaml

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

Этот же блок повторяют при обновлении `metrics-server`: `kubectl apply` нового `components.yaml` сбрасывает args, поэтому patch выполняют заново. Проверка и порядок обновления описаны в разделе 7.2.3.

Если кластер создан до INFRA-OPS-0010 и PVC `data-kafka-0`, `data-opensearch-0` или `prometheus-data` всё ещё используют StorageClass `standard`, прямой `kubectl apply` этих манифестов завершится ошибкой immutable field. Сначала выполните перенос из `platform/docs/K8S_OPERATIONS.md`, раздел 7.7.

Первый запуск OpenSearch занимает несколько минут. Дождитесь завершения init Job-ов:

```powershell
kubectl -n oms rollout status statefulset/opensearch --timeout=300s
kubectl -n oms wait --for=condition=complete job/opensearch-init --timeout=300s
kubectl -n oms wait --for=condition=complete job/opensearch-dashboards-init --timeout=300s
kubectl -n oms rollout status deployment/audit-consumer --timeout=180s
```

Архитектура audit pipeline, параметры топика `oms.audit.v1`, схема события, replay и алерты описаны в `platform/docs/AUDIT_PIPELINE.md`. Работа с OpenSearch и Dashboards, проверка индексов и alias, ISM-политика хранения 30 дней и диагностика consumer — в `platform/docs/OPENSEARCH_RUNBOOK.md`.

### 3.8. Создать Kubernetes Secrets OMS

Секреты создаются из `.env.k8s.oms1`. Команды используют функцию `Get-OmsEnvValue` из раздела 3.2; если вы начали новую сессию PowerShell, определите её снова. Параметры Redis username rate limit и действия при outage описаны в `platform/docs/OMS1_LOGIN_RATE_LIMIT_REDIS_RUNBOOK.md`.

Скопируйте функцию в текущее окно и убедитесь, что она доступна:

```powershell
$envFile = "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
function Get-OmsEnvValue {
    param([Parameter(Mandatory)][string]$Key)
    $line = Get-Content -LiteralPath $envFile |
        Where-Object { $_ -match "^$([regex]::Escape($Key))=" } |
        Select-Object -First 1
    if (-not $line) { throw "В $envFile нет ключа $Key" }
    return ($line -split '=', 2)[1]
}
if (-not (Get-Command Get-OmsEnvValue -ErrorAction SilentlyContinue)) {
    throw "Функция Get-OmsEnvValue не определена."
}
```

Функция, объявленная в одном окне PowerShell, не видна в другом. Если пропустить этот шаг, `[Uri]::EscapeDataString($null)` вернёт пустую строку и Secret будет создан с пустым паролем в `DATABASE_URL`; сервис после этого не подключится к БД. Перед созданием Secret проверьте, что переменные заполнены:

```powershell
$readValues = @{
    OMS2_POSTGRES_PASSWORD = $oms2PostgresPassword
    OMS2_SECRET_KEY = $oms2SecretKey
    OMS2_SERVICE_SECRET = $oms2ServiceSecret
    PERSON_DATA_ENCRYPTION_KEY = $oms2PersonalEncryptionKey
    PERSON_IDENTIFIER_HMAC_KEY = $oms2PersonalHmacKey
}
$emptyValues = $readValues.Keys | Where-Object { [string]::IsNullOrWhiteSpace($readValues[$_]) }
if ($emptyValues) { throw "Пустые значения: $($emptyValues -join ', ')" }
```

Прочитать значения в переменные:

```powershell
$oms2PostgresPassword = Get-OmsEnvValue "OMS2_POSTGRES_PASSWORD"
$oms2SecretKey = Get-OmsEnvValue "OMS2_SECRET_KEY"
$oms2ServiceSecret = Get-OmsEnvValue "OMS2_SERVICE_SECRET"
$oms2PersonalEncryptionKey = Get-OmsEnvValue "PERSON_DATA_ENCRYPTION_KEY"
$oms2PersonalHmacKey = Get-OmsEnvValue "PERSON_IDENTIFIER_HMAC_KEY"
$oms2PasswordForUrl = [Uri]::EscapeDataString($oms2PostgresPassword)

$oms3PostgresPassword = Get-OmsEnvValue "OMS3_POSTGRES_PASSWORD"
$oms3ServiceSecret = Get-OmsEnvValue "OMS3_SERVICE_SECRET"
$oms3PasswordForUrl = [Uri]::EscapeDataString($oms3PostgresPassword)

$oms4PostgresPassword = Get-OmsEnvValue "OMS4_POSTGRES_PASSWORD"
$oms4ServiceSecret = Get-OmsEnvValue "OMS4_SERVICE_SECRET"
$oms4PasswordForUrl = [Uri]::EscapeDataString($oms4PostgresPassword)

$oms5PostgresPassword = Get-OmsEnvValue "OMS5_POSTGRES_PASSWORD"
$oms5ServiceSecret = Get-OmsEnvValue "OMS5_SERVICE_SECRET"
$oms5InternalServiceSecret = Get-OmsEnvValue "OMS5_INTERNAL_SERVICE_SECRET"
$oms5PasswordForUrl = [Uri]::EscapeDataString($oms5PostgresPassword)
```

Создать секреты:

```powershell
# Идемпотентно: ключ уже создан в разделе 3.3, повторный запуск файл не меняет.
.\platform\scripts\ensure-oms1-jwt-key.ps1 -EnvFile "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
kubectl -n oms create secret generic oms1-secret --from-env-file "D:\ProjectsDocker\extrawork\.env.k8s.oms1" --dry-run=client -o yaml | kubectl apply -f -

# Отдельная Redis Secret: в Redis pod и exporter передаётся только REDIS_PASSWORD.
$redisRateLimitPassword = Get-OmsEnvValue "REDIS_PASSWORD"
kubectl -n oms create secret generic oms1-login-rate-limit-redis `
  --from-literal=REDIS_PASSWORD="$redisRateLimitPassword" `
  --dry-run=client -o yaml | kubectl apply -f -
Remove-Variable redisRateLimitPassword
kubectl apply -f platform/k8s/redis-login-rate-limit.yaml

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

`oms3-secret` содержит `OMS5_INTERNAL_SERVICE_SECRET`, `oms5-secret` — `OMS2_SERVICE_SECRET` и `OMS5_INTERNAL_SERVICE_SECRET`. Без этих ключей внутренние маршруты OMS3 → OMS5 и OMS2 → OMS5 возвращают `401`, а Kind E2E падает на чтении Secret. Для существующего кластера `OMS5_INTERNAL_SERVICE_SECRET` добавляется по разделу 4.5, `OMS2_SERVICE_SECRET` в `oms5-secret` — по разделу 4.1.

При первом развёртывании менять значения не нужно: они уже применены. Смена паролей и секретов описана в разделе 4.

### 3.9. Развернуть OMS1–OMS5

```powershell
kubectl apply -f OMS1/k8s/
# OMS2 применяется по файлам: OMS2/k8s/secret.yaml содержит placeholder и перезапишет oms2-secret.
kubectl apply -f OMS2/k8s/configmap.yaml -f OMS2/k8s/postgres.yaml -f OMS2/k8s/deployment.yaml -f OMS2/k8s/operations-consumer.yaml -f OMS2/k8s/outbox-worker.yaml -f OMS2/k8s/service.yaml
kubectl apply -f OMS3/k8s/
kubectl apply -f OMS4/k8s/
kubectl apply -f OMS5/k8s/
```

Проверить pods:

```powershell
kubectl -n oms get pods
```

Ожидаемо:

| Группа | Ресурсы |
| --- | --- |
| Инфраструктура | `kafka-0`, `rabbitmq`, `oms1-login-rate-limit-redis`, `mailhog`, `akhq`, `prometheus`, `kube-state-metrics`, `prometheus-node-exporter` |
| Audit и OpenSearch | `opensearch-0`, `opensearch-dashboards`, `opensearch-exporter`, `audit-consumer`, `kafka-audit-lag-exporter` |
| OMS | `oms1`–`oms5`, `oms1-postgres`–`oms5-postgres`, `oms2-operations-consumer`, `oms2-outbox-worker`, `oms3`/`oms4` workers и relays |

Все Deployment и StatefulSet должны быть в состоянии `Running`. Одноразовые Job `opensearch-init` и `opensearch-dashboards-init`, а также запуски CronJob `oms3-problem-event-retention` и `oms4-problem-event-retention` могут быть в состоянии `Completed` — это норма.

`oms3-problem-event-worker` и `oms4-problem-event-worker` читают RabbitMQ queues `problem-events.reprocess` / `problem-events.reprocess.manual` и выполняют повторную обработку Kafka problem events. Production rollout описан в `platform/docs/PROBLEM_EVENT_WORKERS_PRODUCTION_RUNBOOK.md`. Разовый импорт старого JSON-хранилища и удаление PVC `oms3-problem-events-pvc` / `oms4-problem-events-pvc` — в `platform/docs/PROBLEM_EVENT_JSON_IMPORT.md`.

#### 3.9.1. Создать Django superuser для OMS2 admin

После первого разворачивания новой БД создайте пользователя для Django admin. Django-проект уже находится в `OMS2`, `django-admin startproject` выполнять не нужно.

Создать или обновить superuser `admin/admin` в работающем OMS2 pod:

```powershell
kubectl -n oms exec deployment/oms2 -- python manage.py shell -c "from django.contrib.auth import get_user_model; User=get_user_model(); u, created = User.objects.get_or_create(username='admin', defaults={'email':'admin@example.local','is_staff':True,'is_superuser':True}); u.is_staff=True; u.is_superuser=True; u.set_password('admin'); u.save(); print('created' if created else 'updated')"
```

Ожидаемый вывод: `created` или `updated`.

Django admin будет доступен по адресу `http://ops.oms.test/oms2/admin/` после записи в hosts (раздел 3.11) и применения Gateway (раздел 3.12). Проверка входит в раздел 3.13.

### 3.10. Установить Node-RED

Node-RED работает вне kind отдельным Docker-контейнером. Установка контейнера, подключение к Docker-сети `kind`, определение IP узла и NodePort RabbitMQ, установка модуля AMQP, импорт RabbitMQ flow, настройка узла `RabbitMQ OMS Broker` и проверка описаны в `platform/docs/NODE_RED_KIND_SETUP.md`, разделы 1–11.

Выполните его до перехода к разделу 3.11. На этом шаге Gateway ещё не установлен, поэтому панель problem events не импортируется.

Панель problem events устанавливается после разделов 3.12–3.13, когда Gateway `ops.oms.test` уже работает: `platform/docs/NODE_RED_PROBLEM_EVENTS_DASHBOARD.md`. Порядок строгий: сначала `NODE_RED_KIND_SETUP.md`, затем `NODE_RED_PROBLEM_EVENTS_DASHBOARD.md`.

### 3.11. Настроить локальный DNS через hosts

Откройте файл от имени администратора:

```text
C:\Windows\System32\drivers\etc\hosts
```

Добавьте строки:

```text
127.0.0.1 api.oms.test
127.0.0.1 ops.oms.test
127.0.0.1 pwa.oms.test
127.0.0.1 prometheus.oms.local
127.0.0.1 kafka.oms.local
127.0.0.1 rabbitmq.oms.local
127.0.0.1 mailhog.oms.local
```

Проверить:

```powershell
ping api.oms.test
ping ops.oms.test
ping pwa.oms.test
ping prometheus.oms.local
ping kafka.oms.local
ping rabbitmq.oms.local
ping mailhog.oms.local
```

Все имена должны резолвиться в `127.0.0.1`.

### 3.12. Развернуть PWA и применить Gateway API

Сначала разверните PWA в namespace `oms`: Deployment использует ConfigMap `pwa-config` (`API_BASE_URL=https://api.oms.test`) и публикует Service `pwa:80`.

```powershell
kubectl apply -f platform/k8s/namespace.yaml
kubectl apply -f pwa/k8s/deployment.yaml
kubectl rollout status deployment/pwa -n oms --timeout=180s
```

Deployment закрепляет immutable short-SHA тег опубликованного GHCR образа (`ghcr.io/xs1za/oms-pwa:487b384` в текущем manifest). Не используйте плавающий тег `:main`: после публикации нового образа из основной ветки обновите short SHA в `pwa/k8s/deployment.yaml` и примените manifest повторно.

Затем выпустите TLS Secret и примените Gateway:

```powershell
./platform/scripts/ensure_kind_gateway_tls.ps1
kubectl apply -f platform/k8s/gateway/
kubectl wait -n oms --for=condition=Programmed gateway/oms-gateway --timeout=300s
```

Скрипт `ensure_kind_gateway_tls.ps1` требует установленный `mkcert`; он устанавливает локальный CA, выпускает сертификат `*.oms.test`/`oms.test` и создаёт Secret `oms/oms-gateway-tls` для HTTPS listener.

Проверить:

```powershell
kubectl get gatewayclass eg
kubectl -n oms get deployment,service,gateway,httproute,securitypolicy
curl.exe -i --resolve pwa.oms.test:443:127.0.0.1 https://pwa.oms.test/healthz
```

Ожидаемо: `GatewayClass` `eg` в состоянии `Accepted=True`, `Gateway` `oms-gateway` с `PROGRAMMED=True`, Deployment `pwa` готов, девять HTTPRoute: `oms-api`, `oms-api-anonymous`, `oms-ops`, `oms-ops-health`, `prometheus`, `kafka-ui`, `rabbitmq`, `mailhog`, `performer-pwa`. `performer-pwa` ссылается на Service `pwa:80` из `PWA-OPS-0001` (`pwa/k8s/deployment.yaml`); `https://pwa.oms.test/healthz` возвращает `200`. Если пропустить применение `pwa/k8s/deployment.yaml`, HTTPS listener работает, а маршрут PWA отвечает `503`.

Маршруты заданы в `platform/k8s/gateway/httproutes.yaml`, CORS и JWT — в `securitypolicy-cors.yaml` и `securitypolicy-jwt.yaml`. Устройство Gateway API, HTTPS listener, staging/production overlays и staging allowlist описаны в `platform/docs/GATEWAY_API.md`.

### 3.13. Критерии завершения развёртывания

Развёртывание завершено, когда:

- все Deployment и StatefulSet в namespace `oms` имеют готовые pod-ы;
- `Gateway` `oms-gateway` имеет `PROGRAMMED=True`, `https://pwa.oms.test/healthz` возвращает `200`;
- health, liveness и readiness OMS1–OMS5 возвращают `200`;
- Django admin OMS2 отвечает `302`, статика — `200`;
- внутренние service secrets попали в OMS3 и OMS5.

Проверки health, Django admin, статики и API выполняются по `platform/docs/K8S_OPERATIONS.md`: health и UI — разделы 4.1–4.2, запросы OMS1–OMS5 — разделы 4.3–4.7. Ответ `503` на readiness означает, что сервис не видит БД или Kafka; у OMS1 дополнительно проверяется JWT signing key, у OMS2 — ключи персональных данных.

Проверить internal service secrets:

```powershell
kubectl -n oms exec deploy/oms5 -- python -c "from app.settings import settings; print(len(settings.oms2_service_secret or ''), len(settings.oms5_internal_service_secret or ''))"
kubectl -n oms exec deploy/oms3 -- python -c "from app.settings import settings; print(len(settings.oms5_internal_service_secret or ''))"
```

Ожидаемо: OMS5 печатает два числа больше `0`, OMS3 — одно число больше `0`. Если получен `0`, пересоздайте `oms3-secret` и `oms5-secret` по разделу 3.8 и перезапустите `deployment/oms3` и `deployment/oms5`.

Панель problem events не входит в обязательную точку завершения: её можно установить позже по `platform/docs/NODE_RED_PROBLEM_EVENTS_DASHBOARD.md`.

## 4. Смена паролей и секретов

Все операции ниже выполняются на уже работающем кластере. При первом развёртывании менять ничего не нужно: значения из `.env.k8s.oms1` уже применены.

Перед изменениями сохраните текущие секреты в файл по разделу 4.4. Команды используют переменную `$envFile` и функцию `Get-OmsEnvValue` из раздела 3.2: если вы начали новую сессию PowerShell, определите их снова. Запись файла через `Set-Content -Encoding utf8` рассчитана на PowerShell 7; в Windows PowerShell 5.1 используйте способ без BOM из раздела 3.2.

### 4.1. Сменить пароль admin и service secrets OMS1

`ADMIN_INITIAL_PASSWORD` и `OMS2_SERVICE_SECRET`–`OMS5_SERVICE_SECRET` используются seed-командой только при создании отсутствующих записей в пустой БД. Если пользователь `admin` или service client уже есть в PostgreSQL, изменение `.env.k8s.oms1` не меняет hash в таблицах `users` и `service_clients`.

Речь про пользователя API OMS1, который используется для `POST /v1/auth/token`. Django superuser OMS2 для `admin/` — отдельная учётная запись, она создаётся в разделе 3.9.1 и на секреты OMS1 не влияет.

Сменить пароль `admin`:

```powershell
kubectl -n oms exec deployment/oms1 -- python -m app.set_user_password admin "new-admin-password"
```

Обновить значение в `.env.k8s.oms1`:

```powershell
(Get-Content -LiteralPath $envFile) -replace '^ADMIN_INITIAL_PASSWORD=.*$', 'ADMIN_INITIAL_PASSWORD=new-admin-password' |
    Set-Content -Encoding utf8 -Path $envFile
```

Сменить service secrets:

```powershell
kubectl -n oms exec deployment/oms1 -- python -m app.set_service_secret OMS2 "new-oms2-secret"
kubectl -n oms exec deployment/oms1 -- python -m app.set_service_secret OMS3 "new-oms3-secret"
kubectl -n oms exec deployment/oms1 -- python -m app.set_service_secret OMS4 "new-oms4-secret"
kubectl -n oms exec deployment/oms1 -- python -m app.set_service_secret OMS5 "new-oms5-secret"
```

Обновить значения в `.env.k8s.oms1`:

```powershell
$lines = Get-Content -LiteralPath $envFile
$lines = $lines -replace '^OMS2_SERVICE_SECRET=.*$', 'OMS2_SERVICE_SECRET=new-oms2-secret'
$lines = $lines -replace '^OMS3_SERVICE_SECRET=.*$', 'OMS3_SERVICE_SECRET=new-oms3-secret'
$lines = $lines -replace '^OMS4_SERVICE_SECRET=.*$', 'OMS4_SERVICE_SECRET=new-oms4-secret'
$lines = $lines -replace '^OMS5_SERVICE_SECRET=.*$', 'OMS5_SERVICE_SECRET=new-oms5-secret'
$lines | Set-Content -Encoding utf8 -Path $envFile
```

Обновить `oms1-secret`, который хранит канонические значения для seed-команды и для `platform/scripts/save-k8s-secrets.ps1`:

```powershell
kubectl -n oms patch secret oms1-secret --type merge -p '{"stringData":{"ADMIN_INITIAL_PASSWORD":"new-admin-password","OMS2_SERVICE_SECRET":"new-oms2-secret","OMS3_SERVICE_SECRET":"new-oms3-secret","OMS4_SERVICE_SECRET":"new-oms4-secret","OMS5_SERVICE_SECRET":"new-oms5-secret"}}'
```

Обновить Kubernetes Secrets сервисов-клиентов, чтобы OMS2–OMS5 использовали новые plaintext secrets при обращении к OMS1:

```powershell
kubectl -n oms patch secret oms2-secret --type merge -p '{"stringData":{"SERVICE_CLIENT_SECRET":"new-oms2-secret"}}'
kubectl -n oms patch secret oms3-secret --type merge -p '{"stringData":{"SERVICE_CLIENT_SECRET":"new-oms3-secret"}}'
kubectl -n oms patch secret oms4-secret --type merge -p '{"stringData":{"SERVICE_CLIENT_SECRET":"new-oms4-secret"}}'
kubectl -n oms patch secret oms5-secret --type merge -p '{"stringData":{"SERVICE_CLIENT_SECRET":"new-oms5-secret","OMS2_SERVICE_SECRET":"new-oms2-secret"}}'
```

`oms5-secret` содержит два секрета: `SERVICE_CLIENT_SECRET` для вызовов OMS1 и `OMS2_SERVICE_SECRET` для проверки входящих вызовов от OMS2. При смене пароля OMS2 обновите оба значения, иначе OMS2 → OMS5 будет получать `401 service_token_required`.

Перезапустить сервисы и worker-ы, чтобы pod-ы перечитали env:

```powershell
$deployments = @(
    "oms2"
    "oms2-operations-consumer"
    "oms2-outbox-worker"
    "oms3"
    "oms3-problem-event-worker"
    "oms3-problem-event-relay"
    "oms3-audit-relay"
    "oms4"
    "oms4-email-worker"
    "oms4-problem-event-worker"
    "oms4-problem-event-relay"
    "oms4-audit-relay"
    "oms5"
)
foreach ($name in $deployments) {
    kubectl -n oms rollout restart "deployment/$name"
}
```

### 4.2. Сменить `OMS2_SECRET_KEY`

`OMS2_SECRET_KEY` — криптографический ключ Django OMS2, а не пароль PostgreSQL. Его изменение не требует изменения роли `oms2` в базе, но делает недействительными существующие Django-сессии, CSRF-токены и другие подписанные значения.

Сгенерировать новое значение и записать его в `.env.k8s.oms1`:

```powershell
$bytes = New-Object byte[] 64
[Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
$newOms2SecretKey = [Convert]::ToBase64String($bytes)
$lines = Get-Content -LiteralPath $envFile
if ($lines -match '^OMS2_SECRET_KEY=') {
    $lines = $lines -replace '^OMS2_SECRET_KEY=.*$', "OMS2_SECRET_KEY=$newOms2SecretKey"
} else {
    $lines += "OMS2_SECRET_KEY=$newOms2SecretKey"
}
$lines | Set-Content -Encoding utf8 -Path $envFile
```

Пересоздать `oms2-secret` по разделу 3.8. Перед этим повторно выполните блок чтения переменных из 3.8, иначе в текущей сессии останется старое значение `$oms2SecretKey`. Остальные секреты можно не трогать. Перезапустить OMS2:

```powershell
kubectl -n oms rollout restart deployment/oms2
kubectl -n oms rollout status deployment/oms2 --timeout=240s
```

После перезапуска проверить `GET http://ops.oms.test/oms2/health/ready` и повторно войти в OMS2. Не удалять PVC и не менять `OMS2_POSTGRES_PASSWORD` в рамках этой операции.

### 4.3. Сменить пароли PostgreSQL OMS1–OMS5

`POSTGRES_PASSWORD` (OMS1) и `OMS2_POSTGRES_PASSWORD`–`OMS5_POSTGRES_PASSWORD` применяются соответствующим PostgreSQL только при первой инициализации пустых папок `.runtime\omsN-postgres-data`. Если папка уже содержит данные, смена значения в Kubernetes Secret не меняет пароль существующего пользователя БД.

Порядок для каждого сервиса:

1. Заменить пароль в `.env.k8s.oms1`.
2. Выполнить `ALTER ROLE` в работающем PostgreSQL.
3. Обновить Kubernetes Secret. Для OMS2–OMS5 пересоздайте Secrets по разделу 3.8; перед этим повторно выполните блок чтения переменных из 3.8, иначе в текущей сессии останутся старые значения.
4. Перезапустить PostgreSQL, сервис и его workers.

Между `ALTER ROLE` и перезапуском сервис продолжает открывать новые соединения со старым паролем из env и получает отказ. В dev-кластере с одной репликой это окно равно времени выполнения шагов 3–4; запросы к сервису в этот момент могут вернуть `500` или `503`.

Если запись `.env.k8s.oms1` завершилась ошибкой `being used by another process`, файл держит редактор или другой процесс. Закройте его и повторите запись: иначе роль в базе уже получит новый пароль, а Secret будет пересоздан со старым значением, и сервис не подключится к БД. Признак — pod в `CrashLoopBackOff` или readiness `503` сразу после шага 4.

OMS1 хранит пароль в ключе `POSTGRES_PASSWORD` секрета `oms1-secret`:

```powershell
$newOms1PostgresPassword = "new-oms1-postgres-password"
(Get-Content -LiteralPath $envFile) -replace '^POSTGRES_PASSWORD=.*$', "POSTGRES_PASSWORD=$newOms1PostgresPassword" |
    Set-Content -Encoding utf8 -Path $envFile

$passwordSql = $newOms1PostgresPassword.Replace("'", "''")
kubectl -n oms exec deployment/oms1-postgres -- psql -U oms1 -d oms1 -c "ALTER ROLE oms1 PASSWORD '$passwordSql';"

$patch = @{ stringData = @{ POSTGRES_PASSWORD = $newOms1PostgresPassword } } | ConvertTo-Json -Compress
kubectl -n oms patch secret oms1-secret --type merge -p $patch

kubectl -n oms rollout restart deployment/oms1-postgres
kubectl -n oms rollout status deployment/oms1-postgres --timeout=180s
kubectl -n oms rollout restart deployment/oms1
kubectl -n oms rollout status deployment/oms1 --timeout=240s
```

Пример для OMS2; для OMS3–OMS5 замените `oms2` в `$service` и `$newPassword`:

```powershell
$service = "oms2"
$role = $service
$envKey = "$($service.ToUpper())_POSTGRES_PASSWORD"
$newPassword = "new-oms2-postgres-password"
$lines = Get-Content -LiteralPath $envFile
$lines = $lines -replace "^$envKey=.*$", "$envKey=$newPassword"
$lines | Set-Content -Encoding utf8 -Path $envFile

$password = Get-OmsEnvValue $envKey
$passwordSql = $password.Replace("'", "''")
kubectl -n oms exec "deployment/$service-postgres" -- psql -U $role -d $service -c "ALTER ROLE $role PASSWORD '$passwordSql';"
```

Перезапуск после пересоздания Secrets:

```powershell
# OMS2
kubectl -n oms rollout restart deployment/oms2-postgres deployment/oms2 deployment/oms2-operations-consumer deployment/oms2-outbox-worker

# OMS3
kubectl -n oms rollout restart deployment/oms3-postgres deployment/oms3 deployment/oms3-problem-event-worker deployment/oms3-problem-event-relay deployment/oms3-audit-relay

# OMS4
kubectl -n oms rollout restart deployment/oms4-postgres deployment/oms4 deployment/oms4-email-worker deployment/oms4-problem-event-worker deployment/oms4-problem-event-relay deployment/oms4-audit-relay

# OMS5
kubectl -n oms rollout restart deployment/oms5-postgres deployment/oms5
```

После изменения проверьте, что значение в `.env.k8s.oms1`, пароль роли в базе, ключ `POSTGRES_PASSWORD` в `oms1-secret` или `omsN-secret` и пароль в `DATABASE_URL` совпадают. Смена только Kubernetes Secret пароль уже инициализированной базы не меняет.

### 4.4. Сохранить и восстановить secrets

Если данные нужно сохранить, перед удалением сервисов или kind-кластера сохраните текущие значения `oms1-secret`–`oms5-secret` в `.env.k8s.oms1`:

```powershell
.\platform\scripts\save-k8s-secrets.ps1 -EnvFile "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
```

Скрипт читает перечисленные Secret, обновляет известные ключи в `.env.k8s.oms1`, сохраняет остальные строки файла и создаёт резервную копию `.env.k8s.oms1.bak.<timestamp>`. Устаревшую строку `JWT_SECRET_KEY` он удаляет; резервная копия сохраняет прежнее содержимое. Значения в консоль не выводятся. Если какой-то ключ отсутствует в Secret, скрипт сохраняет доступные ключи и завершается с кодом `1`, перечисляя отсутствующие имена.

Восстановление после пересоздания кластера выполняется разделом 3.8: он создаёт все Secret из сохранённого файла. Секреты OMS2–OMS5 должны существовать до применения соответствующих `postgres.yaml` и `deployment.yaml`; в порядке развёртывания раздел 3.8 идёт раньше 3.9.

Если `oms1-secret` был создан до перехода OMS1 на RS256 и не содержит `JWT_PRIVATE_KEY`, `save-k8s-secrets.ps1` сохранит остальные ключи, завершится с кодом `1` и перечислит отсутствующий ключ. Добавьте ключ скриптом `platform/scripts/ensure-oms1-jwt-key.ps1`, пересоздайте `oms1-secret` по разделу 3.8 и повторно запустите сохранение.

### 4.5. Добавить или сменить `OMS5_INTERNAL_SERVICE_SECRET`

`OMS5_INTERNAL_SERVICE_SECRET` защищает внутренние вызовы OMS3 → OMS5. Значение должно совпадать в `oms3-secret` и `oms5-secret`. Для нового кластера ключ создаётся в разделе 3.8. Для существующего кластера используйте скрипт:

```powershell
.\platform\scripts\ensure-oms5-internal-secret.ps1 -EnvFile "D:\ProjectsDocker\extrawork\.env.k8s.oms1"
```

Скрипт берёт значение из `.env.k8s.oms1`. Если ключа нет, значение пустое или содержит placeholder, скрипт генерирует 32 случайных байта, обновляет `.env.k8s.oms1` и создаёт backup файла. Затем он записывает одно и то же значение в `oms3-secret` и `oms5-secret`, перезапускает `deployment/oms3` и `deployment/oms5` и проверяет, что настройка видна в обоих pod.

Проверить план без изменений:

```powershell
.\platform\scripts\ensure-oms5-internal-secret.ps1 -DryRun
```

Сменить значение принудительно:

```powershell
.\platform\scripts\ensure-oms5-internal-secret.ps1 -Rotate
```

При смене значения OMS3 и OMS5 перезапускаются. На время rollout возможен короткий `401` на внутренних вызовах OMS3 → OMS5: старый pod OMS3 ещё использует прежний токен, а новый pod OMS5 уже ожидает новый. В dev-кластере с одной репликой это окно равно времени рестарта.

Проверка после выполнения:

```powershell
kubectl -n oms exec deploy/oms5 -- python -c "from app.settings import settings; print(len(settings.oms5_internal_service_secret or ''))"
kubectl -n oms exec deploy/oms3 -- python -c "from app.settings import settings; print(len(settings.oms5_internal_service_secret or ''))"
```

Оба значения должны быть больше `0`. После этого повторно запустите `platform/scripts/save-k8s-secrets.ps1`, чтобы сохранить полный набор ключей.

## 5. Полная очистка

### 5.1. Удалить Node-RED

Node-RED работает вне kind, поэтому `kind delete cluster` его не удаляет. Контейнер `mynodered` и volume `node_red_data` удаляются по `platform/docs/NODE_RED_KIND_SETUP.md`, раздел 13.

Удаление volume необратимо: вместе с ним пропадают flows, credentials и установленные модули. После очистки Node-RED создаётся заново по `platform/docs/NODE_RED_KIND_SETUP.md`, разделы 1–2.

### 5.2. Удалить namespace и кластер

Перед удалением кластера сохраните секреты по разделу 4.4, если они нужны после пересоздания.

Gateway API и Envoy Gateway отдельно удалять не нужно: они входят в kind и удаляются вместе с кластером. Если нужен демонтаж Gateway без удаления кластера, команды есть в `platform/docs/GATEWAY_API.md`, раздел «Удаление».

Удалить namespace приложения:

```powershell
kubectl delete namespace oms
```

Удалить весь kind-кластер:

```powershell
kind delete cluster --name oms-cluster
```

После удаления кластера нужно заново выполнить создание кластера, установку Envoy Gateway, загрузку образов и деплой. Быстрый порядок — в разделе 6.

### 5.3. Удалить данные

Kubernetes objects удаляются вместе с namespace и кластером. Данные в `.runtime` остаются на host. Их удаление необратимо:

```powershell
# Удаляет все БД OMS1–OMS5, отчёты OMS3, данные Kafka, OpenSearch и Prometheus.
Remove-Item -LiteralPath ".runtime" -Recurse -Force
```

Данные RabbitMQ и Mailhog находятся в PVC внутри kind node и удаляются вместе с кластером. Отдельно переносить их нужно только до `kind delete cluster`.

Локальные Docker images после удаления кластера остаются. При необходимости освободить диск удалите образы `oms1:latest`–`oms5:latest`, `oms-audit-consumer:latest` и инфраструктурные образы вручную.

## 6. Быстрый старт

Сценарий для случая, когда `.env.k8s.oms1` уже настроен, образы собраны, а `.runtime` нужно сохранить или начать с пустых баз. Это тот же порядок, что и в разделе 3, без повторного описания команд.

1. Запустить Docker Desktop и проверить `docker version`.
2. Если старый кластер ещё существует, сохранить секреты по разделу 4.4.
3. Если старый кластер ещё существует, удалить его по разделу 5.2.
4. Создать каталоги данных и кластер:

```powershell
cd D:\ProjectsDocker\extrawork
$dataDirs = @(
    ".runtime\oms1-postgres-data"
    ".runtime\oms2-postgres-data"
    ".runtime\oms3-postgres-data"
    ".runtime\oms4-postgres-data"
    ".runtime\oms5-postgres-data"
    ".runtime\oms3-reports-data"
    ".runtime\kafka-data"
    ".runtime\opensearch-data"
    ".runtime\prometheus-data"
)
foreach ($dir in $dataDirs) {
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
}
kind create cluster --config platform/k8s/kind-cluster.yaml
kubectl config use-context kind-oms-cluster
docker exec oms-cluster-control-plane sh -c "mount | grep /mnt/oms-data"
```

5. Загрузить образы в node по разделу 3.5. Пересобирать нужно только те сервисы, код которых изменился; остальные образы уже есть локально.
6. Установить Envoy Gateway по разделу 3.6.
7. Развернуть namespace и инфраструктуру по разделу 3.7.
8. Создать Secrets по разделу 3.8.
9. Развернуть OMS1–OMS5 по разделу 3.9. Если `.runtime` сохранена и БД уже инициализированы, шаг 3.9.1 пропустите: он сбросит пароль Django admin на `admin`.
10. Проверить hosts по разделу 3.11; записи сохраняются между пересозданиями кластера.
11. Развернуть PWA и применить Gateway по разделу 3.12.
12. Выполнить критерии завершения из раздела 3.13.
13. Запустить Node-RED по разделу 7.2.7 и при необходимости установить панель problem events.

Если `.runtime` была удалена, после запуска PostgreSQL создадутся пустые базы. Выполните шаг 3.9.1 и проверьте, что `ADMIN_INITIAL_PASSWORD` в файле соответствует паролю admin, который ожидается при получении токена.

## 7. Правила запуска и остановки kind и Docker

Если нужно перезагрузить Windows, выйти из Docker Desktop или выключить host PC, не закрывайте Docker Desktop сразу при работающем kind-кластере. Сначала остановите Node-RED, workloads и kind node container. Это снижает риск зависания Docker Desktop на `Quit` и даёт Postgres время корректно завершить работу.

### 7.1. Корректно остановить работу

Kubernetes objects сохраняются внутри kind node container. Данные OMS1–OMS5 Postgres, отчёты OMS3, Kafka, OpenSearch и Prometheus остаются на host в `.runtime`. PVC RabbitMQ и Mailhog остаются внутри kind node container и переживают остановку и запуск node, но не удаление кластера.

Перейти в каталог проекта и проверить состояние:

```powershell
cd D:\ProjectsDocker\extrawork
kubectl config use-context kind-oms-cluster
kubectl -n oms get pods
kubectl -n oms get pvc
```

Остановить прикладные сервисы, чтобы они перестали обращаться к Kafka и Postgres:

```powershell
$appDeployments = @("oms1", "oms2", "oms2-operations-consumer", "oms2-outbox-worker", "oms3", "oms4", "oms5")
foreach ($name in $appDeployments) {
    kubectl -n oms scale "deployment/$name" --replicas=0
}
```

`oms2-operations-consumer` и `oms2-outbox-worker` — это отдельные Deployment. Масштабировать нужно deployment, а не pod: удалённый pod deployment создаст заново.

Остановить workers, audit pipeline и инфраструктурные сервисы после приложений:

```powershell
$workerDeployments = @(
    "oms3-problem-event-worker"
    "oms3-problem-event-relay"
    "oms3-audit-relay"
    "oms4-email-worker"
    "oms4-problem-event-worker"
    "oms4-problem-event-relay"
    "oms4-audit-relay"
    "audit-consumer"
    "kafka-audit-lag-exporter"
    "opensearch-exporter"
    "opensearch-dashboards"
    "akhq"
    "rabbitmq"
    "mailhog"
    "prometheus"
    "kube-state-metrics"
)
foreach ($name in $workerDeployments) {
    kubectl -n oms scale "deployment/$name" --replicas=0
}

$dbDeployments = @("oms1-postgres", "oms2-postgres", "oms3-postgres", "oms4-postgres", "oms5-postgres")
foreach ($name in $dbDeployments) {
    kubectl -n oms scale "deployment/$name" --replicas=0
}
```

Kafka и OpenSearch — StatefulSet:

```powershell
kubectl -n oms scale statefulset/kafka statefulset/opensearch --replicas=0
```

`prometheus-node-exporter` — DaemonSet. Его нельзя остановить через `scale deployment`, поэтому удалите:

```powershell
kubectl -n oms delete daemonset prometheus-node-exporter
```

Без node-exporter Prometheus не получает метрики `node_cpu_seconds_total` и `node_memory_*`, поэтому после запуска его нужно применить заново по разделу 7.2.5.

Node-RED работает как отдельный Docker container вне kind и не управляется через `kubectl`:

```powershell
docker stop mynodered
docker ps -a --filter "name=mynodered"
```

Дождаться удаления pod-ов в namespace `oms`:

```powershell
kubectl -n oms get pods -w
```

Когда pod-ов в `oms` больше нет или все нужные pod-ы уже terminating/removed, остановить kind node container:

```powershell
docker stop oms-cluster-control-plane
docker ps -a --filter "name=oms-cluster-control-plane"
```

После этого можно делать `Quit` в Docker Desktop или перезагружать Windows.

### 7.2. Запустить после перезагрузки компьютера или Docker Desktop

#### 7.2.1. Проверить Docker и kind

```powershell
docker ps
kind get clusters
kubectl config current-context
kubectl get nodes
```

Ожидаемо: кластер `oms-cluster` и context `kind-oms-cluster`. Если context не выбран:

```powershell
kubectl config use-context kind-oms-cluster
```

Если `kind get clusters` не показывает `oms-cluster`, кластер удалён или Docker потерял контейнер kind node. Создайте кластер заново по разделу 6.

#### 7.2.2. Поднять существующий kind node container

```powershell
docker ps -a --filter "name=oms-cluster-control-plane"
```

Если контейнер существует и остановлен, запустить его:

```powershell
if (-not (docker ps --filter "name=oms-cluster-control-plane" --format "{{.Names}}")) { docker start oms-cluster-control-plane }
kubectl config use-context kind-oms-cluster
kubectl get nodes
```

Ожидаемо: node `oms-cluster-control-plane` в состоянии `Ready`.

#### 7.2.3. Проверить системные pod и metrics-server

```powershell
kubectl get pods -A
kubectl wait -n envoy-gateway-system --for=condition=Available deployment/envoy-gateway --timeout=180s
kubectl get nodes --no-headers | Where-Object { $_ -notmatch ' Ready ' } | ForEach-Object { throw "Kubernetes node is not Ready: $_" }
```

`metrics-server` сохраняется в кластере и после рестарта node container обычно не требует переустановки. Если `kubectl top nodes` не работает, проверьте deployment:

```powershell
kubectl -n kube-system rollout status deployment/metrics-server --timeout=180s
kubectl top nodes
```

Если deployment отсутствует, установите его заново командами из раздела 3.7: manifest `components.yaml` и обязательный patch args.

Обновление до новой версии выполняется в том же порядке: примените новый `components.yaml`, затем повторно примените patch args. `kubectl apply` возвращает args из манифеста и удаляет `--kubelet-insecure-tls`; без patch `kubectl top` в kind перестаёт работать. Чтобы закрепить конкретную версию, замените `latest` в URL на тег релиза.

```powershell
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl -n kube-system patch deployment metrics-server --type='strategic' -p='{"spec":{"template":{"spec":{"containers":[{"name":"metrics-server","args":["--cert-dir=/tmp","--secure-port=10250","--kubelet-preferred-address-types=InternalIP,Hostname","--kubelet-use-node-status-port","--kubelet-insecure-tls","--metric-resolution=15s"]}]}}}}'
kubectl -n kube-system rollout status deployment/metrics-server --timeout=180s
kubectl top nodes
```

Ожидаемо: rollout завершён, `kubectl top nodes` выводит строку с CPU и memory для node. Если получено `error: Metrics API not available`, проверьте args deployment и logs pod:

```powershell
kubectl -n kube-system get deployment metrics-server -o jsonpath='{.spec.template.spec.containers[0].args}'
kubectl -n kube-system logs deployment/metrics-server --tail=100
```

`metrics-server` отвечает за `kubectl top` и live-потребление pod/node. Графики Cluster CPU/Memory в Freelens строятся по Prometheus.

#### 7.2.4. Вернуть workloads

```powershell
kubectl -n oms scale deployment --all --replicas=1
kubectl -n oms wait --for=condition=available deployment --all --timeout=300s

kubectl -n oms scale statefulset/kafka statefulset/opensearch --replicas=1
kubectl -n oms rollout status statefulset/kafka --timeout=300s
kubectl -n oms rollout status statefulset/opensearch --timeout=300s
```

`kubectl scale deployment --all` включает все PostgreSQL, OMS-сервисы, workers и инфраструктурные Deployment. Kafka и OpenSearch — StatefulSet, поэтому поднимаются отдельно.

#### 7.2.5. Восстановить Prometheus и node-exporter

`prometheus-node-exporter` был удалён при остановке. Применить manifest и дождаться rollout:

```powershell
kubectl apply -f platform/k8s/prometheus.yaml
kubectl -n oms rollout status deployment/prometheus --timeout=180s
kubectl -n oms rollout status deployment/kube-state-metrics --timeout=180s
kubectl -n oms rollout status daemonset/prometheus-node-exporter --timeout=180s
```

Проверить, что DaemonSet создал pod, а service получил endpoint:

```powershell
kubectl -n oms get ds prometheus-node-exporter
kubectl -n oms get endpointslice -l kubernetes.io/service-name=prometheus-node-exporter
```

Ожидаемо: `DESIRED` и `READY` равны `1`, в `ENDPOINTS` указан адрес вида `<pod-ip>:9100`, а не `<none>`.

Проверить, что Prometheus получает метрики узла:

```powershell
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/-/ready"
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=count(node_memory_MemTotal_bytes)"
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=count(node_cpu_seconds_total)"
```

Ожидаемо: readiness возвращает `Prometheus Server is Ready.`, `count(node_memory_MemTotal_bytes)` возвращает `1`, `count(node_cpu_seconds_total)` возвращает непустой result. В Freelens графики Cluster CPU/Memory заполняются в течение 1–2 минут.

#### 7.2.6. Проверить Gateway, PWA и health

```powershell
kubectl -n envoy-gateway-system get pods
kubectl -n oms get deployment/pwa
kubectl -n oms get gateway,httproute
curl.exe -i --resolve pwa.oms.test:443:127.0.0.1 https://pwa.oms.test/healthz
```

Ожидаемо: `oms-gateway` имеет `PROGRAMMED=True`, все девять HTTPRoute приняты, Deployment `pwa` готов и отвечает `200` на `/healthz`. Health, liveness и readiness OMS1–OMS5 проверяются по `platform/docs/K8S_OPERATIONS.md`, раздел 4.1. Состав pod-ов должен совпадать с разделами 3.9 и 3.12.

#### 7.2.7. Запустить Node-RED

Node-RED работает вне kind как отдельный Docker container `mynodered`:

```powershell
docker start mynodered
docker ps --filter "name=mynodered"
curl.exe -s -o NUL -w "%{http_code}`n" http://localhost:1880
```

Ожидаемо: container в состоянии `Up ... (healthy)`, HTTP `200`.

Если контейнера нет (после чистого развёртывания или удаления), создайте его по `platform/docs/NODE_RED_KIND_SETUP.md`, разделы 1–2.

Если после полного удаления и пересоздания кластера `docker start` завершается ошибкой `network kind not found`, подключите контейнер к новой сети и запустите снова:

```powershell
docker network connect kind mynodered
docker start mynodered
```

`docker network connect` для уже подключённого контейнера возвращает ошибку `already exists`; это нормально.

### 7.3. Если Docker Desktop уже завис на quit

Если Docker Desktop завис и Docker CLI возвращает `500 Internal Server Error` для `dockerDesktopLinuxEngine`, backend находится в полузавершённом состоянии. В отдельном PowerShell выполните:

```powershell
wsl --shutdown
```

Если окно Docker Desktop всё ещё не закрывается, завершите процессы через Task Manager:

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

Если кластер после этого не поднимается, сохраните секреты по разделу 4.4, затем пересоздайте кластер по разделу 6. Не удаляйте `.runtime`, если нужно сохранить базы данных и файлы отчётов.
