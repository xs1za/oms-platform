# Gateway API

## Назначение

Gateway API — стандартный механизм маршрутизации входящего трафика в Kubernetes. В проекте используется Envoy Gateway: он поддерживает фильтр `URLRewrite`, CORS и JWT authentication через `SecurityPolicy`.

## Файлы

| Файл                                            | Назначение                                               |
| ----------------------------------------------- | -------------------------------------------------------- |
| `platform/k8s/gateway/gateway.yaml`             | `GatewayClass`, `EnvoyProxy` (NodePort 30080), `Gateway` |
| `platform/k8s/gateway/httproutes.yaml`          | API/Ops `HTTPRoute` и инфраструктурные UI                |
| `platform/k8s/gateway/securitypolicy-cors.yaml` | CORS для public anonymous и ops routes                   |
| `platform/k8s/gateway/securitypolicy-jwt.yaml`  | JWT и CORS для защищённых public routes                  |
| `platform/scripts/ensure_kind_gateway_tls.ps1`   | Выпуск и установка kind TLS Secret через `mkcert`         |

В `platform/k8s/kind-cluster.yaml` настроены `extraPortMappings`: хост-порты 80/443 ведут на NodePort 30080/30443 и слушают только `127.0.0.1`. Это требование Envoy Gateway: kind не выдает адрес для сервисов типа `LoadBalancer`.

Публичный API использует host `api.oms.test`. Операторский API и `/omsN/health` используют `ops.oms.test`. JWT policy применяется только к protected API route и проверяет подпись по внутреннему JWKS OMS1. Login и shift-offer capability routes остаются anonymous.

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
./platform/scripts/ensure_kind_gateway_tls.ps1
kubectl apply -f platform/k8s/gateway/
kubectl wait -n oms --for=condition=Programmed gateway/oms-gateway --timeout=300s
```

Скрипт устанавливает локальный CA `mkcert`, выпускает сертификат для `*.oms.test` и `oms.test`, создаёт/обновляет Secret `oms/oms-gateway-tls`, затем удаляет временные PEM-файлы. Команда требует `mkcert`, `kubectl` и доступ к целевому kind cluster. До запуска проверьте `kubectl config current-context`; сертификат доверяется только машине, где установлен CA.

`Gateway oms-gateway` имеет HTTP listener на 80 и HTTPS listener на 443. HTTPS listener использует Secret `oms-gateway-tls`; в kind порт 443 проброшен на NodePort 30443. HTTP listener сохраняется без redirect для legacy API-клиентов. HTTPRoute `performer-pwa` прикреплён только к HTTPS listener.

### 4. Проверка

```powershell
kubectl get gatewayclass eg
kubectl get gateway,httproute -n oms
kubectl get svc -n envoy-gateway-system
```

Ожидаемо: `GatewayClass eg` — `Accepted: True`, `Gateway oms-gateway` — `Programmed: True`, все `HTTPRoute` — `Accepted: True`. Сервис Envoy должен иметь тип `NodePort` и порт `30080`.

Условие `Accepted` у `HTTPRoute` не выводится в таблицу `kubectl get`; проверяйте его через `kubectl describe httproute -n oms <name>`, например:

```
kubectl describe httproute -n oms oms-api-anonymous
```

или

```
kubectl describe -n oms httproute.gateway.networking.k8s.io/oms-api-anonymous
```

Трафик:

```powershell
curl.exe -i -H "Host: api.oms.test" http://localhost/health
curl.exe -i --resolve pwa.oms.test:443:127.0.0.1 https://pwa.oms.test/healthz
curl.exe -i -H "Host: api.oms.test" http://localhost/v1/people
curl.exe -i -H "Host: ops.oms.test" http://localhost/oms1/health
curl.exe -i -H "Host: prometheus.oms.local" http://localhost/
curl.exe -i -H "Host: kafka.oms.local" http://localhost/
curl.exe -i -H "Host: rabbitmq.oms.local" http://localhost/
curl.exe -i -H "Host: mailhog.oms.local" http://localhost/
```

Ожидаемые ответы:

| Запрос                     | Ответ                                                   |
| -------------------------- | ------------------------------------------------------- |
| `api.oms.test/health`      | `200`, `{"status":"ok","service":"OMS1"}`               |
| `https://pwa.oms.test/healthz` | `200` от PWA Service через TLS listener с доверенным сертификатом `mkcert` |
| `api.oms.test/v1/people`   | `401`, `Jwt is missing` — маршрут защищён JWT-политикой |
| `ops.oms.test/oms1/health` | `200`, `{"status":"ok","service":"OMS1"}`               |
| `prometheus.oms.local/`    | `302`, `location: /graph`                               |
| `kafka.oms.local/`         | `307`, `location: /ui`                                  |
| `rabbitmq.oms.local/`      | `200`, HTML `RabbitMQ Management`                       |
| `mailhog.oms.local/`       | `200`, HTML `MailHog`                                   |

Gateway переписывает публичный prefix во внутренний backend prefix. Операционный `/oms1/health` доступен только на `ops.oms.test` и приходит в под как `/health`.

Заголовки `x-envoy-*` не гарантируются: на текущем стенде Envoy их не возвращает. Отсутствие этих заголовков не означает, что запрос не прошёл через Gateway. Маршрут проверяйте по коду, телу и заголовку `server` от ожидаемого backend.

CORS:

```powershell
curl.exe -i -X OPTIONS -H "Host: api.oms.test" -H "Origin: http://localhost:8088" `
  -H "Access-Control-Request-Method: POST" http://localhost/health
```

Ожидаемо: `access-control-allow-origin: http://localhost:8088`, `access-control-allow-credentials: true`.

## CORS и Swagger UI

`SecurityPolicy oms-web-cors` включает CORS для двух `HTTPRoute`:

| `targetRef`         | Hostname       | Маршруты                                                                                          |
| ------------------- | -------------- | ------------------------------------------------------------------------------------------------- |
| `oms-api-anonymous` | `api.oms.test` | `/v1/auth/token`, `/v1/auth/registration`, `/v1/auth/refresh`, `/v1/auth/password-reset`, `/v1/offer-links`, `/v1/webhooks/telegram`, `/v1/shift-offers`, `/health` |
| `oms-ops`           | `ops.oms.test` | операторские `/v1/...`, включая `/v1/notification-settings`, и `/health`                          |
| `performer-pwa`     | `pwa.oms.test` | SPA на HTTPS listener, backend `pwa:80`; CSP/HSTS/X-Content-Type-Options задаются Gateway |

`allowOrigins` перечисляет origin явно. Wildcard `*` несовместим с `allowCredentials: true`, поэтому каждый адрес страницы указан отдельно:

| Origin                     | UI     | Адрес страницы              |
| -------------------------- | ------ | --------------------------- |
| `http://localhost:8088`    | public | `http://localhost:8088/`    |
| `http://127.0.0.1:8088`    | public | `http://127.0.0.1:8088/`    |
| `http://ops.oms.test:8088` | public | `http://ops.oms.test:8088/` |
| `http://localhost:8089`    | ops    | `http://localhost:8089/`    |
| `http://127.0.0.1:8089`    | ops    | `http://127.0.0.1:8089/`    |
| `http://api.oms.test:8089` | ops    | `http://api.oms.test:8089/` |
| `http://localhost:8090`    | PWA исполнителя | `http://localhost:8090/` |
| `http://127.0.0.1:8090`    | PWA исполнителя | `http://127.0.0.1:8090/` |
| `https://pwa.oms.test`     | PWA исполнителя | `https://pwa.oms.test/` |
| `https://pwa.stg.oms.it-spectr.com` | PWA исполнителя | `https://pwa.stg.oms.it-spectr.com/` |
| `https://pwa.oms.it-spectr.com` | PWA исполнителя | `https://pwa.oms.it-spectr.com/` |

Origin — это схема, host и порт страницы, а не адрес API. Public UI на порту 8088 вызывает `http://api.oms.test`, ops UI на порту 8089 вызывает `http://ops.oms.test`. Адреса `http://api.oms.test:8088` и `http://ops.oms.test:8089` в `allowOrigins` не входят; nginx отдаёт для них `404` уже на странице UI, поэтому запрос с таким origin не возникает.

Защищённые маршруты `oms-api` используют отдельную CORS-конфигурацию в `securitypolicy-jwt.yaml`. Там разрешены legacy origins, локальная PWA на `http://localhost:8090` и `http://127.0.0.1:8090`, а также HTTPS PWA origins kind, staging и production. `exposeHeaders` открывает браузеру `X-Next-Cursor`, `Location` и OMS1 username-limit `Retry-After`. Gateway-generated `429` не обещает браузерно-читаемый `Retry-After`.

CORS не защищает ресурсы. Это правило браузера: сервер сообщает, каким страницам разрешено читать ответ. `curl` заголовки CORS игнорирует, поэтому проверка через `curl` показывает только конфигурацию, а не права доступа. На защищённом `oms-api` доступ ограничивает JWT-политика; `oms-api-anonymous` JWT не проверяет. `oms-ops` не проверяет JWT на Gateway, но сервисы OMS3 и OMS4 в режиме `OPS_AUTH_MODE=oms1_jwt` проверяют Bearer по JWKS OMS1.

HTTP-заголовки, которые Swagger UI может отправить в запросе, должны быть в `allowHeaders`: `Authorization`, `Content-Type`, `Idempotency-Key`, `X-Service-Token`, `Accept`. Если добавить в запрос другой заголовок, Envoy вернёт `access-control-allow-headers` без него, и браузер заблокирует запрос. Новый заголовок сначала добавляется в политику.

Обе страницы требуют hosts-записей `127.0.0.1 api.oms.test` и `127.0.0.1 ops.oms.test` (раздел 3.11 в `K8S_FULL_SETUP.md`). Без них алиасы `ops.oms.test:8088` и `api.oms.test:8089` не откроются, а `http://api.oms.test` из `Try it out` не разрешится.

### Preflight

Перед `POST` с JSON или заголовком `Authorization` браузер отправляет `OPTIONS` с `Origin`, `Access-Control-Request-Method` и `Access-Control-Request-Headers`. Envoy Gateway отвечает на preflight сам, из `SecurityPolicy`; до сервиса запрос не доходит. Для разрешённого origin ответ содержит:

- `access-control-allow-origin` с точным значением origin;
- `access-control-allow-credentials: true`;
- `access-control-allow-methods`;
- `access-control-allow-headers`.

Для запрещённого origin Envoy возвращает `200` без `access-control-allow-origin`. Браузер блокирует такой ответ, и Swagger UI показывает `NetworkError`. Ответ `401 Jwt is missing` без CORS-заголовков даёт тот же результат: preflight попал в JWT-фильтр, а не в CORS-фильтр.

### Try it out: public UI

Страница открыта на `http://localhost:8088`, origin — `http://localhost:8088`. `Try it out` для анонимной операции, например `POST /v1/auth/token` или `GET /health`, отправляет кросс-доменный запрос на `http://api.oms.test`. Для адресов `http://127.0.0.1:8088` и `http://ops.oms.test:8088` меняется только значение `Origin`, последовательность запросов остаётся той же.

```mermaid
sequenceDiagram
    autonumber
    participant B as Браузер (public UI)
    participant E as Envoy Gateway
    participant S as OMS1

    Note over B: Origin http://localhost:8088<br/>API http://api.oms.test
    B->>E: OPTIONS /v1/auth/token<br/>Origin + Access-Control-Request-Method: POST
    Note over E: oms-web-cors<br/>targetRef oms-api-anonymous
    E-->>B: 200 OK<br/>Access-Control-Allow-Origin: http://localhost:8088
    B->>E: POST /v1/auth/token<br/>Origin: http://localhost:8088
    E->>S: POST /auth/token<br/>URLRewrite
    S-->>E: 200 OK или 401, JSON
    E-->>B: ответ + Access-Control-Allow-Origin<br/>+ Access-Control-Allow-Credentials: true
    Note over B: Swagger UI показывает ответ
```

Порядок:

1. Браузер отправляет preflight `OPTIONS`.
2. Envoy проверяет origin по `oms-web-cors` и отвечает `200` с CORS-заголовками.
3. Браузер отправляет основной запрос с тем же `Origin`.
4. `oms-api-anonymous` переписывает префикс: `/v1/auth/token` → `/auth/token`; `/health` уходит без изменений.
5. OMS1 возвращает ответ, Envoy добавляет CORS-заголовки.
6. Swagger UI показывает статус и тело.

### Try it out: ops UI

Страница открыта на `http://localhost:8089`, origin — `http://localhost:8089`, API — `http://ops.oms.test`. Для адресов `http://127.0.0.1:8089` и `http://api.oms.test:8089` меняется только `Origin`. Маршрут `oms-ops` покрыт той же политикой `oms-web-cors`. JWT-политики на `oms-ops` нет, поэтому bearer-токен проверяет сам сервис, а не Gateway. `Try it out` для `POST /v1/users/{userId}/role-assignments` с JSON body требует preflight.

```mermaid
sequenceDiagram
    autonumber
    participant B as Браузер (ops UI)
    participant E as Envoy Gateway
    participant S as OMS1

    Note over B: Origin http://localhost:8089<br/>API http://ops.oms.test
    B->>E: OPTIONS /v1/users/{userId}/role-assignments<br/>Access-Control-Request-Method: POST
    Note over E: oms-web-cors<br/>targetRef oms-ops
    E-->>B: 200 OK<br/>Access-Control-Allow-Origin: http://localhost:8089
    B->>E: POST /v1/users/{userId}/role-assignments<br/>Origin + JSON body
    E->>S: POST /admin/users/{userId}/role-assignments<br/>URLRewrite
    S-->>E: 201 Created или 401 invalid_token
    E-->>B: ответ + CORS-заголовки
    Note over B: Swagger UI показывает результат
```

Порядок:

1. Браузер отправляет preflight `OPTIONS` на `http://ops.oms.test`.
2. Envoy отвечает `200` с `access-control-allow-origin: http://localhost:8089`.
3. Браузер отправляет основной `POST` с JSON body.
4. `oms-ops` переписывает префикс: `/v1/users/...` → `/admin/users/...`.
5. OMS1 возвращает `201` при наличии токена администратора или `401 invalid_token` без него; Envoy добавляет CORS-заголовки в оба ответа.
6. Swagger UI показывает статус и тело. Ответ `401` читается страницей, а не превращается в `NetworkError`.

Маршрут `oms-ops-health` с путями `/omsN/health` в `oms-web-cors` не входит. Preflight для него обрабатывает CORS-фильтр самого сервиса, который разрешает только `http://localhost:8088`; из ops UI на порту 8089 такой запрос получит `400` без `access-control-allow-origin`. Эти health-пути проверяйте через `curl`, а не через `Try it out`.

Если для `oms-ops` появится JWT-политика, CORS нужно перенести в неё: Envoy Gateway принимает только одну `SecurityPolicy` на `targetRef`, вторая получит `Conflicted`.

### Проверка CORS

```powershell
# preflight public UI -> anonymous route
curl.exe -i -X OPTIONS -H "Host: api.oms.test" -H "Origin: http://localhost:8088" `
  -H "Access-Control-Request-Method: POST" http://localhost/v1/auth/token

# preflight ops UI -> ops route
curl.exe -i -X OPTIONS -H "Host: ops.oms.test" -H "Origin: http://localhost:8089" `
  -H "Access-Control-Request-Method: POST" `
  -H "Access-Control-Request-Headers: content-type,authorization" `
  http://localhost/v1/users/00000000-0000-0000-0000-000000000000/role-assignments

# основной запрос без токена: 401, но с CORS-заголовками
curl.exe -i -X POST -H "Host: ops.oms.test" -H "Origin: http://localhost:8089" `
  -H "Content-Type: application/json" -d "{}" `
  http://localhost/v1/users/00000000-0000-0000-0000-000000000000/role-assignments

# origin вне allowOrigins
curl.exe -i -X OPTIONS -H "Host: ops.oms.test" -H "Origin: http://ops.oms.test:8089" `
  -H "Access-Control-Request-Method: POST" `
  http://localhost/v1/users/00000000-0000-0000-0000-000000000000/role-assignments
```

Ожидаемо: preflight возвращает `200` и `access-control-allow-origin` с исходным origin. Основной запрос без токена возвращает `401` с `A bearer token is required` и всё равно содержит CORS-заголовки. Запрос с origin вне `allowOrigins` возвращает `200` без `access-control-allow-origin`; браузер заблокирует такой ответ.

Запрос без `Origin` возвращает обычный ответ без CORS-заголовков. CORS-заголовки добавляются только к запросам, у которых есть `Origin`.

## Особенности

1. **Routing.** Публичный API `/v1/...` маршрутизируется по доменным префиксам с `URLRewrite`: `/v1/people` уходит в OMS2 как `/api/v1/people`, `/v1/shifts` — в OMS5 как `/shifts`. `URLRewrite` с `ReplacePrefixMatch: /health` используется для операционных `/omsN/health`; для `/oms2/admin` префикс заменяется на `/admin`, для `/oms2/static` — на `/static`.
2. **CORS.** В спецификации Gateway API фильтра CORS нет, поэтому используется `SecurityPolicy` — ресурс Envoy Gateway. При смене реализации его придется переписать под аналогичный CRD нового контроллера. `HTTPRoute` и `Gateway` при этом не меняются. Разрешённые origin, preflight и работа `Try it out` описаны в разделе «CORS и Swagger UI».
3. **Одна SecurityPolicy на targetRef.** Envoy Gateway принимает только одну `SecurityPolicy` для конкретного `HTTPRoute`. Политика JWT и политика CORS не могут указывать на один `oms-api`: вторая получит `Accepted=False` с причиной `Conflicted`, и её настройки не применятся. Поэтому для защищённых маршрутов JWT и CORS описаны в `securitypolicy-jwt.yaml`, а `securitypolicy-cors.yaml` покрывает `oms-api-anonymous` и `oms-ops`.
4. **PathType.** Используется `PathPrefix` с поэлементным сравнением: `/v1/people` больше не совпадет с `/v1/peoplefoo`.

## Если что-то не поднялось

```powershell
kubectl -n envoy-gateway-system logs deploy/envoy-gateway --tail=100
kubectl describe gateway oms-gateway -n oms
kubectl get httproute oms-api oms-api-anonymous oms-ops -n oms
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
