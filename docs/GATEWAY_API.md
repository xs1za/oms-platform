# Gateway API

## Назначение

Gateway API — стандартный механизм маршрутизации входящего трафика в Kubernetes. В проекте используется Envoy Gateway: он поддерживает фильтр `URLRewrite` и CORS через `SecurityPolicy`.

## Файлы

| Файл                                            | Назначение                                               |
| ----------------------------------------------- | -------------------------------------------------------- |
| `platform/k8s/gateway/gateway.yaml`             | `GatewayClass`, `EnvoyProxy` (NodePort 30080), `Gateway` |
| `platform/k8s/gateway/httproutes.yaml`          | 5 `HTTPRoute`: OMS, Prometheus, AKHQ, RabbitMQ, MailHog  |
| `platform/k8s/gateway/securitypolicy-cors.yaml` | CORS для API                                             |

В `platform/k8s/kind-cluster.yaml` настроены `extraPortMappings`: хост-порты 80/443 ведут на NodePort 30080/30443. Это требование Envoy Gateway: kind не выдает адрес для сервисов типа `LoadBalancer`.

## Порядок

### 0. kubectl не ниже 1.36

Сервер будет 1.37.0, допустимое расхождение — один минор.

```powershell
choco upgrade kubernetes-cli
kubectl version --client
```

### 1. Кластер

Конфиг уже изменен, поэтому кластер создается сразу с нужными портами.

```powershell
cd D:\ProjectsDocker\extrawork
kind create cluster --config platform/k8s/kind-cluster.yaml
kubectl get nodes
```

### 2. Envoy Gateway

`install.yaml` содержит и CRD Gateway API, и CRD Envoy Gateway, и сам контроллер.

```powershell
kubectl apply --server-side -f https://github.com/envoyproxy/gateway/releases/download/latest/install.yaml
kubectl wait -n envoy-gateway-system --for=condition=Available deployment/envoy-gateway --timeout=300s
```

### 3. Gateway и маршруты

Пространство `oms` должно существовать раньше маршрутов.

```powershell
kubectl apply -f platform/k8s/namespace.yaml
kubectl apply -f platform/k8s/gateway/
kubectl wait -n oms --for=condition=Programmed gateway/oms-gateway --timeout=300s
```

### 4. Проверка

```powershell
kubectl get gatewayclass eg
kubectl get gateway,httproute -n oms
kubectl get svc -n envoy-gateway-system
```

Ожидаемо: `GatewayClass eg` — `Accepted: True`, `Gateway oms-gateway` — `Programmed: True`, все `HTTPRoute` — `Accepted: True`. Сервис Envoy должен иметь тип `NodePort` и порт `30080`.

Трафик:

```powershell
curl.exe -i -H "Host: oms.local" http://localhost/health
curl.exe -i -H "Host: oms.local" http://localhost/v1/people
curl.exe -i -H "Host: oms.local" http://localhost/oms1/health
curl.exe -i -H "Host: prometheus.oms.local" http://localhost/
curl.exe -i -H "Host: kafka.oms.local" http://localhost/
curl.exe -i -H "Host: rabbitmq.oms.local" http://localhost/
curl.exe -i -H "Host: mailhog.oms.local" http://localhost/
```

Публичный API `/v1/...` уходит в сервис без изменения пути. Операционный `/oms1/health` отрезает префикс и приходит в под как `/health`. Ответ с заголовком `x-envoy-*` подтверждает, что запрос прошел через Gateway.

CORS:

```powershell
curl.exe -i -X OPTIONS -H "Host: oms.local" -H "Origin: http://localhost:8088" `
  -H "Access-Control-Request-Method: POST" http://localhost/oms1/health
```

Ожидаемо: `access-control-allow-origin: http://localhost:8088`, `access-control-allow-credentials: true`.

## Особенности

1. **Routing.** Публичный API `/v1/...` маршрутизируется по доменным префиксам без `URLRewrite`: `/v1/people` уходит в OMS2 как `/v1/people`. `URLRewrite` с `ReplacePrefixMatch: /health` используется только для операционных `/omsN/health`; для `/oms2/admin` префикс заменяется на `/admin`.
2. **CORS.** В спецификации Gateway API фильтра CORS нет, поэтому используется `SecurityPolicy` — ресурс Envoy Gateway. При смене реализации его придется переписать под аналогичный CRD нового контроллера. `HTTPRoute` и `Gateway` при этом не меняются.
3. **PathType.** Используется `PathPrefix` с поэлементным сравнением: `/v1/people` больше не совпадет с `/v1/peoplefoo`.

## Если что-то не поднялось

```powershell
kubectl -n envoy-gateway-system logs deploy/envoy-gateway --tail=100
kubectl describe gateway oms-gateway -n oms
kubectl describe httproute oms-web -n oms
kubectl get securitypolicy -n oms
```

Частые причины: `Gateway` в состоянии `Waiting for controller` — нет `GatewayClass`; `HTTPRoute` не `Accepted` — маршрут создан в другом namespace, чем `Gateway` (`allowedRoutes.namespaces.from: Same`); сервис Envoy остался `LoadBalancer` — не применен `EnvoyProxy` или `Gateway` не ссылается на него в `infrastructure.parametersRef`.

## Удаление

Удалить `Gateway`, `HTTPRoute`, `SecurityPolicy`, `EnvoyProxy` и `GatewayClass`:

```powershell
kubectl delete -f platform/k8s/gateway/ --ignore-not-found
```

Удалить контроллер Envoy Gateway, его CRD и namespace:

```powershell
kubectl delete -f https://github.com/envoyproxy/gateway/releases/download/latest/install.yaml --ignore-not-found
kubectl delete namespace envoy-gateway-system --ignore-not-found
```

Проверить, что объектов не осталось:

```powershell
kubectl get gatewayclass
kubectl -n envoy-gateway-system get pods
```

После удаления установить Gateway API заново по разделу «Порядок».
