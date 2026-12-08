# Node-RED: Установка и подключение к kind

## Назначение

Документ описывает установку Node-RED в Docker, подключение контейнера к сети kind-кластера `oms-cluster` и настройку узла `amqp-broker` для RabbitMQ из namespace `oms`.

Результат: Node-RED читает наблюдательные очереди `*.node-red` из `platform/k8s/node_red/Node-RED_flow_RabbitMQ_OMS.json` и не конкурирует с воркерами OMS за рабочие очереди.

## Предусловия

- Docker Desktop запущен.
- kind-кластер `oms-cluster` создан, текущий context `kind-oms-cluster`.
- RabbitMQ развернут в namespace `oms` (`platform/k8s/rabbitmq-dev.yaml`).
- Порт `1880` на хосте свободен.
- Известны креды RabbitMQ: `oms` / `oms` (значения `RABBITMQ_DEFAULT_USER` и `RABBITMQ_DEFAULT_PASS` из manifest).

Проверить context и кластер:

```powershell
kubectl config current-context
kubectl get nodes
kubectl get pods -n oms
```

## 1. Установка Node-RED

```powershell
docker run -d -p 1880:1880 -v node_red_data:/data --name mynodered nodered/node-red
```

Проверить контейнер:

```powershell
docker ps --filter name=mynodered
```

UI доступен по адресу `http://localhost:1880`.

Volume `node_red_data` хранит flows, credentials и установленные модули. Пересоздание контейнера без удаления volume сохраняет настройки.

## 2. Подключение Node-RED к сети kind

NodePort в kind опубликован на IP узла, то есть на IP контейнера `oms-cluster-control-plane`. Контейнер Node-RED находится в отдельной bridge-сети и по умолчанию этот IP недоступен, поэтому его нужно подключить в сеть `kind`.

```powershell
docker network connect kind mynodered
```

Проверить, что контейнер получил адрес в сети kind:

```powershell
docker inspect mynodered --format='{{json .NetworkSettings.Networks}}'
```

В выводе должен появиться блок `kind` с полем `IPAddress` вида `172.18.0.2`.

Проверить имя сети, если подключение не проходит:

```powershell
docker network ls | Select-String kind
```

`docker restart mynodered` сохраняет подключение к сети. Повторно выполнять `docker network connect` нужно только после удаления и создания контейнера заново.

## 3. Определение IP и порта для amqp-broker

### 3.1. IP узла kind

```powershell
docker inspect oms-cluster-control-plane --format='{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}'
```

Пример вывода:

```text
172.18.0.2
```

IP зависит от стенда и меняется после пересоздания кластера. Значение нельзя считать постоянным: перед настройкой его нужно получать этой командой.

### 3.2. NodePort сервиса RabbitMQ

```powershell
kubectl get svc rabbitmq -n oms
```

Пример вывода:

```text
NAME       TYPE       CLUSTER-IP      EXTERNAL-IP   PORT(S)                          AGE
rabbitmq   NodePort   10.96.105.49   <none>        5672:32124/TCP,15672:31252/TCP   89m
```

Для узла `amqp-broker` нужен NodePort AMQP — `32124`. Порт `5672` действует только внутри кластера (ClusterIP) и из контейнера Node-RED недоступен.

| Параметр      | Откуда берется                               | Пример       |
| ------------- | -------------------------------------------- | ------------ |
| Host          | IP контейнера `oms-cluster-control-plane`    | `172.18.0.2` |
| Port          | NodePort сервиса `rabbitmq`, порт AMQP       | `32124`      |
| Management UI | NodePort сервиса `rabbitmq`, порт management | `31252`      |

## 4. Перевод сервиса RabbitMQ с ClusterIP на NodePort

Manifest `platform/k8s/rabbitmq-dev.yaml` создает Service с типом `NodePort` и закрепленными портами `32124` и `31252`. Для доступа из Node-RED нужен именно `NodePort`: если стенд создан старой версией manifest, сервис может остаться `ClusterIP`, и его нужно переключить.

Тип `NodePort` задается у Service `rabbitmq`, а не у Deployment или pod. Сам pod продолжает слушать `5672` внутри кластера, меняется только способ публикации порта на узле kind.

Проверить текущий тип:

```powershell
kubectl get svc rabbitmq -n oms
```

Если в колонке `TYPE` указан `ClusterIP`, переключить сервис:

```powershell
kubectl patch svc rabbitmq -n oms --type=merge -p '{"spec":{"type":"NodePort"}}'
```

При таком patch Kubernetes назначит NodePort автоматически, и значения могут отличаться от `32124` и `31252`. Чтобы закрепить порты, совпадающие с flow-файлом и документацией, использовать явный patch:

```powershell
kubectl patch svc rabbitmq -n oms --type=merge -p '{"spec":{"type":"NodePort","ports":[{"name":"amqp","port":5672,"targetPort":5672,"nodePort":32124},{"name":"management","port":15672,"targetPort":15672,"nodePort":31252}]}}'
```

Проверка:

```powershell
kubectl get svc -A
kubectl get svc rabbitmq -n oms
```

Ожидаемый результат для `rabbitmq`:

```text
NAME       TYPE       CLUSTER-IP      EXTERNAL-IP   PORT(S)                          AGE
rabbitmq   NodePort   10.96.105.49   <none>        5672:32124/TCP,15672:31252/TCP   89m
```

`kubectl get svc -A` показывает все сервисы кластера: по нему удобно убедиться, что `rabbitmq` в namespace `oms` имеет тип `NodePort`, а не `ClusterIP`.

Важно: тип и порты закреплены в manifest, поэтому повторный `kubectl apply -f platform/k8s/rabbitmq-dev.yaml` сохраняет `NodePort`:

```yaml
spec:
  type: NodePort
  selector:
    app: rabbitmq
  ports:
    - name: amqp
      port: 5672
      targetPort: 5672
      nodePort: 32124
    - name: management
      port: 15672
      targetPort: 15672
      nodePort: 31252
```

После apply проверить результат командой `kubectl get svc rabbitmq -n oms`.

## 5. Установка модуля AMQP

Flow использует модуль `@meowwolf/node-red-contrib-amqp` версии `2.4.2`. После установки в палитре появляется тип узла `amqp-broker`, поэтому модуль ставится до настройки подключения к RabbitMQ.

Через UI: Menu → Manage palette → Install → `@meowwolf/node-red-contrib-amqp`.

Через CLI:

```powershell
docker exec mynodered npm install --prefix /data @meowwolf/node-red-contrib-amqp@2.4.2
docker restart mynodered
```

Проверка:

```powershell
docker exec mynodered ls /data/node_modules/@meowwolf
```

ожидаемо:

```
node-red-contrib-amqp
```

## 6. Импорт flow

1. Menu → Import.
2. Выбрать `platform/k8s/node_red/Node-RED_flow_RabbitMQ_OMS.json`.
3. Import → **Replace**.

Flow содержит собственный конфигурационный узел `RabbitMQ OMS Broker` (тип `amqp-broker`, id `RabbitMQ_OMS_Fresh`), на который ссылаются все узлы `amqp-in` и `amqp-out`. Поэтому сначала импортируется flow, а брокер настраивается уже после импорта, в разделе 7. Отдельно созданный узел `amqp-broker` с другим id узлами flow использоваться не будет.

Replace нужен потому, что идентификаторы узлов совпадают с предыдущей версией flow. Импорт без замены создаст второй набор потребителей на те же очереди.

Deploy пока не нажимать: в файле flow у брокера указан устаревший `host` (`172.21.0.2`) и нет credentials, узлы всё равно не подключатся.

## 7. Настройка узла amqp-broker

После импорта открыть в Node-RED configuration node `RabbitMQ OMS Broker` (тип `amqp-broker`) и задать значения:

| Поле         | Значение                              |
| ------------ | ------------------------------------- |
| Host         | IP из шага 3.1, например `172.18.0.2` |
| Port         | `32124` (NodePort AMQP из шага 3.2)   |
| Virtual Host | `/`                                   |
| TLS          | выключен                              |
| Username     | `oms`                                 |
| Password     | `oms`                                 |

Обязательные условия:

- `Virtual Host` должен быть ровно `/`. Пустое значение или другой vhost приводят к ошибке `ACCESS_REFUSED`.
- `Port` — это NodePort (`32124`), а не `5672`.
- `Host` в файле flow устаревший (`172.21.0.2`), его нужно заменить на текущий IP узла kind из шага 3.1.
- Логин и пароль хранятся в `flows_cred.json` и не экспортируются вместе с flow: при первом импорте поля Username и Password пустые, их нужно ввести заново. При повторном импорте с тем же id credentials могут сохраниться - тогда проверить, что подставляются нужные.
- Host и Port меняются при пересоздании kind-кластера, поэтому перед запуском их проверяют командами из шага 3.

После настройки нажать Deploy. Узлы `amqp-in` сами объявляют очереди и привязывают их к exchange:

- `oms4.email.send.node-red` → `oms.commands`, ключ `email.send`;
- `problem-events.reprocess.node-red` → `problem-events.reprocess.exchange`, ключ `problem-events.reprocess`;
- `problem-events.reprocess.manual.node-red` → `problem-events.reprocess.exchange`, ключ `problem-events.reprocess.manual`.

Рабочие очереди `oms4.email.send`, `problem-events.reprocess` и `problem-events.reprocess.manual` остаются у воркеров OMS: `oms4-email-worker` и `oms3-problem-event-worker`. OMS4 использует очереди с суффиксом `.oms4`, чтобы не конкурировать с OMS3 за одни и те же сообщения.

## 8. Проверка

### 8.1. Сервис RabbitMQ

```powershell
kubectl get svc -A
kubectl get svc rabbitmq -n oms
```

### 8.2. Очереди и потребители

```powershell
kubectl exec -n oms deploy/rabbitmq -- rabbitmqctl -q list_queues name consumers messages
```

Ожидаемо:

| Очередь                                    | Consumers             |
| ------------------------------------------ | --------------------- |
| `oms4.email.send`                          | 1 (oms4-email-worker) |
| `oms4.email.send.dlq`                      | 1 (Node-RED)          |
| `oms4.email.send.node-red`                 | 1 (Node-RED)          |
| `problem-events.reprocess`                 | 1 (oms3)              |
| `problem-events.reprocess.manual`          | 1 (oms3)              |
| `problem-events.reprocess.oms4`            | 1 (oms4)              |
| `problem-events.reprocess.manual.oms4`     | 1 (oms4)              |
| `problem-events.reprocess.node-red`        | 1 (Node-RED)          |
| `problem-events.reprocess.manual.node-red` | 1 (Node-RED)          |

У retry-очередей `problem-events.retry.*` и `oms4.email.send.retry` consumers равны `0`: сообщения возвращаются в работу по TTL, а не постоянным потребителем.

Если у очередей `*.node-red` consumers равен `2`, в RabbitMQ остались соединения от предыдущего Deploy. Проверка и исправление описаны в разделе 8.3.

### 8.3. Соединения Node-RED с RabbitMQ

```powershell
(kubectl exec -n oms deploy/rabbitmq -- rabbitmqctl -q list_connections client_properties |
  Select-String 'amqplib').Count
```

Ожидаемое значение: `6` — по одному соединению на каждый рабочий amqp-узел (4 × `amqp-in` + 2 × `amqp-out`). Узел `amqp-broker` — configuration node, отдельного соединения он не открывает. Плагин не использует общее соединение на broker.

Если команда возвращает `12`, а у очередей `*.node-red` по два consumer, это не второй экземпляр flow, а старые AMQP-соединения после повторного Deploy: плагин `@meowwolf/node-red-contrib-amqp` не всегда закрывает их при обновлении flow. Перезапустить контейнер и проверить снова:

```powershell
docker restart mynodered
kubectl exec -n oms deploy/rabbitmq -- rabbitmqctl -q list_queues name consumers messages
(kubectl exec -n oms deploy/rabbitmq -- rabbitmqctl -q list_connections client_properties |
  Select-String 'amqplib').Count
```

После перезапуска ожидается `6` соединений и по одному consumer на очередях `*.node-red`. Flow и credentials сохраняются в volume `node_red_data`.

Детализация:

```powershell
kubectl exec -n oms deploy/rabbitmq -- rabbitmqctl -q list_connections name peer_host peer_port state client_properties |
  Select-String 'amqplib' | ForEach-Object { $_.Line }
```

### 8.4. Проверка в UI

- Все `amqp-in` и `amqp-out` показывают статус `Connected`.
- Inject `Test Send Email` дает сообщение `Log: email.send` в debug-панели.
- Inject `Test Reprocess Event` дает сообщение `Log: problem-events` в debug-панели.

Тестовые payload'ы соответствуют контрактам воркеров. Email уходит в MailHog (`SMTP_HOST=mailhog:1025`), реальная почта не отправляется. Reprocess с несуществующим `problem_event_id` оставляет в логе воркера запись `Failed to reprocess problem event`; это ожидаемо для тестового UUID.

### 8.5. RabbitMQ management UI

```text
http://172.18.0.2:31252
```

Логин `oms`, пароль `oms`. IP и порт подставляются из шага 3.

Альтернатива без NodePort:

```powershell
kubectl port-forward -n oms svc/rabbitmq 15672:15672
```

UI будет доступен по `http://localhost:15672`.

## 9. Troubleshooting

| Симптом                                                 | Причина                                                                | Решение                                                                                             |
| ------------------------------------------------------- | ---------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| `connect ECONNREFUSED 172.18.0.2:32124`                 | Контейнер не в сети kind, неверный IP или сервис имеет тип `ClusterIP` | Повторить `docker network connect kind mynodered`, проверить IP и `kubectl get svc rabbitmq -n oms` |
| `ACCESS_REFUSED - Login was refused`                    | Неверные логин, пароль или vhost                                       | Проверить `oms` / `oms` и `Virtual Host = /`                                                        |
| `NOT_FOUND - no queue '...node-red'`                    | Flow не задеплоен или узлы `amqp-in` в ошибке                          | Deploy flow, проверить статусы узлов и лог контейнера                                               |
| Сообщения не появляются в debug                         | Node-RED читает рабочую очередь или включен фильтр debug-панели        | Проверить имена очередей (`*.node-red`) и фильтр `all nodes` / `all`                                |
| `406 PRECONDITION_FAILED`                               | Очередь уже существует с другими аргументами                           | Удалить конфликтующую очередь или привести аргументы к существующим                                 |
| После пересоздания контейнера нет связи                 | Потеряно подключение к сети kind                                       | Выполнить `docker network connect kind mynodered`                                                   |
| `amqplib` соединений `12`, у `*.node-red` по 2 consumer | Повторный Deploy оставил старые AMQP-соединения плагина                | Перезапустить `docker restart mynodered` и повторить проверку раздела 8.3                           |
| NodePort отличается от `32124`                          | Порты назначены автоматически                                          | Выполнить patch с явными `nodePort` из шага 4                                                       |

Лог Node-RED:

```powershell
docker logs mynodered --tail 100
```

## 10. Значения текущего стенда

| Параметр                 | Значение                                                |
| ------------------------ | ------------------------------------------------------- |
| kind-кластер             | `oms-cluster`                                           |
| Docker network           | `kind`                                                  |
| Control-plane container  | `oms-cluster-control-plane`                             |
| Node-RED                 | `nodered/node-red` 5.0.10, container `mynodered`        |
| IP для amqp-broker       | `172.18.0.2`                                            |
| AMQP NodePort            | `32124`                                                 |
| Management NodePort      | `31252`                                                 |
| Virtual Host             | `/`                                                     |
| RabbitMQ user / password | `oms` / `oms`                                           |
| Node-RED UI              | `http://localhost:1880`                                 |
| Flow                     | `platform/k8s/node_red/Node-RED_flow_RabbitMQ_OMS.json` |

Панель problem events в эту таблицу не входит: она использует другой flow и устанавливается после Node-RED по `platform/docs/NODE_RED_PROBLEM_EVENTS_DASHBOARD.md`.

## 11. Короткий чек-лист

Чек-лист для чистой установки. На существующем контейнере шаги `docker run` и `docker network connect` пропускаются.

```powershell
docker run -d -p 1880:1880 -v node_red_data:/data --name mynodered nodered/node-red
docker network connect kind mynodered
docker exec mynodered npm install --prefix /data @meowwolf/node-red-contrib-amqp@2.4.2
docker restart mynodered
docker inspect oms-cluster-control-plane --format='{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}'
kubectl patch svc rabbitmq -n oms --type=merge -p '{"spec":{"type":"NodePort","ports":[{"name":"amqp","port":5672,"targetPort":5672,"nodePort":32124},{"name":"management","port":15672,"targetPort":15672,"nodePort":31252}]}}'
kubectl get svc -A
kubectl get svc rabbitmq -n oms
kubectl exec -n oms deploy/rabbitmq -- rabbitmqctl -q list_queues name consumers messages
```

Далее: импорт flow с Replace (раздел 6), затем `amqp-broker` → Host из `docker inspect`, Port `32124`, Virtual Host `/`, TLS off, `oms` / `oms` (раздел 7), затем Deploy.

## 12. Problem events dashboard

Панель problem events — отдельный flow для Dashboard 2.0. Она не использует RabbitMQ: в её flow нет узлов `amqp-in` и `amqp-broker`, поэтому RabbitMQ flow, broker `RabbitMQ_OMS_Fresh` и RabbitMQ credentials для неё не нужны.

Панели нужны Ops Gateway, заголовок `X-Operational-Role: operations` и запущенные problem event workers OMS3/OMS4. Поэтому её устанавливают после Node-RED (разделы 1-11) и после применения Gateway API.

Установка модуля Dashboard 2.0, импорт `platform/k8s/node_red/Node-RED_dashboard_problem_events.json`, адрес консоли, проверка и troubleshooting описаны в:

`platform/docs/NODE_RED_PROBLEM_EVENTS_DASHBOARD.md`

Порядок: `NODE_RED_KIND_SETUP.md` (разделы 1-11), затем `NODE_RED_PROBLEM_EVENTS_DASHBOARD.md`.

## 13. Полное удаление Node-RED

Контейнер `mynodered` и volume `node_red_data` живут вне kind, поэтому `kind delete cluster` их не удаляет.

Остановить и удалить контейнер:

```powershell
docker stop mynodered
docker rm mynodered 2>$null
```

Удалить volume с flows, credentials и установленными модулями. Операция необратима:

```powershell
docker volume rm node_red_data 2>$null
```

Проверить, что контейнера и volume больше нет:

```powershell
docker ps -a --filter "name=mynodered"
docker volume ls --filter "name=node_red_data"
```

Оба вывода должны быть пустыми. После удаления Node-RED создается заново по разделам 1-2.
