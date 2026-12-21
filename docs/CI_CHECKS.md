# CI-проверки

Минимальный CI-набор для шести репозиториев проекта. Проверки запускаются на pull request и push в `main`; cross-repo сборка bundles запускается по расписанию и вручную.

## Workflows в GitHub

| Репозиторий                 | Файл                                 | Проверка  | Что запускается                                     |
| --------------------------- | ------------------------------------ | --------- | --------------------------------------------------- |
| `oms1-auth-service`         | `.github/workflows/ci.yml`           | `test`    | pytest + сборка Docker                              |
| `oms2-employee-service`     | `.github/workflows/ci.yml`           | `test`    | сборка Docker + тесты Django внутри образа          |
| `oms3-report-service`       | `.github/workflows/ci.yml`           | `test`    | pytest + сборка Docker                              |
| `oms4-notification-service` | `.github/workflows/ci.yml`           | `test`    | pytest + сборка Docker                              |
| `oms5-operations-service`   | `.github/workflows/ci.yml`           | `test`    | pytest с сервисом PostgreSQL + сборка Docker        |
| `oms-platform`              | `.github/workflows/api-contract.yml` | `unit`    | валидация реестра + unit-тесты platform             |
| `oms-platform`              | `.github/workflows/api-bundles.yml`  | `bundles` | генерация cross-repo bundles и проверка расхождений |

`OMS2` запускает тесты в собранном образе, потому что Django GIS требует GDAL. `OMS5` поднимает эфемерный сервис `postgres:16` и запускает integration-тесты PostgreSQL через `OMS5_TEST_DATABASE_URL`.

## Локальное воспроизведение

Запускайте из корня репозитория.

```powershell
# OMS1
python -m pip install -r requirements.txt pytest
python -m pytest -q

# OMS3, OMS4
python -m pip install -r requirements.txt pytest
python -m pytest tests -q

# OMS2
docker build -t oms2:ci .
docker run --rm oms2:ci python manage.py test apps.employees.test_auth tests.test_openapi_people -v 1

# OMS5
docker run -d --name oms5-ci-test-db -e POSTGRES_USER=oms5 -e POSTGRES_PASSWORD=oms5 -e POSTGRES_DB=oms5 -p 127.0.0.1:54329:5432 postgres:16
$env:OMS5_TEST_DATABASE_URL = "postgresql://oms5:oms5@localhost:54329/oms5"
python -m pytest tests -q
Remove-Item Env:OMS5_TEST_DATABASE_URL
docker rm -f oms5-ci-test-db

# Platform
python -m pip install pyyaml pytest jsonschema==4.23.0 rfc3339-validator==0.1.4
python -m pip install -r OMS3/requirements.txt
python platform/scripts/validate_api_registry.py
python -m pytest platform/tests/unit -q
```

## Ручной запуск в GitHub

```powershell
gh workflow run ci.yml --repo xs1za/oms1-auth-service
gh workflow run ci.yml --repo xs1za/oms5-operations-service
gh workflow run api-contract.yml --repo xs1za/oms-platform
gh workflow run api-bundles.yml --repo xs1za/oms-platform
```

`api-bundles` принимает refs для каждого репозитория. Используйте его для проверки согласованных изменений до merge:

```powershell
gh workflow run api-bundles.yml --repo xs1za/oms-platform `
  -f platform_ref=feature/api-domain-versioning-delivery `
  -f oms5_ref=feature/oms5-api-0001-back-0007
```

Workflow клонирует platform в `platform/`, а OMS1–OMS5 в соседние каталоги, затем запускает:

```powershell
python platform/scripts/validate_api_registry.py
python platform/scripts/generate_openapi_bundles.py --local
git -C platform diff --exit-code -- contracts
```

Workflow собирает bundles в локальном режиме, потому что закоммиченные артефакты используют `http://api.oms.test` и `http://ops.oms.test`. Production servers включаются только вручную флагом `--production` и не проверяются ночью.

Падение означает, что закоммиченные public/ops bundles или Postman-коллекции расходятся со спецификациями сервисов.

## Обязательные проверки и защита веток

Включайте защиту веток только после того, как файл workflow появился в `main`. Иначе обязательная проверка никогда не появится, и каждый PR останется заблокированным.

Используйте JSON-тело, потому что `gh api` ненадёжно обрабатывает вложенные массивы через `-f`:

```powershell
@'
{
  "required_status_checks": {
    "strict": true,
    "contexts": ["test"]
  },
  "enforce_admins": false,
  "required_pull_request_reviews": null,
  "restrictions": null,
  "allow_force_pushes": false,
  "allow_deletions": false
}
'@ | Set-Content -LiteralPath C:\Temp\opencode\protection-service.json -Encoding utf8

foreach ($repo in @(
  'oms1-auth-service',
  'oms2-employee-service',
  'oms3-report-service',
  'oms4-notification-service',
  'oms5-operations-service'
)) {
  gh api --method PUT "repos/xs1za/$repo/branches/main/protection" `
    --input C:\Temp\opencode\protection-service.json
}

@'
{
  "required_status_checks": {
    "strict": true,
    "contexts": ["unit"]
  },
  "enforce_admins": false,
  "required_pull_request_reviews": null,
  "restrictions": null,
  "allow_force_pushes": false,
  "allow_deletions": false
}
'@ | Set-Content -LiteralPath C:\Temp\opencode\protection-platform.json -Encoding utf8

gh api --method PUT "repos/xs1za/oms-platform/branches/main/protection" `
  --input C:\Temp\opencode\protection-platform.json
```

Проверка:

```powershell
gh pr checks 20 --repo xs1za/oms5-operations-service
gh pr checks 52 --repo xs1za/oms-platform
gh run list --workflow ci.yml --repo xs1za/oms5-operations-service --limit 5
```

## Kind E2E

Kind E2E остаётся ручным. Нужен локальный кластер Kind, развёрнутые OMS1–OMS5, Gateway, хосты `api.oms.test`/`ops.oms.test`, пароль администратора OMS1 и `OMS2_SERVICE_SECRET`.

Запускайте из корня рабочей копии `D:\ProjectsDocker\extrawork` — каталога, который содержит `platform`, `OMS1`–`OMS5` и `.venv`. Не переходите в `platform\tests\e2e`: путь `platform/tests/e2e/...` оттуда уже не разрешается, а системный Python может не иметь `pytest`.

```powershell
cd D:\ProjectsDocker\extrawork
$env:OMS_API_E2E_KIND = "1"
$env:OMS_API_E2E_BASE_URL = "http://127.0.0.1"
$env:OMS_API_E2E_USERNAME = "admin"
$env:OMS_API_E2E_PASSWORD = "<dev-password>"
$env:OMS_API_E2E_SERVICE_TOKEN = "<OMS2 service token>"
$env:OMS_API_E2E_DISRUPTIVE = "1"
.\.venv\Scripts\python.exe -m pytest platform/tests/e2e/test_public_ops_api_kind.py -q
```

Не добавляйте этот набор в обязательные проверки PR, пока нет self-hosted runner со стабильным кластером Kind. Он медленный и зависит от состояния кластера.

## Примечания

- `api-contract` клонирует OMS3, потому что unit-тесты platform импортируют `app.problem_events`.
- Все репозитории публичные, поэтому `api-bundles` может клонировать их с токеном `GITHUB_TOKEN` по умолчанию.
- Проверкам PR не нужны секреты репозитория.
- `api-bundles` запускается ежедневно в 02:00 UTC и может быть запущен вручную с явными refs.
- Существующий workflow `audit-pipeline.yml` фильтруется по путям и остаётся независимым.
