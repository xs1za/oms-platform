# Swagger UI update guide

Эта инструкция описывает, как опубликовать `platform/contracts/openapi_oms_public.json` и `platform/contracts/openapi_oms_ops.json` в Swagger UI и как обновлять контракты после изменения сервисных спецификаций.

## Какой вариант выбрать

Swagger UI можно запустить двумя способами: Docker-контейнером на хосте или Deployment в kind. Public UI открывается на `http://localhost:8088`, ops UI — на `http://localhost:8089`. CORS для обоих UI задаёт политика `oms-web-cors`.

| Критерий                | Docker                                                                          | kind                                              |
| ----------------------- | ------------------------------------------------------------------------------- | ------------------------------------------------- |
| Основное назначение     | Ежедневная работа с контрактом                                                  | Проверка кластерного манифеста, демонстрация      |
| Нужен кластер           | Нет                                                                             | Да                                                |
| Обновление спецификации | Изменить файл и обновить страницу                                               | Применить ConfigMap и выполнить `rollout restart` |
| Время жизни             | Пока работает Docker; с `--restart unless-stopped` переживает перезапуск Docker | Пока работают pod и `kubectl port-forward`        |
| Основной вариант        | Да                                                                              | Нет                                               |

Docker-вариант выбирайте по умолчанию. Kind-вариант нужен, когда требуется проверить именно кластерный Deployment/ConfigMap. CORS он не упрощает: public UI по-прежнему открывается на `http://localhost:8088`, ops UI — на `http://localhost:8089`, а API вызывается на `http://api.oms.test` или `http://ops.oms.test`.

## Файлы

- `platform/contracts/api_resource_registry.yaml` - реестр семейств, владельцев и exposure plane.
- `platform/contracts/openapi_oms_public.json` - собранный public bundle.
- `platform/contracts/openapi_oms_ops.json` - собранный ops bundle.
- `platform/scripts/generate_openapi_bundles.py` - сборка из service-owned `api/openapi.yaml`.

Postman collections и OpenAPI bundles пересобираются по `platform/docs/POSTMAN_OPENAPI_WORKFLOW.md`.

Стандарт — локальные servers `http://api.oms.test` и `http://ops.oms.test`: их используют Swagger UI на этой машине и Kind. Production servers `https://api.oms.it-spectr.com` и `https://ops.oms.it-spectr.com` включаются только явно, флагом `--production`; production bundle не коммитьте. Health endpoints `/health`, `/health/live` и `/health/ready` не версионируются.

## Вариант 1: Docker

Основной вариант для ежедневной работы. Swagger UI не входит в быстрый сценарий Kubernetes, контейнер запускается отдельно из корня проекта `D:\ProjectsDocker\extrawork`.

Нужен Docker Desktop с доступом к диску `D:`. Если диск не подключен в настройках Docker Desktop, контейнер запустится, но спецификация не загрузится.

Удалить старые контейнеры, если они остались:

```powershell
docker rm -f oms-swagger-ui oms-swagger-ui-public oms-swagger-ui-ops 2>$null
```

Запустить public Swagger UI:

```powershell
docker rm -f oms-swagger-ui-public 2>$null
docker run -d --name oms-swagger-ui-public --restart unless-stopped `
  -p 8088:8080 `
  -e SWAGGER_JSON=/spec/platform/contracts/openapi_oms_public.json `
  -v "D:\ProjectsDocker\extrawork:/spec" `
  -v "D:\ProjectsDocker\extrawork\platform\docker\swagger-ui\public-default.conf.template:/etc/nginx/templates/default.conf.template:ro" `
  swaggerapi/swagger-ui:v5.17.14
```

Запустить ops Swagger UI:

```powershell
docker rm -f oms-swagger-ui-ops 2>$null
docker run -d --name oms-swagger-ui-ops --restart unless-stopped `
  -p 8089:8080 `
  -e SWAGGER_JSON=/spec/platform/contracts/openapi_oms_ops.json `
  -v "D:\ProjectsDocker\extrawork:/spec" `
  -v "D:\ProjectsDocker\extrawork\platform\docker\swagger-ui\ops-default.conf.template:/etc/nginx/templates/default.conf.template:ro" `
  swaggerapi/swagger-ui:v5.17.14
```

Public открывать на `http://localhost:8088/`, ops — на `http://localhost:8089/`. Если в `hosts` есть записи `127.0.0.1 api.oms.test` и `127.0.0.1 ops.oms.test` (раздел 3.11 в `K8S_FULL_SETUP.md`), доступны алиасы: public UI — `http://ops.oms.test:8088/`, ops UI — `http://api.oms.test:8089/`.

Каждый контейнер принимает только свои `Host`:

- public: `localhost`, `127.0.0.1`, `ops.oms.test`; `http://api.oms.test:8088/` возвращает `404`;
- ops: `localhost`, `127.0.0.1`, `api.oms.test`; `http://ops.oms.test:8089/` возвращает `404`.

Закрытые адреса не входят в `allowOrigins`. Они возвращают `404` на уровне страницы, а не только блокируются CORS: иначе UI открывался бы, а `Try it out` падал с `NetworkError`.

Проверить, что контейнеры запущены и порты слушаются:

```powershell
docker ps --filter "name=oms-swagger-ui"
curl.exe -I http://localhost:8088/
curl.exe -I http://localhost:8089/
curl.exe -s -o NUL -w "%{http_code}`n" http://ops.oms.test:8088/
curl.exe -s -o NUL -w "%{http_code}`n" http://api.oms.test:8089/
curl.exe -s -o NUL -w "%{http_code}`n" http://api.oms.test:8088/
curl.exe -s -o NUL -w "%{http_code}`n" http://ops.oms.test:8089/
```

Ожидаемо: статус `Up`, проброс `0.0.0.0:8088->8080/tcp` и `0.0.0.0:8089->8080/tcp`, ответ `HTTP/1.1 200 OK` для обоих UI и для алиасов `ops.oms.test:8088` и `api.oms.test:8089`. Адреса `api.oms.test:8088` и `ops.oms.test:8089` должны вернуть `404`.

Если страница не открылась:

```powershell
docker logs oms-swagger-ui-public
docker logs oms-swagger-ui-ops
Get-NetTCPConnection -LocalPort 8088,8089 -State Listen
```

Частые причины: контейнер завершился (`docker logs`), порт `8088` или `8089` занят (в том числе `kubectl port-forward` из kind-варианта), Docker Desktop не запущен, в `-v` указан не тот каталог или диск `D:` не подключен к Docker Desktop. При неверном mount спецификации страница откроется, но схема не загрузится: проверить `curl.exe -I http://localhost:8088/openapi_oms_public.json` и `curl.exe -I http://localhost:8089/openapi_oms_ops.json`. Если контейнер не стартует после добавления mount с шаблоном nginx, проверьте, что файл `platform/docker/swagger-ui/*-default.conf.template` существует и смонтирован как файл, а не как каталог.

Важно: Docker-образ `swaggerapi/swagger-ui` открывается в корне `/`. URL вида `http://localhost:8088/docs` для этого контейнера не используется. `/docs` - это URL встроенной документации FastAPI-сервиса, если конкретный сервис запущен напрямую.

CORS-политика `oms-web-cors` покрывает public anonymous routes и ops routes. `Try it out` работает для public UI на `http://localhost:8088` и для ops UI на `http://localhost:8089`. Алиасы `http://ops.oms.test:8088` (public) и `http://api.oms.test:8089` (ops) тоже входят в `allowOrigins`.

## Обновление Swagger UI после изменения OpenAPI

1. Измените service-owned `OMS*/api/openapi.yaml`.
2. Если меняются family, plane, major или prefix, обновите `platform/contracts/api_resource_registry.yaml`. Если меняется путь или ref, обновите `platform/contracts/spec-sources.yaml`.
3. Пересоберите public/ops bundles в локальном режиме:

```powershell
.\.venv\Scripts\python.exe platform/scripts/generate_openapi_bundles.py --local
```

4. Проверьте реестр и JSON:

```powershell
.\.venv\Scripts\python.exe platform/scripts/validate_api_registry.py
.\.venv\Scripts\python.exe -m json.tool platform/contracts/openapi_oms_public.json > $null
.\.venv\Scripts\python.exe -m json.tool platform/contracts/openapi_oms_ops.json > $null
.\.venv\Scripts\python.exe -m json.tool platform/contracts/postman_oms_public_collection.json > $null
.\.venv\Scripts\python.exe -m json.tool platform/contracts/postman_oms_ops_collection.json > $null
```

5. Обновите страницу Swagger UI в браузере. Public UI читает `openapi_oms_public.json`, ops UI — `openapi_oms_ops.json`.

Если Swagger UI запущен через Docker с volume mount, файл читается из текущей рабочей директории. Обычно достаточно обновить страницу браузера.

Если браузер показывает старую схему, выполните hard refresh:

```text
Ctrl+F5
```

Если это не помогло, перезапустите соответствующий контейнер Swagger UI.

## Обновление Postman collections

Public/ops collections пересобираются тем же генератором в локальном режиме:

```powershell
.\.venv\Scripts\python.exe platform/scripts/generate_openapi_bundles.py --local
```

Коллекции перезаписываются целиком. Ручные правки body, scripts и сохранённых ответов не сохраняются. Body и примеры ответов генератор берёт из `api/openapi.yaml`. Для сценариев с scripts используйте отдельные QA-коллекции.

## Авторизация в Swagger UI

Для endpoints с JWT:

1. Выполните `POST /v1/auth/token` в public Swagger UI или Postman.
2. Скопируйте `access_token`.
3. Нажмите `Authorize` в Swagger UI.
4. Введите токен в формате:

```text
Bearer <access_token>
```

5. Нажмите `Authorize`.

## Базовый URL в Swagger UI

Bundles по умолчанию используют локальные servers `http://api.oms.test` и `http://ops.oms.test`. Production servers включаются явно: `generate_openapi_bundles.py --production` даёт `https://api.oms.it-spectr.com` и `https://ops.oms.it-spectr.com`. Production bundle нужен только для публикации в production Swagger UI, в репозиторий его не коммитьте.

Перед `Try it out` отдельный сервис выбирать не нужно: Gateway маршрутизирует `/v1/...` по доменному префиксу.

Для локального kind/Gateway убедитесь, что в `hosts` есть записи:

```text
127.0.0.1 api.oms.test
127.0.0.1 ops.oms.test
```

`Try it out` обращается к Gateway на host-порту 80. В kind этот порт проброшен на NodePort 30080 при создании кластера. Если кластер создан без `extraPortMappings`, `http://api.oms.test` не заработает; кластер нужно пересоздать по `K8S_FULL_SETUP.md`. Host-порт 80 должен быть свободен.

## Вариант 2: запуск в kind

Этот вариант не публикует Swagger UI через Gateway: страница доступна только через `port-forward`. Он нужен для проверки кластерного Deployment/ConfigMap или демонстрации, а не для ежедневного обновления контракта. Готового манифеста в `platform/k8s` нет, используйте YAML ниже.

Команды ниже выполняются из корня проекта `D:\ProjectsDocker\extrawork`. Из каталога `platform` пути к спецификациям будут `contracts/openapi_oms_public.json` и `contracts/openapi_oms_ops.json`.

Если Docker-вариант уже занимает `localhost:8088`, остановите контейнер `oms-swagger-ui-public` или выберите другой порт. Для другого порта придется добавить новый origin в CORS-политику.

Создайте или обновите ConfigMap с обеими спецификациями:

```powershell
kubectl create configmap oms-openapi `
  --from-file=platform/contracts/openapi_oms_public.json `
  --from-file=platform/contracts/openapi_oms_ops.json `
  -n oms `
  --dry-run=client `
  -o yaml | kubectl apply -f -
```

ConfigMap имеет лимит 1 MiB. Public и ops bundles вместе занимают около 336 KiB, запас есть.

Пример Deployment и Service для Swagger UI:

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: oms-swagger-ui
  namespace: oms
spec:
  replicas: 1
  selector:
    matchLabels:
      app: oms-swagger-ui
  template:
    metadata:
      labels:
        app: oms-swagger-ui
    spec:
      containers:
        - name: swagger-ui
          image: swaggerapi/swagger-ui:v5.17.14
          ports:
            - containerPort: 8080
          env:
            - name: SWAGGER_JSON
              value: /openapi/openapi_oms_public.json
          volumeMounts:
            - name: openapi
              mountPath: /openapi
              readOnly: true
      volumes:
        - name: openapi
          configMap:
            name: oms-openapi
---
apiVersion: v1
kind: Service
metadata:
  name: oms-swagger-ui
  namespace: oms
spec:
  selector:
    app: oms-swagger-ui
  ports:
    - name: http
      port: 80
      targetPort: 8080
```

`readOnly: true` не мешает запуску: контейнер только читает спецификацию.

Пример показывает public bundle. Для ops замените `SWAGGER_JSON` на `/openapi/openapi_oms_ops.json` и перезапустите pod.

После обновления ConfigMap перезапустите pod, чтобы Swagger UI гарантированно увидел новую спецификацию:

```powershell
kubectl rollout restart deployment/oms-swagger-ui -n oms
kubectl rollout status deployment/oms-swagger-ui -n oms
```

Для локального доступа к странице Swagger UI без публикации через Gateway используйте port-forward. API при этом по-прежнему вызывается через `http://api.oms.test` или `http://ops.oms.test`, поэтому CORS-политика остается нужной:

```powershell
kubectl port-forward service/oms-swagger-ui 8088:80 -n oms
```

Port-forward работает, пока открыт терминал. После `Ctrl+C` или перезапуска pod страница станет недоступна.

Откройте:

```text
http://localhost:8088
```

Если порт `8088` занят Docker-вариантом, остановите контейнер `oms-swagger-ui-public`. Другой хост-порт или hostname потребует добавить новый origin в `securitypolicy-jwt.yaml` и `securitypolicy-cors.yaml`. По умолчанию разрешены `http://localhost:8088`, `http://127.0.0.1:8088`, `http://ops.oms.test:8088`, `http://localhost:8089`, `http://127.0.0.1:8089` и `http://api.oms.test:8089`.

## Проверка токена OMS1

`platform/scripts/verify_token.py` проверяет подпись RS256, claims и живое состояние токена. Зависимости ставятся отдельно:

```powershell
python -m pip install -r platform/scripts/requirements-verify-token.txt
```

Проверка через JWKS:

```powershell
kubectl -n oms port-forward svc/oms1 8001:80
.\.venv\Scripts\python.exe platform/scripts/verify_token.py --token token.txt
```

Проверка без кластера по локальному env-файлу:

```powershell
.\.venv\Scripts\python.exe platform/scripts/verify_token.py --token token.txt --env-file .env.k8s.oms1
```

Живая проверка: OMS1 подтверждает, что токен ещё принимается.

```powershell
.\.venv\Scripts\python.exe platform/scripts/verify_token.py --token token.txt --verify-url http://127.0.0.1:8001/auth/verify
```

Код возврата 0 означает валидный токен, 1 — ошибку подписи, истёкший токен или отказ OMS1. Скрипт печатает claims: email, роли и `auth_version`. Не вставляйте вывод в issue и общие чаты.

## CORS для try it out

Swagger UI выполняет `Try it out` из браузера. Public UI открыт на `http://localhost:8088`, а API вызывается на `http://api.oms.test`; браузер может заблокировать запрос из-за CORS. Origin берётся из адресной строки: если открыть тот же UI как `http://ops.oms.test:8088`, политика должна разрешать именно `http://ops.oms.test:8088`.

Docker и kind с `port-forward` открываются на `http://localhost:8088`, поэтому для них действует одна и та же CORS-политика. Перенос Swagger UI в kind сам по себе CORS не отключает: запросы к API по-прежнему идут с origin `http://localhost:8088` на `http://api.oms.test`.

Типичный симптом в Swagger UI:

```text
Undocumented
TypeError: NetworkError when attempting to fetch resource.
```

Если изучение схемы работает, а `Try it out` падает с `NetworkError`, проверьте preflight. Браузер отправляет `OPTIONS` до `GET`. Ответ `401` без `Access-Control-Allow-Origin` браузер показывает как `NetworkError`, а не как `401`.

Envoy Gateway разрешает только одну `SecurityPolicy` на один `HTTPRoute`. Если политика JWT и политика CORS обе нацелены на `oms-api`, вторая получает статус:

```text
Unable to target HTTPRoute oms-api, another SecurityPolicy has already attached to it
```

Тогда preflight защищённых маршрутов уходит в JWT-фильтр и получает `401 Jwt is missing` без CORS headers. В текущих манифестах JWT и CORS для `oms-api` описаны в `securitypolicy-jwt.yaml`, а `securitypolicy-cors.yaml` покрывает `oms-api-anonymous` и `oms-ops`.

Проверьте статус политик:

```powershell
kubectl get securitypolicy -n oms
```

Обе политики должны показывать `Accepted=True`. Затем проверьте preflight защищённого маршрута:

```powershell
curl.exe -i -X OPTIONS -H "Origin: http://localhost:8088" `
  -H "Access-Control-Request-Method: GET" `
  -H "Access-Control-Request-Headers: authorization,accept" `
  http://api.oms.test/v1/people/1232/performer-profile
```

Ожидаемо: `200 OK` и заголовок `access-control-allow-origin: http://localhost:8088`. Сам `GET` без токена вернёт `401 Jwt is missing` уже с CORS headers, поэтому Swagger UI покажет ответ вместо `NetworkError`. Откройте `Authorize` и передайте JWT, полученный через `POST /v1/auth/token`.

Для маршрутов, где браузер отправляет `X-Service-Token`, preflight должен разрешать этот заголовок. Envoy может вернуть `200` и `access-control-allow-origin`, но если `X-Service-Token` нет в `access-control-allow-headers`, браузер заблокирует запрос. Заголовок остаётся в `allowHeaders`, даже когда публичный `GET /v1/performers/{performerId}` удалён. Проверка на защищённом маршруте `/v1/shifts`:

```powershell
curl.exe -i -X OPTIONS -H "Origin: http://localhost:8088" `
  -H "Access-Control-Request-Method: GET" `
  -H "Access-Control-Request-Headers: authorization,x-service-token" `
  http://api.oms.test/v1/shifts
```

Ожидаемо: `access-control-allow-headers` содержит `X-Service-Token`. Если заголовка нет, добавьте его в `allowHeaders` обеих `SecurityPolicy` и примените манифесты.

Ops UI на `http://localhost:8089` покрыт политикой `oms-web-cors`: `oms-ops` указан в `targetRefs`, а `http://localhost:8089`, `http://127.0.0.1:8089` и `http://api.oms.test:8089` — в `allowOrigins`. Проверка preflight:

```powershell
curl.exe -i -X OPTIONS -H "Origin: http://localhost:8089" `
  -H "Access-Control-Request-Method: GET" `
  -H "Access-Control-Request-Headers: authorization,accept" `
  http://ops.oms.test/v1/users/1
```

Ожидаемо: `200 OK` и `access-control-allow-origin: http://localhost:8089`.

CORS для защищённых и анонимных маршрутов разделён по двум файлам. Примените оба:

```powershell
kubectl apply -f platform/k8s/gateway/securitypolicy-jwt.yaml
kubectl apply -f platform/k8s/gateway/securitypolicy-cors.yaml
```

После применения повторите preflight из раздела выше. Заголовок `Access-Control-Allow-Origin: http://localhost:8088` в ответе подтверждает, что браузер пропустит запрос.

## Рекомендуемый workflow

1. Меняйте API-контракт в service-owned `OMS*/api/openapi.yaml`.
2. При необходимости обновляйте `api_resource_registry.yaml` или `spec-sources.yaml`.
3. Пересобирайте bundles и Postman collections в локальном режиме: `python platform/scripts/generate_openapi_bundles.py --local`.
4. Проверяйте JSON через `python -m json.tool` и запускайте `python platform/scripts/validate_api_registry.py`.
5. Обновляйте Swagger UI: в Docker-варианте достаточно refresh браузера; в kind-варианте заново примените ConfigMap и выполните `kubectl rollout restart deployment/oms-swagger-ui -n oms`.
6. Импортируйте обновленные public/ops OpenAPI и Postman файлы при необходимости.
