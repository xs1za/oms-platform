# Gateway API

## Назначение

Gateway API — стандартный механизм маршрутизации входящего трафика в Kubernetes. В проекте используется Envoy Gateway: он поддерживает фильтр `URLRewrite`, CORS, JWT authentication и IP authorization через `SecurityPolicy`.

## Файлы

| Файл                                            | Назначение                                               |
| ----------------------------------------------- | -------------------------------------------------------- |
| `platform/k8s/gateway/gateway.yaml`             | `GatewayClass`, `EnvoyProxy` (NodePort 30080/30443), `Gateway` |
| `platform/k8s/gateway/httproutes.yaml`          | API/Ops/PWA `HTTPRoute` и инфраструктурные UI             |
| `platform/k8s/gateway/securitypolicy-cors.yaml` | CORS для public anonymous и ops routes                   |
| `platform/k8s/gateway/securitypolicy-jwt.yaml`  | JWT и CORS для защищённых public routes                  |
| `platform/k8s/gateway/Kustomization`            | Kustomize base для staging/production overlays            |
| `platform/k8s/gateway-overlays/staging/`        | Staging hosts, TLS ref, CORS override и source allowlist  |
| `platform/k8s/gateway-overlays/production/`     | Production hosts, TLS ref и CORS override                 |
| `platform/scripts/ensure_kind_gateway_tls.ps1`   | Выпуск и установка kind TLS Secret через `mkcert`         |

`Kustomization` в base назван с заглавной буквы без расширения: Kustomize его распознаёт, а `kubectl apply -f platform/k8s/gateway/` игнорирует и применяет только YAML-файлы base. Staging/production подключают base через Kustomize и патчат только отличия среды.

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

`HTTPRoute performer-pwa` ссылается на Service `pwa:80` в namespace `oms`. Сам Service, Deployment и ConfigMap PWA принадлежат `PWA-OPS-0001` (`pwa/k8s/deployment.yaml`) и не входят в `oms-platform`. Штатный порядок начального развёртывания применяет `pwa/k8s/deployment.yaml` до Gateway (`K8S_FULL_SETUP.md`, раздел 3.12). Если Service `pwa:80` не развёрнут, HTTPS listener работает, но маршрут PWA возвращает `503`.

### 4. Проверка

```powershell
kubectl get gatewayclass eg
kubectl get gateway,httproute,securitypolicy -n oms
kubectl get svc -n envoy-gateway-system
```

Ожидаемо: `GatewayClass eg` — `Accepted: True`, `Gateway oms-gateway` — `Programmed: True`, все `HTTPRoute` — `Accepted: True`. Сервис Envoy должен иметь тип `NodePort` и порты `30080` и `30443`.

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
curl.exe -i --resolve api.oms.test:443:127.0.0.1 https://api.oms.test/health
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
| `https://api.oms.test/health` | `200`, тот же ответ через HTTPS listener               |
| `https://pwa.oms.test/healthz` | `200` от PWA Service через TLS listener с доверенным сертификатом `mkcert` |
| `api.oms.test/v1/people`   | `401`, `Jwt is missing` — маршрут защищён JWT-политикой |
| `ops.oms.test/oms1/health` | `200`, `{"status":"ok","service":"OMS1"}`               |
| `prometheus.oms.local/`    | `302`, `location: /graph`                               |
| `kafka.oms.local/`         | `307`, `location: /ui`                                  |
| `rabbitmq.oms.local/`      | `200`, HTML `RabbitMQ Management`                       |
| `mailhog.oms.local/`       | `200`, HTML `MailHog`                                   |

HTTP-запрос к `api.oms.test` в kind остаётся без redirect. HTTPS API отвечает на том же host через listener `https`; маршруты API прикреплены к Gateway без `sectionName`, поэтому работают на обоих совместимых listeners.

Gateway переписывает публичный prefix во внутренний backend prefix. Операционный `/oms1/health` доступен только на `ops.oms.test` и приходит в под как `/health`.

Заголовки `x-envoy-*` не гарантируются: на текущем стенде Envoy их не возвращает. Отсутствие этих заголовков не означает, что запрос не прошёл через Gateway. Маршрут проверяйте по коду, телу и заголовку `server` от ожидаемого backend.

Security headers PWA устанавливает Gateway фильтром `ResponseHeaderModifier` с операцией `set` на маршруте `performer-pwa`. nginx PWA не задаёт CSP, HSTS и `X-Content-Type-Options`. Проверить отсутствие дублей:

```powershell
curl.exe -sS -D - -o NUL --resolve pwa.oms.test:443:127.0.0.1 https://pwa.oms.test/ |
  Select-String -Pattern '^(content-security-policy|strict-transport-security|x-content-type-options):'
```

Ожидаемо три строки: `Content-Security-Policy`, `Strict-Transport-Security` и `X-Content-Type-Options`, каждая ровно один раз. CSP PWA в kind разрешает `connect-src 'self' https://api.oms.test`; в staging/production CSP патчится на соответствующий API host.

## Staging и production

Целевые hosts:

| Среда      | PWA host                    | API host                    | Ops host                    | TLS Secret                 |
| ---------- | --------------------------- | --------------------------- | --------------------------- | -------------------------- |
| kind       | `pwa.oms.test`              | `api.oms.test`              | `ops.oms.test`              | `oms-gateway-tls`          |
| staging    | `pwa.stg.oms.it-spectr.com` | `api.stg.oms.it-spectr.com` | `ops.stg.oms.it-spectr.com` | `oms-gateway-staging-tls`  |
| production | `pwa.oms.it-spectr.com`     | `api.oms.it-spectr.com`     | `ops.oms.it-spectr.com`     | `oms-gateway-production-tls` |

Staging и production overlays лежат в `platform/k8s/gateway-overlays/`. Они подключают base `platform/k8s/gateway/`, заменяют listeners на один HTTPS listener порта 443 с wildcard hostname среды, исключают из своих manifests kind-only `EnvoyProxy` с NodePort и инфраструктурные UI-маршруты (`prometheus`, `kafka-ui`, `rabbitmq`, `mailhog`), меняют hosts API/Ops/PWA и CSP `connect-src` PWA. Overlay также заменяет `cors.allowOrigins` в обеих политиках на единственный PWA origin своей среды: staging — `https://pwa.stg.oms.it-spectr.com`, production — `https://pwa.oms.it-spectr.com`. Kind-only Swagger UI origins и `http://localhost:8090` в staging/production не попадают. HTTP listener в staging/production не создаётся. Basic Auth не используется; API сохраняет `Authorization: Bearer` и JWT-политику.

DNS-записи `pwa`, `api` и `ops` для staging/production и TLS-сертификаты создаёт Platform/DevOps. Сертификат для staging должен покрывать `*.stg.oms.it-spectr.com` (минимум `pwa`, `api`, `ops`), для production — `*.oms.it-spectr.com`. TLS Secret создаётся в namespace `oms` до применения overlay, например:

```powershell
kubectl -n oms create secret tls oms-gateway-staging-tls --cert=<cert.pem> --key=<key.pem>
kubectl -n oms create secret tls oms-gateway-production-tls --cert=<cert.pem> --key=<key.pem>
```

Готовые Secret в репозиторий не коммитятся. Overlay не задаёт `infrastructure.parametersRef`, поэтому Envoy Gateway создаёт стандартный Envoy Deployment и `LoadBalancer` Service. После назначения внешнего адреса LB Gateway получает `ADDRESS` и `PROGRAMMED=True`; если платформа среды требует другой ingress/Service, Platform/DevOps добавляет environment-specific `EnvoyProxy` в своём процессе. В локальном kind без LB controller Gateway остаётся без `ADDRESS` (`PROGRAMMED=False`, `AddressNotAssigned`), хотя listener `Programmed=True`, а HTTPRoute `Accepted=True`; для проверки в kind ориентируйтесь на условия listener/HTTPRoute и Service Envoy. Внешний DNS направляется на адрес ingress/LB среды.

Порядок применения staging:

```powershell
kubectl apply -f platform/k8s/namespace.yaml
# Заменить placeholder CIDR в staging/network-allowlist-config.yaml на реальные
# egress-диапазоны. Kustomize сам подставит их во все три staging SecurityPolicy.
kubectl kustomize platform/k8s/gateway-overlays/staging/ | kubectl apply -f -
kubectl wait -n oms --for=condition=Programmed gateway/oms-gateway --timeout=300s
```

Production:

```powershell
kubectl kustomize platform/k8s/gateway-overlays/production/ | kubectl apply -f -
kubectl wait -n oms --for=condition=Programmed gateway/oms-gateway --timeout=300s
```

Можно применять и напрямую через `kubectl apply -k platform/k8s/gateway-overlays/staging/` и `kubectl apply -k platform/k8s/gateway-overlays/production/`. Overlay не делает prune: при переносе уже настроенного kind-кластера на staging/production удалите kind-only `EnvoyProxy oms-proxy` и инфраструктурные `HTTPRoute` (`prometheus`, `kafka-ui`, `rabbitmq`, `mailhog`) вручную; в чистом кластере среды они не создаются.

### Staging allowlist

Staging ограничен на Gateway route-level `SecurityPolicy` с `authorization.defaultAction: Deny`. Политика добавлена в существующие `oms-api-jwt` (маршрут `oms-api`, одновременно с JWT и CORS) и `oms-web-cors` (маршруты `oms-api-anonymous` и `oms-ops`, одновременно с CORS), а также в `oms-staging-network-allowlist` для `performer-pwa` и `oms-ops-health`. Отдельная вторая policy на тот же `HTTPRoute` не создаётся: Envoy Gateway принимает только одну `SecurityPolicy` на targetRef.

В репозитории стоят placeholder-диапазоны `192.0.2.0/24` и `2001:db8::/32` (RFC 5737/RFC 3849). Они не маршрутизируются и дают fail-closed: до замены на реальные диапазоны staging недоступен. Значения хранятся в одном месте — `platform/k8s/gateway-overlays/staging/network-allowlist-config.yaml` (`ConfigMap` `oms-staging-network-allowlist-config`, ключи `data.ipv4Cidr` и `data.ipv6Cidr`). `staging/kustomization.yaml` через `replacements` подставляет их в `clientCIDRs` всех трёх политик: `oms-api-jwt` и `oms-web-cors` из `policies-patch.yaml`, а также `oms-staging-network-allowlist` для `performer-pwa` и `oms-ops-health`. В исходных политиках вместо литералов стоят sentinel-значения `__STAGING_ALLOWLIST_IPV4_CIDR__` и `__STAGING_ALLOWLIST_IPV6_CIDR__`; редактировать их вручную не нужно. Применяйте staging только через `kubectl kustomize`/`kubectl apply -k`, чтобы в кластер попали реальные CIDR из ConfigMap.

Platform/DevOps меняет только `network-allowlist-config.yaml`, затем проверяет rendered manifests:

```powershell
kubectl kustomize platform/k8s/gateway-overlays/staging/ |
  Select-String -Pattern 'clientCIDRs' -Context 0,2
```

Unit-тест `platform/tests/unit/test_performer_pwa_infrastructure.py` проверяет, что CIDR заданы строго, не содержат wildcard, не пересекаются с сетями kind (`10.96.0.0/12`, `10.244.0.0/16`, `172.18.0.0/16`), не дублируются в файлах политик и корректно подставляются во все три политики в rendered overlay. Замена placeholder на реальные диапазоны должна сопровождаться повторным прогоном platform unit tests.

`clientCIDRs` описывают адрес, который Envoy видит как источник запроса:

- для внешнего клиента за VPN — пул адресов VPN-выхода;
- для корпоративного NAT — внешний NAT egress IPv4/IPv6, который видит площадка;
- при наличии динамических egress-адресов перечисляются все диапазоны или используется стабильный egress;
- IPv4 и IPv6 задаются отдельными CIDR, если клиент может прийти по обоим протоколам.

Не добавляйте в allowlist pod IP, Service CIDR, адреса узлов кластера, локальный адрес хостовой машины или широкие сети RFC1918 «на всякий случай». Это либо не совпадает с внешним источником, либо открывает трафик, который не является разрешённой клиентской сетью. Точные CIDR фиксируются после запроса со стороны разрешённой сети и наблюдения source IP на Gateway; в ответе и логах нужно зафиксировать источник каждого тестового запроса.

Envoy проверяет client IP по цепочке доверенных прокси. Если перед Envoy стоит L4-балансировщик, сохраняющий адрес клиента, `clientCIDRs` видит egress клиента. Если стоит L7 proxy, ingress или LB, который подменяет source на свой адрес, Envoy по умолчанию увидит адрес proxy, и allowlist будет применяться к нему. Для такой схемы Platform/DevOps настраивает `ClientTrafficPolicy` с доверенной цепочкой:

```yaml
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: ClientTrafficPolicy
metadata:
  name: oms-staging-client-ip
  namespace: oms
spec:
  targetRefs:
    - group: gateway.networking.k8s.io
      kind: Gateway
      name: oms-gateway
  clientIPDetection:
    xForwardedFor:
      trustedCIDRs:
        - "<CIDR доверенного внешнего LB>"
```

Вместо `trustedCIDRs` можно указать `numTrustedHops`, но не оба поля одновременно. Доверять `X-Forwarded-For` от произвольных клиентов нельзя: без корректной trusted-цепочки клиент сможет подставить адрес в header, либо allowlist начнёт проверять адрес прокси вместо клиента. Для Proxy Protocol используется `enableProxyProtocol`. Проверять источник нужно на каждом hop; внешний LB/firewall или VPN-only ingress также может ограничивать staging до Gateway как дополнительный или основной барьер.

Проверка staging выполняется с двух сторон:

```powershell
# С разрешённой сети/VPN — ожидается ответ приложения (например, 200/401), а не 403.
curl.exe -i --resolve pwa.stg.oms.it-spectr.com:443:<ingress-ip> https://pwa.stg.oms.it-spectr.com/

# С запрещённой сети — ожидается 403 от Envoy Gateway до backend.
curl.exe -i --resolve pwa.stg.oms.it-spectr.com:443:<ingress-ip> https://pwa.stg.oms.it-spectr.com/
```

Для staging API аналогично проверяются `https://api.stg.oms.it-spectr.com/health` и CORS preflight. В отчёте фиксируются IP источника, код ответа и признак, что при отказе запрос не дошёл до backend. На защищённом `oms-api` без валидного JWT запрос с запрещённого источника получает локальный `401` от JWT-фильтра Gateway — это тоже отказ до backend; с валидным JWT срабатывает authorization и возвращается `403 RBAC: access denied`. Health check внешнего LB, который идёт через тот же HTTPS listener и host, тоже требует разрешённого source CIDR либо проверки на уровне TCP/Service в обход route policy.

## CORS и Swagger UI

`SecurityPolicy oms-web-cors` включает CORS для двух `HTTPRoute`:

| `targetRef`         | Hostname       | Маршруты                                                                                          |
| ------------------- | -------------- | ------------------------------------------------------------------------------------------------- |
| `oms-api-anonymous` | `api.oms.test` | `/v1/auth/token`, `/v1/auth/registration`, `/v1/auth/refresh`, `/v1/auth/password-reset`, `/v1/offer-links`, `/v1/webhooks/telegram`, `/v1/shift-offers`, `/health` |
| `oms-ops`           | `ops.oms.test` | операторские `/v1/...`, включая `/v1/notification-settings`, и `/health`                          |

`HTTPRoute oms-api` покрыт `securitypolicy-jwt.yaml`, там CORS объединён с JWT-проверкой. `HTTPRoute performer-pwa` не входит в CORS policy: SPA и его статика запрашиваются с того же origin, а `ResponseHeaderModifier` задаёт ему CSP, HSTS и `X-Content-Type-Options`.

`allowOrigins` перечисляет origin явно. Wildcard `*` несовместим с `allowCredentials: true`, поэтому каждый адрес страницы указан отдельно:

| Среда      | Origin                              | UI              | Адрес страницы                       |
| ---------- | ----------------------------------- | --------------- | ------------------------------------ |
| kind       | `http://localhost:8088`             | public          | `http://localhost:8088/`             |
| kind       | `http://127.0.0.1:8088`             | public          | `http://127.0.0.1:8088/`             |
| kind       | `http://ops.oms.test:8088`          | public          | `http://ops.oms.test:8088/`          |
| kind       | `http://localhost:8089`             | ops             | `http://localhost:8089/`             |
| kind       | `http://127.0.0.1:8089`             | ops             | `http://127.0.0.1:8089/`             |
| kind       | `http://api.oms.test:8089`          | ops             | `http://api.oms.test:8089/`          |
| kind       | `http://localhost:8090`             | PWA исполнителя | `http://localhost:8090/`             |
| kind       | `http://127.0.0.1:8090`             | PWA исполнителя | `http://127.0.0.1:8090/`             |
| kind       | `https://pwa.oms.test`              | PWA исполнителя | `https://pwa.oms.test/`              |
| staging    | `https://pwa.stg.oms.it-spectr.com` | PWA исполнителя | `https://pwa.stg.oms.it-spectr.com/` |
| production | `https://pwa.oms.it-spectr.com`     | PWA исполнителя | `https://pwa.oms.it-spectr.com/`     |

Origin — это схема, host и порт страницы, а не адрес API. Public UI на порту 8088 вызывает `http://api.oms.test`, ops UI на порту 8089 вызывает `http://ops.oms.test`. Адреса `http://api.oms.test:8088` и `http://ops.oms.test:8089` в `allowOrigins` не входят; nginx отдаёт для них `404` уже на странице UI, поэтому запрос с таким origin не возникает.

CORS origins задаются по средам и не смешиваются. Base `platform/k8s/gateway/` для kind перечисляет Swagger UI origins и PWA origin kind (`https://pwa.oms.test`, `http://localhost:8090`, `http://127.0.0.1:8090`): `oms-web-cors` — public/ops UI и PWA, `oms-api-jwt` — public UI и PWA. Staging overlay заменяет `allowOrigins` обеих политик на единственный `https://pwa.stg.oms.it-spectr.com`; production — на `https://pwa.oms.it-spectr.com`. Сводный набор по всем средам содержит три HTTPS PWA origin (kind, staging, production) и dev origin `http://localhost:8090`, но каждая среда разрешает только свои origins. Unit-тест проверяет точное равенство наборов, отсутствие wildcard и отсутствие origin другой среды.

`allowHeaders` включает `Authorization`, `Content-Type`, `Idempotency-Key`, `X-Service-Token`, `Accept`. `exposeHeaders` открывает браузеру `X-Next-Cursor`, `Location` и OMS1 username-limit `Retry-After`. Gateway-generated `429` не обещает браузерно-читаемый `Retry-After`: для него нужен отдельный `Access-Control-Expose-Headers` или обработка вне этой задачи.

CORS не защищает ресурсы. Это правило браузера: сервер сообщает, каким страницам разрешено читать ответ. `curl` заголовки CORS игнорирует, поэтому проверка через `curl` показывает только конфигурацию, а не права доступа. На защищённом `oms-api` доступ ограничивает JWT-политика; `oms-api-anonymous` JWT не проверяет. `oms-ops` не проверяет JWT на Gateway, но сервисы OMS3 и OMS4 в режиме `OPS_AUTH_MODE=oms1_jwt` проверяют Bearer по JWKS OMS1. В staging дополнительно действует route-level IP allowlist.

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

# preflight PWA -> protected /v1/bookings
curl.exe -i --resolve api.oms.test:443:127.0.0.1 -X OPTIONS `
  -H "Origin: https://pwa.oms.test" `
  -H "Access-Control-Request-Method: POST" `
  -H "Access-Control-Request-Headers: authorization,idempotency-key,content-type" `
  https://api.oms.test/v1/bookings

# preflight PWA -> anonymous offer-link confirm
curl.exe -i --resolve api.oms.test:443:127.0.0.1 -X OPTIONS `
  -H "Origin: https://pwa.oms.test" `
  -H "Access-Control-Request-Method: POST" `
  -H "Access-Control-Request-Headers: content-type,idempotency-key" `
  https://api.oms.test/v1/offer-links/not-a-real-token/confirm

# основной запрос без токена: 401, но с CORS-заголовками
curl.exe -i -X POST -H "Host: ops.oms.test" -H "Origin: http://localhost:8089" `
  -H "Content-Type: application/json" -d "{}" `
  http://localhost/v1/users/00000000-0000-0000-0000-000000000000/role-assignments

# origin вне allowOrigins
curl.exe -i -X OPTIONS -H "Host: ops.oms.test" -H "Origin: http://ops.oms.test:8089" `
  -H "Access-Control-Request-Method: POST" `
  http://localhost/v1/users/00000000-0000-0000-0000-000000000000/role-assignments
```

Ожидаемо: preflight возвращает `200`, `access-control-allow-origin` с исходным origin и `access-control-allow-headers`, включая запрошенные заголовки. Для PWA origin `https://pwa.oms.test` проверяются оба маршрута, `/v1/bookings` и `/v1/offer-links/{token}/confirm`, с `Idempotency-Key`. Основной запрос без токена возвращает `401` с `A bearer token is required` и всё равно содержит CORS-заголовки. Запрос с origin вне `allowOrigins` возвращает `200` без `access-control-allow-origin`; браузер заблокирует такой ответ. Заголовок `access-control-expose-headers` в фактическом ответе должен перечислять `X-Next-Cursor`, `Location`, `Retry-After`.

Запрос без `Origin` возвращает обычный ответ без CORS-заголовков. CORS-заголовки добавляются только к запросам, у которых есть `Origin`.

## Особенности

1. **Routing.** Публичный API `/v1/...` маршрутизируется по доменным префиксам с `URLRewrite`: `/v1/people` уходит в OMS2 как `/api/v1/people`, `/v1/me` — в OMS2 как `/api/v1/me`, `/v1/shifts` — в OMS5 как `/shifts`, `/v1/offer-links` — в OMS4 как `/offer-links`. `URLRewrite` с `ReplacePrefixMatch` используется и для операционных `/omsN/health`; для `/oms2/admin` префикс заменяется на `/admin`, для `/oms2/static` — на `/static`.
2. **CORS.** В спецификации Gateway API фильтра CORS нет, поэтому используется `SecurityPolicy` — ресурс Envoy Gateway. При смене реализации его придется переписать под аналогичный CRD нового контроллера. `HTTPRoute` и `Gateway` при этом не меняются. Разрешённые origin, preflight и работа `Try it out` описаны в разделе «CORS и Swagger UI».
3. **Одна SecurityPolicy на targetRef.** Envoy Gateway принимает только одну `SecurityPolicy` для конкретного `HTTPRoute`. Политика JWT и политика CORS не могут указывать на один `oms-api`: вторая получит `Accepted=False` с причиной `Conflicted`, и её настройки не применятся. Поэтому для защищённых маршрутов JWT и CORS описаны в `securitypolicy-jwt.yaml`, `securitypolicy-cors.yaml` покрывает `oms-api-anonymous` и `oms-ops`, а staging allowlist добавляется в эти же политики или в отдельную policy только для маршрутов без неё.
4. **PathType.** Используется `PathPrefix` с поэлементным сравнением: `/v1/people` больше не совпадет с `/v1/peoplefoo`.
5. **TLS и security headers.** Kind HTTPS listener использует `mkcert` Secret `oms-gateway-tls`. Staging/production используют отдельные Secret из процесса Platform/DevOps. CSP, HSTS и `X-Content-Type-Options` выставляет Gateway на `performer-pwa` через `ResponseHeaderModifier.set`; nginx PWA их не дублирует. CSP в overlay staging/production разрешает `connect-src` только на API host соответствующей среды.
6. **Staging allowlist.** `SecurityPolicy.authorization` проверяет `principal.clientCIDRs` по client IP, который Envoy определил по цепочке доверенных прокси. По умолчанию это непосредственный peer; для L7 proxy/LB перед Gateway нужен `ClientTrafficPolicy` с `trustedCIDRs`/`numTrustedHops` или Proxy Protocol. Placeholder-диапазоны в `staging/network-allowlist-config.yaml` не маршрутизируются и закрывают staging до замены на реальные egress-диапазоны; `replacements` в `staging/kustomization.yaml` подставляют их во все три политики из одного источника.

## Если что-то не поднялось

```powershell
kubectl -n envoy-gateway-system logs deploy/envoy-gateway --tail=100
kubectl describe gateway oms-gateway -n oms
kubectl get httproute oms-api oms-api-anonymous oms-ops performer-pwa -n oms
kubectl get securitypolicy -n oms
kubectl describe securitypolicy -n oms oms-api-jwt oms-web-cors oms-staging-network-allowlist
```

Частые причины:

- `Gateway` в состоянии `Waiting for controller` — нет `GatewayClass`;
- `HTTPRoute` не `Accepted` — маршрут создан в другом namespace, чем `Gateway` (`allowedRoutes.namespaces.from: Same`);
- listener HTTPS в `ResolvedRefs=False` — отсутствует TLS Secret `oms/oms-gateway-tls` (kind) или `oms-gateway-staging-tls` / `oms-gateway-production-tls` (staging/production);
- `503` на `pwa.oms.test` — не развёрнут Service `pwa:80` из `PWA-OPS-0001` (штатный bootstrap применяет его до Gateway по `K8S_FULL_SETUP.md`, раздел 3.12);
- `403` на staging — source IP не входит в `clientCIDRs`, placeholder не заменён или Envoy видит адрес прокси вместо клиента (нужна trusted-цепочка `ClientTrafficPolicy`);
- сервис Envoy остался `LoadBalancer` в kind — не применен `EnvoyProxy` или `Gateway` не ссылается на него в `infrastructure.parametersRef`;
- дубли security headers — nginx или промежуточный proxy тоже добавляет CSP/HSTS/`X-Content-Type-Options`; в PWA nginx эти заголовки не задаёт, Gateway использует `set`.

## Удаление

Удалить `Gateway`, `HTTPRoute`, `SecurityPolicy`, `EnvoyProxy` и `GatewayClass`:

```powershell
kubectl delete -f platform/k8s/gateway/ --ignore-not-found
```

Staging/production overlays:

```powershell
kubectl delete -k platform/k8s/gateway-overlays/staging/ --ignore-not-found
kubectl delete -k platform/k8s/gateway-overlays/production/ --ignore-not-found
```

TLS Secrets удаляются отдельно (`kubectl -n oms delete secret oms-gateway-tls oms-gateway-staging-tls oms-gateway-production-tls`), если они больше не нужны.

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
