# Swagger UI update guide

Эта инструкция описывает, как опубликовать `platform/contracts/openapi_oms_public.json` и `platform/contracts/openapi_oms_ops.json` в Swagger UI и как обновлять контракты после изменения сервисных спецификаций.

## Какой вариант выбрать

Swagger UI можно запустить двумя способами: Docker-контейнером на хосте или Deployment в kind. Public UI открывается на `http://localhost:8088`, ops UI — на `http://localhost:8089`. Для public действует CORS-политика `oms-web-cors`.

| Критерий | Docker | kind |
|---|---|---|
| Основное назначение | Ежедневная работа с контрактом | Проверка кластерного манифеста, демонстрация |
| Нужен кластер | Нет | Да |
| Обновление спецификации | Изменить файл и обновить страницу | Применить ConfigMap и выполнить `rollout restart` |
| Время жизни | Пока работает Docker; с `--restart unless-stopped` переживает перезапуск Docker | Пока работают pod и `kubectl port-forward` |
| Основной вариант | Да | Нет |

Docker-вариант выбирайте по умолчанию. Kind-вариант нужен, когда требуется проверить именно кластерный Deployment/ConfigMap. CORS он не упрощает: public UI по-прежнему открывается на `http://localhost:8088`, ops UI — на `http://localhost:8089`, а API вызывается на `http://api.oms.test` или `http://ops.oms.test`.

## Файлы

- `platform/contracts/api_resource_registry.yaml` - реестр семейств, владельцев и exposure plane.
- `platform/contracts/openapi_oms_public.json` - собранный public bundle.
- `platform/contracts/openapi_oms_ops.json` - собранный ops bundle.
- `platform/scripts/generate_openapi_bundles.py` - сборка из service-owned `api/openapi.yaml`.

Public Swagger UI использует `servers: https://api.oms.it-spectr.com`, Ops Swagger UI — `https://ops.oms.it-spectr.com`. Для Dev/Kind запускайте генератор с `--local`: серверы станут `http://api.oms.test` и `http://ops.oms.test`. Health endpoints `/health`, `/health/live` и `/health/ready` не версионируются.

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
  swaggerapi/swagger-ui:v5.17.14
```

Запустить ops Swagger UI:

```powershell
docker rm -f oms-swagger-ui-ops 2>$null
docker run -d --name oms-swagger-ui-ops --restart unless-stopped `
  -p 8089:8080 `
  -e SWAGGER_JSON=/spec/platform/contracts/openapi_oms_ops.json `
  -v "D:\ProjectsDocker\extrawork:/spec" `
  swaggerapi/swagger-ui:v5.17.14
```

Public открывать на `http://localhost:8088/`, ops — на `http://localhost:8089/`.

Проверить, что контейнеры запущены и порты слушаются:

```powershell
docker ps --filter "name=oms-swagger-ui"
curl.exe -I http://localhost:8088/
curl.exe -I http://localhost:8089/
```

Ожидаемо: статус `Up`, проброс `0.0.0.0:8088->8080/tcp` и `0.0.0.0:8089->8080/tcp`, ответ `HTTP/1.1 200 OK`.

Если страница не открылась:

```powershell
docker logs oms-swagger-ui-public
docker logs oms-swagger-ui-ops
Get-NetTCPConnection -LocalPort 8088,8089 -State Listen
```

Частые причины: контейнер завершился (`docker logs`), порт `8088` или `8089` занят (в том числе `kubectl port-forward` из kind-варианта), Docker Desktop не запущен, в `-v` указан не тот каталог или диск `D:` не подключен к Docker Desktop. При неверном mount страница откроется, но спецификация не загрузится: проверить `curl.exe -I http://localhost:8088/openapi_oms_public.json` и `curl.exe -I http://localhost:8089/openapi_oms_ops.json`.

Важно: Docker-образ `swaggerapi/swagger-ui` открывается в корне `/`. URL вида `http://localhost:8088/docs` для этого контейнера не используется. `/docs` - это URL встроенной документации FastAPI-сервиса, если конкретный сервис запущен напрямую.

Текущая CORS-политика разрешает `Try it out` с origin `http://localhost:8088` только для public routes. Ops UI на `8089` показывает схему, но `Try it out` будет заблокирован, пока в `platform/k8s/gateway/securitypolicy-cors.yaml` не добавлены origin `http://localhost:8089` и `targetRefs` для `oms-ops`.

## Обновление Swagger UI после изменения OpenAPI

1. Измените service-owned `OMS*/api/openapi.yaml`.
2. Если меняются family, plane, major или prefix, обновите `platform/contracts/api_resource_registry.yaml`. Если меняется путь или ref, обновите `platform/contracts/spec-sources.yaml`.
3. Пересоберите public/ops bundles:

```powershell
.\.venv\Scripts\python.exe platform/scripts/generate_openapi_bundles.py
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

Public/ops collections пересобираются тем же генератором:

```powershell
.\.venv\Scripts\python.exe platform/scripts/generate_openapi_bundles.py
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

Public bundle использует server `https://api.oms.it-spectr.com`, ops bundle — `https://ops.oms.it-spectr.com`. Для Dev/Kind запускайте генератор с `--local`: серверы станут `http://api.oms.test` и `http://ops.oms.test`.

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

Если порт `8088` занят Docker-вариантом, остановите контейнер `oms-swagger-ui-public`. Другой хост-порт потребует добавить новый origin в `securitypolicy-cors.yaml`.

## CORS для try it out

Swagger UI выполняет `Try it out` из браузера. Public UI открыт на `http://localhost:8088`, а API вызывается на `http://api.oms.test`; браузер может заблокировать запрос из-за CORS.

Docker и kind с `port-forward` открываются на `http://localhost:8088`, поэтому для них действует одна и та же CORS-политика. Перенос Swagger UI в kind сам по себе CORS не отключает: запросы к API по-прежнему идут с origin `http://localhost:8088` на `http://api.oms.test`.

Типичный симптом в Swagger UI:

```text
Undocumented
TypeError: NetworkError when attempting to fetch resource.
```

Если изучение схемы работает, но `Try it out` падает с CORS-ошибкой, используйте один из вариантов:

- включите CORS в OMS-сервисах для origin Swagger UI;
- опубликуйте Swagger UI через тот же host/Gateway, что и API;
- используйте Postman collection для выполнения запросов без браузерных CORS-ограничений.

Ops UI на `http://localhost:8089` по умолчанию не получит CORS: политика `oms-web-cors` применяется только к `oms-api` и `oms-api-anonymous`. Чтобы включить `Try it out` для ops, добавьте `oms-ops` в `targetRefs` и `http://localhost:8089` в `allowOrigins`.

В текущих манифестах CORS включен в Gateway API `SecurityPolicy` для локального Swagger UI:

```powershell
kubectl apply -f platform/k8s/gateway/securitypolicy-cors.yaml
```

После применения проверьте наличие CORS headers для public API:

```powershell
curl.exe -i -H "Origin: http://localhost:8088" http://api.oms.test/health
```

В ответе должен быть заголовок:

```text
Access-Control-Allow-Origin: http://localhost:8088
```

## Рекомендуемый workflow

1. Меняйте API-контракт в service-owned `OMS*/api/openapi.yaml`.
2. При необходимости обновляйте `api_resource_registry.yaml` или `spec-sources.yaml`.
3. Пересобирайте bundles и Postman collections: `python platform/scripts/generate_openapi_bundles.py`.
4. Проверяйте JSON через `python -m json.tool` и запускайте `python platform/scripts/validate_api_registry.py`.
5. Обновляйте Swagger UI: в Docker-варианте достаточно refresh браузера; в kind-варианте заново примените ConfigMap и выполните `kubectl rollout restart deployment/oms-swagger-ui -n oms`.
6. Импортируйте обновленные public/ops OpenAPI и Postman файлы при необходимости.
