# Swagger UI update guide

Эта инструкция описывает, как опубликовать `platform/contracts/openapi_oms_public.json` и `platform/contracts/openapi_oms_ops.json` в Swagger UI и как обновлять контракты после изменения сервисных спецификаций.

## Какой вариант выбрать

Swagger UI можно запустить двумя способами: Docker-контейнером на хосте или Deployment в kind. По умолчанию оба варианта открываются на `http://localhost:8088` и используют одну CORS-политику.

| Критерий | Docker | kind |
|---|---|---|
| Основное назначение | Ежедневная работа с контрактом | Проверка кластерного манифеста, демонстрация |
| Нужен кластер | Нет | Да |
| Обновление спецификации | Изменить файл и обновить страницу | Применить ConfigMap и выполнить `rollout restart` |
| Время жизни | Пока работает Docker; с `--restart unless-stopped` переживает перезапуск Docker | Пока работают pod и `kubectl port-forward` |
| Основной вариант | Да | Нет |

Docker-вариант выбирайте по умолчанию. Kind-вариант нужен, когда требуется проверить именно кластерный Deployment/ConfigMap. CORS он не упрощает: браузер по-прежнему открывает `http://localhost:8088`, а API вызывает на `http://api.oms.test` или `http://ops.oms.test`.

## Файлы

- `platform/contracts/api_resource_registry.yaml` - реестр семейств, владельцев и exposure plane.
- `platform/contracts/openapi_oms_public.json` - собранный public bundle.
- `platform/contracts/openapi_oms_ops.json` - собранный ops bundle.
- `platform/scripts/generate_openapi_bundles.py` - сборка из service-owned `api/openapi.yaml`.

Public Swagger UI использует `servers: https://api.oms.it-spectr.com`, Ops Swagger UI — `https://ops.oms.it-spectr.com`. Для Dev/Kind запускайте генератор с `--local`: серверы станут `http://api.oms.test` и `http://ops.oms.test`. Health endpoints `/health`, `/health/live` и `/health/ready` не версионируются.

## Вариант 1: Docker

Основной вариант для ежедневной работы. Swagger UI не входит в быстрый сценарий Kubernetes, контейнер запускается отдельно из корня проекта `D:\ProjectsDocker\extrawork`.

Нужен Docker Desktop с доступом к диску `D:`. Если диск не подключен в настройках Docker Desktop, контейнер запустится, но спецификация не загрузится.

Удалить старый контейнер, если он остался:

```powershell
docker rm -f oms-swagger-ui 2>$null
```

Запустить контейнер в фоне с автозапуском после старта Docker с `--restart unless-stopped` и без `--rm`:

```powershell
docker rm -f oms-swagger-ui 2>$null
docker run -d --name oms-swagger-ui --restart unless-stopped `
  -p 8088:8080 `
  -e SWAGGER_JSON=/spec/platform/contracts/openapi_oms_microservices.json `
  -v "D:\ProjectsDocker\extrawork:/spec" `
  swaggerapi/swagger-ui:v5.17.14
```
Если нужно удалять контейнер после его остановки, добавьте в параметры запуска `--rm`.

```powershell
docker run -d --rm `
  --name oms-swagger-ui `
  -p 8088:8080 `
  -e SWAGGER_JSON=/spec/platform/contracts/openapi_oms_microservices.json `
  -v "D:\ProjectsDocker\extrawork:/spec" `
  swaggerapi/swagger-ui:v5.17.14
```

`--rm` удаляет контейнер при остановке и несовместим с `--restart`.

Проверить, что контейнер запущен и порт слушается:

```powershell
docker ps --filter "name=oms-swagger-ui"
curl.exe -I http://localhost:8088/
```

Ожидаемо: статус `Up`, проброс `0.0.0.0:8088->8080/tcp`, ответ `HTTP/1.1 200 OK`.

Открыть:

```text
http://localhost:8088/
```

Если страница не открылась:

```powershell
docker logs oms-swagger-ui
Get-NetTCPConnection -LocalPort 8088 -State Listen
```

Частые причины: контейнер завершился (`docker logs`), порт `8088` занят (в том числе `kubectl port-forward` из kind-варианта), Docker Desktop не запущен, в `-v` указан не тот каталог или диск `D:` не подключен к Docker Desktop. При неверном mount страница откроется, но спецификация не загрузится: проверить `curl.exe -I http://localhost:8088/openapi_oms_microservices.json`.

Важно: Docker-образ `swaggerapi/swagger-ui` открывается в корне `/`. URL вида `http://localhost:8088/docs` для этого контейнера не используется. `/docs` - это URL встроенной документации FastAPI-сервиса, если конкретный сервис запущен напрямую.

Если нужен порт `8001`, запустите отдельный контейнер с другим port mapping:

```powershell
docker rm -f oms-swagger-ui-8001 2>$null
docker run -d --rm `
  --name oms-swagger-ui-8001 `
  -p 8001:8080 `
  -e SWAGGER_JSON=/spec/platform/contracts/openapi_oms_microservices.json `
  -v "D:\ProjectsDocker\extrawork:/spec" `
  swaggerapi/swagger-ui:v5.17.14
```

Тогда открывать:

```text
http://localhost:8001/
```

Порт `8001` не входит в `allowOrigins` политики `oms-web-cors`, поэтому `Try it out` с этого адреса будет заблокирован CORS. Добавьте `http://localhost:8001` в `platform/k8s/gateway/securitypolicy-cors.yaml` и примените политику заново.

## Обновление Swagger UI после изменения OpenAPI

1. Измените `platform/contracts/openapi_oms_microservices.json`.

2. Проверьте JSON:

```powershell
python -m json.tool platform/contracts/openapi_oms_microservices.json > $null
```

3. Обновите Postman collection, если она используется:

```powershell
python platform/scripts/generate_postman_collection.py
```

4. Проверьте Postman collection:

```powershell
python -m json.tool platform/contracts/postman_oms_microservices_collection.json > $null
```

5. Обновите страницу Swagger UI в браузере.

Если Swagger UI запущен через Docker с volume mount, файл читается из текущей рабочей директории. Обычно достаточно обновить страницу браузера.

Если браузер показывает старую схему, выполните hard refresh:

```text
Ctrl+F5
```

Если это не помогло, перезапустите контейнер Swagger UI.

## Создание Postman collection с нуля

Если нужно пересоздать Postman collection только из OpenAPI:

```powershell
python platform/scripts/generate_postman_collection.py `
  --from-scratch `
  --openapi platform/contracts/openapi_oms_microservices.json `
  --output platform/contracts/postman_oms_microservices_collection.json
```

Важно: режим `--from-scratch` не сохраняет ручные Postman scripts, custom examples и mock responses. Для обычной работы используйте overlay-режим:

```powershell
python platform/scripts/generate_postman_collection.py
```

## Авторизация в Swagger UI

Для endpoints с JWT:

1. Выполните request получения токена в `OMS1 Auth Service`.
2. Скопируйте `access_token`.
3. Нажмите `Authorize` в Swagger UI.
4. Введите токен в формате:

```text
Bearer <access_token>
```

5. Нажмите `Authorize`.

## Базовый URL в Swagger UI

В OpenAPI задан один server:

- `http://oms.local`

Перед `Try it out` отдельный сервис выбирать не нужно: Gateway маршрутизирует `/v1/...` по доменному префиксу.

Для локального kind/Gateway убедитесь, что в `hosts` есть запись:

```text
127.0.0.1 oms.local
```

`Try it out` обращается к Gateway на host-порту 80. В kind этот порт проброшен на NodePort 30080 при создании кластера. Если кластер создан без `extraPortMappings`, `http://oms.local` не заработает; кластер нужно пересоздать по `K8S_FULL_SETUP.md`. Host-порт 80 должен быть свободен.

## Вариант 2: запуск в kind

Этот вариант не публикует Swagger UI через Gateway: страница доступна только через `port-forward`. Он нужен для проверки кластерного Deployment/ConfigMap или демонстрации, а не для ежедневного обновления контракта. Готового манифеста в `platform/k8s` нет, используйте YAML ниже.

Команды ниже выполняются из корня проекта `D:\ProjectsDocker\extrawork`. Из каталога `platform` путь к спецификации будет `contracts/openapi_oms_microservices.json`.

Если Docker-вариант уже занимает `localhost:8088`, остановите контейнер `oms-swagger-ui` или выберите другой порт. Для другого порта придется добавить новый origin в CORS-политику.

Создайте или обновите ConfigMap со спецификацией:

```powershell
kubectl create configmap oms-openapi `
  --from-file=platform/contracts/openapi_oms_microservices.json `
  -n oms `
  --dry-run=client `
  -o yaml | kubectl apply -f -
```

ConfigMap имеет лимит 1 MiB. Текущая спецификация занимает около 170 KiB, запас есть.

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
              value: /openapi/openapi_oms_microservices.json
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

После обновления ConfigMap перезапустите pod, чтобы Swagger UI гарантированно увидел новую спецификацию:

```powershell
kubectl rollout restart deployment/oms-swagger-ui -n oms
kubectl rollout status deployment/oms-swagger-ui -n oms
```

Для локального доступа к странице Swagger UI без публикации через Gateway используйте port-forward. API при этом по-прежнему вызывается через `http://oms.local`, поэтому CORS-политика остается нужной:

```powershell
kubectl port-forward service/oms-swagger-ui 8088:80 -n oms
```

Port-forward работает, пока открыт терминал. После `Ctrl+C` или перезапуска pod страница станет недоступна.

Откройте:

```text
http://localhost:8088
```

Если порт `8088` занят Docker-вариантом, остановите контейнер `oms-swagger-ui`. Другой хост-порт потребует добавить новый origin в `securitypolicy-cors.yaml`.

## CORS для try it out

Swagger UI выполняет `Try it out` из браузера. Если Swagger UI открыт на `http://localhost:8088`, а API вызывается на `http://oms.local`, браузер может заблокировать запрос из-за CORS.

Оба варианта, Docker и kind с `port-forward`, открываются на `http://localhost:8088`, поэтому для них действует одна и та же CORS-политика. Перенос Swagger UI в kind сам по себе CORS не отключает: запросы к API по-прежнему идут с origin `http://localhost:8088` на `http://oms.local`.

Типичный симптом в Swagger UI:

```text
Undocumented
TypeError: NetworkError when attempting to fetch resource.
```

Если изучение схемы работает, но `Try it out` падает с CORS-ошибкой, используйте один из вариантов:

- включите CORS в OMS-сервисах для origin Swagger UI;
- опубликуйте Swagger UI через тот же host/Gateway, что и API;
- используйте Postman collection для выполнения запросов без браузерных CORS-ограничений.

Публикация Swagger UI на отдельном хосте, например `swagger.oms.local`, потребует добавить этот origin в `allowOrigins`. Если открыть Swagger UI на `http://oms.local` через Gateway, запросы к `http://oms.local/oms1` станут same-origin и CORS не понадобится.

В текущих манифестах CORS включен в Gateway API `SecurityPolicy` для локального Swagger UI:

```powershell
kubectl apply -f platform/k8s/gateway/securitypolicy-cors.yaml
```

После применения проверьте наличие CORS headers:

```powershell
curl.exe -i -H "Origin: http://localhost:8088" http://oms.local/oms1/health/live
```

В ответе должен быть заголовок:

```text
Access-Control-Allow-Origin: http://localhost:8088
```

## Рекомендуемый workflow

1. Меняйте API-контракт в `platform/contracts/openapi_oms_microservices.json`.
2. Проверяйте JSON через `python -m json.tool`.
3. Запускайте `python platform/scripts/generate_postman_collection.py`.
4. Обновляйте Swagger UI: в Docker-варианте достаточно refresh браузера; в kind-варианте заново примените ConfigMap и выполните `kubectl rollout restart deployment/oms-swagger-ui -n oms`.
5. Импортируйте обновленные OpenAPI/Postman файлы в Postman при необходимости.
