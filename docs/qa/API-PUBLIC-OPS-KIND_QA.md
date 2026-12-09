# QA: public and ops API on Kind

Проверка подтверждает маршрутизацию public и ops API через Envoy Gateway, разделение hosts, JWT validation и сохранение cached JWKS при недоступном OMS1.

## Prerequisites

- Kind cluster `oms-cluster` с Gateway, OMS1-OMS5 и Node-RED.
- OMS1 настроен на RS256 и публикует `/.well-known/jwks.json`.
- Gateway routes `api.oms.test` и `ops.oms.test` имеют `Programmed=True`, `Accepted=True`, `ResolvedRefs=True`.
- В hosts добавлены `127.0.0.1 api.oms.test` и `127.0.0.1 ops.oms.test`.
- Dev credentials передаются только через environment.

## Run

```powershell
$env:OMS_API_E2E_KIND = "1"
$env:OMS_API_E2E_BASE_URL = "http://127.0.0.1"
$env:OMS_API_E2E_USERNAME = "admin"
$env:OMS_API_E2E_PASSWORD = "<dev-password>"
$env:OMS_API_E2E_SERVICE_TOKEN = "<OMS2 service token>"  # optional

python -m pytest platform/tests/e2e/test_public_ops_api_kind.py -q
```

Ожидаемо: обязательные проверки passed. Тест warm JWKS пропускается без `OMS_API_E2E_DISRUPTIVE=1`, а проверка публичного performer route с двумя токенами (ожидается `404`) — без `OMS_API_E2E_SERVICE_TOKEN`.

## Disruptive JWKS check

Тест временно останавливает OMS1, проверяет запрос с ранее выданным JWT и возвращает deployment в исходное состояние.

```powershell
$env:OMS_API_E2E_DISRUPTIVE = "1"
python -m pytest platform/tests/e2e/test_public_ops_api_kind.py -q
```

Ожидаемо: все обязательные проверки passed; если задан `OMS_API_E2E_SERVICE_TOKEN`, выполняется и проверка, что публичный performer route с JWT и service token возвращает `404`.

## Coverage

- public и ops hosts не маршрутизируют чужие paths;
- `/v1/internal/*`, `/v1/external/*`, `/v1/auth/verify` и `/oms2/health` не доступны на API host;
- `/v1/performers/sync` и `/v1/performers/by-person/*` не вызывают внутренние handlers OMS5 на API host;
- `/v1/performers/{performerId}` удалён из public API и возвращает `404` на API host;
- anonymous login и shift-offer capability route доходят до backend;
- unknown shift-offer token возвращает `detail.code=offer_token_not_found`;
- OMS3 и OMS4 problem-events доступны только на ops host;
- missing и invalid JWT дают `401`;
- People, work periods, report tasks, notifications, shifts, clients и timesheets доходят до назначенных backend-ов;
- preflight защищённого маршрута разрешает `X-Service-Token`;
- cached JWKS принимает unexpired token при остановленном OMS1; тест сам прогревает кэш до остановки OMS1.

## Limits

- Тесты не направляются на Staging или Production.
- Live customer records не используются.
- Node-RED UI и OIDC не входят в этот suite.
