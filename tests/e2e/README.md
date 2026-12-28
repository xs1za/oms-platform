# OMS5 funnel outbox E2E checks

Проверки потока «готовность исполнителя → предложение → назначение → outbox → Kafka → завершение смены». Сценарии разделены на независимые тесты: падение одного не скрывает результаты остальных.

Тесты не входят в обычный прогон. Без `OMS5_E2E_DOCKER` и `OMS5_E2E_KIND` они пропускаются.

## Состав проверок

Docker (`test_oms5_funnel_outbox_docker.py`):

- контракт `POST /internal/performers/sync` и чтения профиля;
- запрет кампании для неготовых исполнителей, атомарность отказа;
- запрет self-assignment;
- снимок `engagement_type` в назначении;
- отсутствие `token_hash` и `responded_at` в public-ответах;
- запись факта при остановленной Kafka, ретраи, публикация после восстановления;
- факт завершения, отсутствие дублей, устойчивость к рестарту publisher;
- отсутствие фактов для отменённой, незаполненной и авто-закрытой смены;
- проекция из `people.performer.v1`.

Kind (`test_oms5_funnel_outbox_kind.py`) проверяет то же на развёрнутом стенде через реальные OMS1, OMS2, OMS5 и Kafka. Для сценариев принятия оффера тест создаёт реальные Person и PerformerProfile в OMS2, чтобы OMS5 получил booking-state. Kafka читается с offsets, снятых перед тестом, поэтому история топика не влияет на скорость.

## Docker

Стенд поднимается в отдельном compose-проекте: PostgreSQL, Kafka, OMS5, publisher и заглушки OMS1 и OMS2. Заглушка OMS1 выдаёт пользовательский и сервисный токены, заглушка OMS2 отвечает на `booking-state` разрешением на бронирование. События смены и funnel-факты в outbox различаются по topic, поэтому проверки публикации и ретраев идут по `operations.performer.v1`. Порты выбираются свободные, образ получает уникальный тег, после теста контейнеры, volume и образ удаляются.

```powershell
$env:OMS5_E2E_DOCKER = "1"
python -m pytest platform/tests/e2e/test_oms5_funnel_outbox_docker.py -v
```

Compose-переменные `OMS5_E2E_APP_PORT`, `OMS5_E2E_DB_PORT`, `OMS5_E2E_IMAGE`, `OMS5_E2E_SERVICE_TOKEN`, `OMS5_E2E_INTERNAL_TOKEN` и `OMS5_E2E_OPERATOR_PERSON_ID` выставляет fixture. Вручную compose запускать не нужно.

## Kind

Kind-тест не собирает и не разворачивает образ. Стенд готовится заранее:

```powershell
docker build -t oms5:latest OMS5
kind load docker-image oms5:latest --name oms-cluster
kubectl -n oms rollout restart deploy/oms5
kubectl -n oms rollout status deploy/oms5
```

Тест обращается к OMS5, OMS1 и OMS2 напрямую через port-forward: внутренние маршруты и `/auth/verify` не публикуются через Gateway. Запустите в отдельных терминалах и оставьте открытыми:

```powershell
kubectl -n oms port-forward svc/oms5 8005:80
kubectl -n oms port-forward svc/oms1 8001:80
kubectl -n oms port-forward svc/oms2 8002:80
```

Перед запуском проверьте Secret. В `oms5-secret` должны быть ключи `OMS2_SERVICE_SECRET` и `OMS5_INTERNAL_SERVICE_SECRET`, в `oms3-secret` — `OMS5_INTERNAL_SERVICE_SECRET`. Раздел 3.8 `platform/docs/K8S_FULL_SETUP.md` создает их при развертывании.

Запуск:

```powershell
$env:OMS5_E2E_KIND = "1"
$env:OMS5_E2E_KIND_OPERATOR_PASSWORD = "<пароль QA-оператора>"
python -m pytest platform/tests/e2e/test_oms5_funnel_outbox_kind.py -v
```

Пароль не хранится в репозитории. Без `OMS5_E2E_KIND_OPERATOR_PASSWORD` тест пропускается.

Тест создаёт собственные `clients`, `performers`, `shifts`, `offers` и `assignments`, а для сценариев принятия оффера также Person и PerformerProfile в OMS2. После каждого теста удаляются созданные строки OMS5, включая `operations_outbox`, inbox и состояние consumer-а; созданные в OMS2 Person и PerformerProfile остаются на dev-стенде. Запускать только на dev-стенде.

Если локальные порты `8005`, `8001` или `8002` заняты, задайте адреса явно:

```powershell
$env:OMS5_E2E_KIND_APP_URL = "http://127.0.0.1:<порт OMS5>"
$env:OMS5_E2E_KIND_OMS1_URL = "http://127.0.0.1:<порт OMS1>"
$env:OMS5_E2E_KIND_OMS2_URL = "http://127.0.0.1:<порт OMS2>"
```

## Переменные

| Переменная | Назначение | Значение по умолчанию |
| --- | --- | --- |
| `OMS5_E2E_DOCKER` | Включает Docker-тесты | выключен |
| `OMS5_E2E_KIND` | Включает Kind-тесты | выключен |
| `OMS5_E2E_KIND_NAMESPACE` | Namespace стенда | `oms` |
| `OMS5_E2E_KIND_APP_URL` | База OMS5 через port-forward | `http://127.0.0.1:8005` |
| `OMS5_E2E_KIND_OMS1_URL` | База OMS1 через port-forward | `http://127.0.0.1:8001` |
| `OMS5_E2E_KIND_OMS2_URL` | База OMS2 через port-forward | `http://127.0.0.1:8002` |
| `OMS5_E2E_KIND_DEPLOYMENT` | Deployment OMS5 | `oms5` |
| `OMS5_E2E_KIND_DB_DEPLOYMENT` | Deployment PostgreSQL OMS5 | `oms5-postgres` |
| `OMS5_E2E_KIND_KAFKA_POD` | Pod Kafka | `kafka-0` |
| `OMS5_E2E_KIND_KAFKA_BOOTSTRAP` | Bootstrap Kafka внутри кластера | `kafka:9092` |
| `OMS5_E2E_KIND_OPERATOR_USERNAME` | QA-оператор OMS1 | `qa.operator.1` |
| `OMS5_E2E_KIND_OPERATOR_PASSWORD` | Пароль QA-оператора | обязателен |
| `OMS5_E2E_KIND_SERVICE_SECRET_NAME` | Secret с токеном OMS2 | `oms1-secret` |
| `OMS5_E2E_KIND_SERVICE_SECRET_KEY` | Ключ токена OMS2 | `OMS2_SERVICE_SECRET` |
| `OMS5_E2E_KIND_INTERNAL_SECRET_NAME` | Secret с internal-токеном | `oms5-secret` |
| `OMS5_E2E_KIND_INTERNAL_SECRET_KEY` | Ключ internal-токена | `OMS5_INTERNAL_SERVICE_SECRET` |

## Маркеры

```powershell
python -m pytest platform/tests/e2e -m e2e -v
python -m pytest platform/tests/e2e -m e2e_docker -v
python -m pytest platform/tests/e2e -m e2e_kind -v
```

## Когда запускать

Правило выбора прогона описано в `AGENTS.md` в корне workspace. По команде «протестировать» агент оценивает пользу E2E и указывает в отчёте, включён сценарий или нет. Docker E2E подходит для nightly и проверки изменений в OMS5. Kind E2E нужен для k8s, Gateway, секретов и межсервисной связки.
