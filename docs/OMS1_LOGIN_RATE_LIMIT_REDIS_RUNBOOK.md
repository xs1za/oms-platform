# Redis для username rate limit OMS1: runbook

## Назначение

Redis `oms1-login-rate-limit-redis` хранит краткоживущие счётчики неудачного входа OMS1 по username. Он доступен только внутри namespace `oms`; публичный Service не создаётся. Клиент OMS1 обязан назначать TTL каждому ключу по политике OMS1-BACK-0007. Redis запускается с `maxmemory 384mb` и `maxmemory-policy noeviction`.

## Адрес и Secret

- Service DNS: `oms1-login-rate-limit-redis.oms.svc.cluster.local`.
- TCP port: `6379`.
- Secret: `oms1-login-rate-limit-redis`, key `REDIS_PASSWORD`.
- Metrics Service: `oms1-login-rate-limit-redis-metrics.oms.svc.cluster.local:9121/metrics`.
- OMS1 pod selector для NetworkPolicy: `app=oms1`.

OMS1-BACK-0007 подключает `REDIS_PASSWORD` из service Secret и адрес из собственной ConfigMap. Не копировать пароль в ConfigMap, platform manifests, shell arguments в постоянной истории или runbook.

Пароль не передаётся аргументом `redis-server --requirepass`: Kubernetes не раскрывает Secret в pod spec, но значение в process arguments видно внутри контейнера. Startup script контейнера `redis` читает `REDIS_PASSWORD` из env (Secret `secretKeyRef`), создаёт `/tmp/redis.conf` с `umask 077` и `requirepass`, затем запускает `redis-server /tmp/redis.conf`. В `args` и командной строке процесса остаётся только путь к конфигу; exporter и probes получают пароль из env, `redis-cli` — через `REDISCLI_AUTH`. Временный конфиг живёт до рестарта контейнера.

Manifest `platform/k8s/redis-login-rate-limit.yaml` одинаков для kind, staging и production; в каждой среде создаётся собственный Secret `oms1-login-rate-limit-redis`. Базовые параметры: `maxmemory 384mb`, `maxmemory-policy noeviction`, limit контейнера `512Mi`, `requests.memory 128Mi`. Если для среды согласовано другое значение памяти, меняйте согласованно `maxmemory` и `resources.limits.memory`, не меняя политику eviction.

## Создание и обновление credentials

В kind значение берётся из локального файла `.env.k8s.oms1` по процедуре `platform/docs/K8S_FULL_SETUP.md`, разделы 3.2 и 3.8. Файл находится в `.gitignore`. После создания/обновления Secret применить workload:

```powershell
kubectl -n oms create secret generic oms1-login-rate-limit-redis `
  --from-literal=REDIS_PASSWORD="$redisRateLimitPassword" `
  --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f platform/k8s/redis-login-rate-limit.yaml
kubectl -n oms rollout status deployment/oms1-login-rate-limit-redis --timeout=180s
```

В staging и production создать Secret через утверждённый secret-management процесс окружения. Значение `REDIS_PASSWORD` для Redis workload и OMS1 client Secret должно совпадать. Изменение пароля требует согласованного rollout Redis и OMS1; при несовпадении OMS1 fail-closed отвечает `503`.

## Проверка готовности и доступа

```powershell
kubectl -n oms get deployment,service,networkpolicy -l app=oms1-login-rate-limit-redis
kubectl -n oms get endpoints oms1-login-rate-limit-redis
kubectl -n oms logs deployment/oms1-login-rate-limit-redis -c redis --tail=100
kubectl -n oms port-forward service/oms1-login-rate-limit-redis-metrics 19121:9121
Invoke-WebRequest http://127.0.0.1:19121/metrics
```

Readiness проверяет Redis `PING` с использованием password из Secret. Metrics endpoint доступен только pod’у Prometheus через NetworkPolicy. Redis port доступен только pod’ам OMS1. Компоненты другого namespace не добавляются в allowlist.

Дополнительная проверка параметров без вывода пароля:

```powershell
kubectl -n oms get deployment oms1-login-rate-limit-redis -o yaml |
  Select-String -Pattern 'requirepass|REDIS_PASSWORD|secretKeyRef'
kubectl -n oms exec deployment/oms1-login-rate-limit-redis -c redis -- sh -ec 'REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli CONFIG GET maxmemory maxmemory-policy'
```

В rendered Deployment не должно быть открытого значения пароля: только `valueFrom.secretKeyRef` и shell-скрипт с переменной `REDIS_PASSWORD`. В выводе `CONFIG GET` ожидаются `maxmemory 402653184` (384 МиБ) и `maxmemory-policy noeviction`. Не выполняйте `CONFIG GET requirepass` и не печатайте env pod-а.

В kind встроенный kindnet не исполняет Kubernetes NetworkPolicy. Для runtime-проверки блокировки нужен CNI с поддержкой NetworkPolicy, например Calico или Cilium. Это не отменяет проверку NetworkPolicy resource и фактической сетевой политики staging/production.

## Алерты и действия

Prometheus scrape выполняется с metrics Service. Rules в `platform/k8s/prometheus.yaml` создают alerts:

| Alert | Сигнал | Действие |
| --- | --- | --- |
| `Oms1LoginRateLimitRedisUnavailable` | Exporter не найден Prometheus (`absent(up)`) или `up == 0` не менее минуты | Проверить Service/endpoints, pod, Secret reference, события и сетевую политику. OMS1 login остаётся fail-closed и возвращает `503`; Gateway IP limit продолжает работать. |
| `Oms1LoginRateLimitRedisMemoryHigh` | Использование `maxmemory` выше 80% пять минут | Проверить динамику key count и TTL, нагрузку и ошибки OMS1. Увеличивать memory только после согласования resource limits окружения. |
| `Oms1LoginRateLimitRedisWriteRejected` | Redis OOM или rejected command | Проверить `maxmemory`, eviction policy, memory usage и OMS1 ошибки. Не переключать на eviction policy, которая удаляет активные counters. |
| `Oms1LoginRateLimitRedisEvictions` | `evicted_keys` вырос | Проверить фактическую `maxmemory-policy`. Ожидаемое значение `noeviction`; alert требует расследования. |

Порог на 80% — раннее предупреждение. Критический сигнал write rejection означает, что username rate limit не может обновить состояние; не переключать OMS1 в fail-open.

## Перезапуск, потеря pod и восстановление

Deployment одинарный, без HA и persistence. Данные счётчиков хранятся в памяти; при удалении или потере pod счётчики теряются. Во время недоступности OMS1 должен отвечать `503` по fail-closed политике. После восстановления Redis проверьте readiness, exporter scrape и отсутствие новых Redis alerts, затем проверьте OMS1 login путь.

RDB snapshot и AOF отключены намеренно: Redis не является system of record; TTL-политика и поведение при отказе задаются OMS1-BACK-0007. Backup/restore набора временных rate-limit keys не выполняется. Потеря счётчиков при pod loss является ограничением текущей single-replica deployment; не заявлять HA или сохранение counters между рестартами.

## Повторное применение manifests

```powershell
kubectl apply -f platform/k8s/redis-login-rate-limit.yaml
kubectl apply -f platform/k8s/prometheus.yaml
kubectl -n oms rollout status deployment/oms1-login-rate-limit-redis --timeout=180s
```

`kubectl apply` не удаляет Secret. При изменении конфигурации Secret перевыпустить credentials через secret-management процесс и согласовать rollout OMS1.
