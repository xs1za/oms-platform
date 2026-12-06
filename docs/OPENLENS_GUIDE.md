# OpenLens / Freelens guide for kind cluster

Документ описывает установку и использование OpenLens/Freelens для локального Kubernetes kind-кластера `oms-cluster`.

## Что использовать

OpenLens как проект больше не развивается активно. На практике для той же задачи можно использовать:

- `OpenLens` - классический open-source Lens build.
- `Freelens` - актуальный community fork, совместимый с kubeconfig и kind.
- `Lens Desktop` - коммерческий Lens с UI и расширениями.

Для локальной разработки с kind достаточно `OpenLens` или `Freelens`.

## Установка через Chocolatey

Откройте PowerShell от имени администратора.

Проверить Chocolatey:

```powershell
choco --version
```

Установить OpenLens:

```powershell
choco install openlens -y
```

Если пакет `openlens` тянет `freelens`, это нормально: в Chocolatey пакет может использовать community fork как dependency.

Проверить установку:

```powershell
choco list --localonly | findstr /i "openlens freelens lens"
```

Если установка падает с ошибкой lock-файла вида:

```text
Unable to obtain lock file access on C:\ProgramData\chocolatey\lib\...
```

убедитесь, что PowerShell запущен от имени администратора, закройте другие процессы `choco`/`nuget`, затем повторите установку.

Проверить процессы:

```powershell
Get-CimInstance Win32_Process |
  Where-Object { $_.Name -match 'choco|nuget' -or $_.CommandLine -match 'choco|nuget' } |
  Select-Object ProcessId,Name,CommandLine
```

## Установка без Chocolatey

Если Chocolatey недоступен или нет прав администратора:

1. Откройте страницу релизов OpenLens/Freelens в браузере.
2. Скачайте Windows installer или portable build.
3. Установите приложение в user profile, если installer поддерживает per-user installation.
4. Запустите приложение из Start Menu или из папки установки.

## Подготовить kind cluster

Перед запуском OpenLens/Freelens проверьте, что kind-кластер существует и выбран правильный context:

```powershell
kubectl config get-contexts
kubectl config use-context kind-oms-cluster
kubectl get nodes
kubectl -n oms get pods
```

Ожидаемый context:

```text
kind-oms-cluster
```

Kubeconfig обычно находится здесь:

```text
%USERPROFILE%\.kube\config
```

## Подключение к кластеру в OpenLens/Freelens

1. Запустите OpenLens/Freelens.
2. Откройте раздел `Catalog` или `Clusters`.
3. Нажмите `Add Cluster` или `Browse Kubeconfig`.
4. Выберите kubeconfig:

```text
C:\Users\<user>\.kube\config
```

5. Выберите context:

```text
kind-oms-cluster
```

6. Откройте cluster dashboard.

## Подключение метрик Prometheus

Метрики кластера для OpenLens/Freelens собирает Prometheus из manifest `platform/k8s/prometheus.yaml`. В том же manifest разворачивается `kube-state-metrics`, который отдает состояние pod-ов, deployments и namespace-ов.

Применить manifest:

```powershell
kubectl apply -f platform/k8s/prometheus.yaml
```

Проверить готовность:

```powershell
kubectl -n oms rollout status deployment/prometheus
kubectl -n oms rollout status deployment/kube-state-metrics
kubectl -n oms get svc prometheus prometheus-server kube-state-metrics prometheus-node-exporter
```

Проверить targets Prometheus через Gateway:

```text
http://prometheus.oms.local/targets
```

В настройках кластера OpenLens/Freelens для Prometheus укажите:

```text
PROMETHEUS: Helm
PROMETHEUS SERVICE ADDRESS: oms/prometheus-server:80
CUSTOM PATH PREFIX: пусто
PROMETHEUS HTTPS REQUESTS: выключено
PROMETHEUS REQUEST METHOD: GET
```

Если UI запрашивает URL, используйте service DNS внутри кластера:

```text
http://prometheus-server.oms.svc.cluster.local:80
```

Проверить доступность Prometheus через Kubernetes API proxy:

```powershell
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/-/ready"
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=up"
```

Проверить наличие метрик, которые использует Freelens:

```powershell
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=node_cpu_seconds_total"
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=container_cpu_usage_seconds_total%7Bpod_name%21%3D%22%22%2Ccontainer_name%21%3D%22%22%7D"
kubectl get --raw "/api/v1/namespaces/oms/services/prometheus-server/proxy/api/v1/query?query=container_memory_working_set_bytes%7Bpod_name%21%3D%22%22%2Ccontainer_name%21%3D%22%22%7D"
```

После сохранения настроек в dashboard кластера должны отображаться метрики CPU, memory и состояние workloads. Если метрики не появились сразу, обновите cluster dashboard или перезапустите OpenLens/Freelens.

## Что смотреть в UI

### Nodes

Проверьте node:

```text
oms-cluster-control-plane
```

Node должен быть `Ready`.

### Namespaces

Основные namespaces:

- `oms`
- `envoy-gateway-system`
- `kube-system`

### Workloads

В namespace `oms` проверьте deployments:

- `kafka`
- `akhq`
- `rabbitmq`
- `mailhog`
- `oms1`
- `oms2`
- `oms2-postgres`
- `oms3`
- `oms4`
- `oms4-email-worker`
- `oms5`

Все должны быть `Ready`.

### Pods

Проверьте pods в namespace `oms`:

- status `Running`;
- restarts не растут;
- readiness/liveness probes успешны.

### Services

Проверьте services:

- `kafka`
- `akhq`
- `oms1`
- `oms2`
- `oms2-postgres`
- `oms3`
- `oms4`
- `oms5`
- `prometheus`
- `kube-state-metrics`

### Metrics

Проверьте, что в dashboard кластера отображаются:

- CPU usage;
- memory usage;
- pod status;
- deployment availability.

### Gateway API

Проверьте `Gateway` и `HTTPRoute`:

```text
oms-gateway
oms-api
oms-api-anonymous
oms-ops
oms-ops-health
prometheus
kafka-ui
rabbitmq
mailhog
```

Host:

```text
api.oms.test
ops.oms.test
prometheus.oms.local
kafka.oms.local
rabbitmq.oms.local
mailhog.oms.local
```

Routes:

- `http://api.oms.test/health` - health OMS1
- `http://api.oms.test/v1/...` - public API
- `http://ops.oms.test/oms1/health` ... `http://ops.oms.test/oms5/health` - health OMS1-OMS5
- `http://ops.oms.test/v1/...` - ops API
- `http://prometheus.oms.local` - Prometheus UI
- `http://kafka.oms.local` - AKHQ для Kafka
- `http://rabbitmq.oms.local` - RabbitMQ Management UI

### Persistent volumes

Проверьте OMS2 Postgres storage:

- PVC: `oms2-postgres-data`
- PV: `oms2-postgres-data-pv`
- Status: `Bound`

Физические данные на host:

```text
D:\ProjectsDocker\extrawork\.runtime\oms2-postgres-data
```

## Частые действия в UI

### Посмотреть logs

1. Namespace `oms`.
2. Workloads или Pods.
3. Выберите pod.
4. Откройте tab `Logs`.

CLI-аналог:

```powershell
kubectl -n oms logs deployment/oms1 --tail=100
```

### Exec в pod

1. Namespace `oms`.
2. Выберите pod.
3. Нажмите `Shell` или `Exec`.

CLI-аналог:

```powershell
kubectl -n oms exec -it deployment/oms3 -- /bin/sh
```

### Перезапустить deployment

В UI можно удалить pod, Kubernetes создаст новый. Безопаснее через CLI:

```powershell
kubectl -n oms rollout restart deployment/oms3
kubectl -n oms rollout status deployment/oms3
```

### Port forward

В UI можно открыть port-forward у service/pod, если build поддерживает эту функцию.

CLI-аналог:

```powershell
kubectl -n oms port-forward service/oms1 8001:80
```

После этого встроенный Swagger OMS1 доступен по адресу:

```text
http://localhost:8001/docs
```

## Проверка снаружи после изменений

```powershell
curl http://api.oms.test/health
curl http://ops.oms.test/oms1/health
curl http://ops.oms.test/oms2/health/
curl http://ops.oms.test/oms3/health/ready
curl http://ops.oms.test/oms4/health/ready
curl http://ops.oms.test/oms5/health/ready
curl http://prometheus.oms.local/-/ready
curl http://kafka.oms.local
curl http://rabbitmq.oms.local
```

## Важное ограничение

OpenLens/Freelens использует ваш текущий kubeconfig. Если кластер был пересоздан, перезапустите приложение или обновите cluster connection, чтобы UI перечитал kubeconfig.
