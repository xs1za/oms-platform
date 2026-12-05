# CI checks

Минимальный CI-набор для шести репозиториев проекта. Проверки запускаются на pull request и push в `main`; cross-repo сборка bundles запускается по расписанию и вручную.

## Workflows

| Repository | File | Check | What runs |
| --- | --- | --- | --- |
| `oms1-auth-service` | `.github/workflows/ci.yml` | `test` | pytest + Docker build |
| `oms2-employee-service` | `.github/workflows/ci.yml` | `test` | Docker build + Django tests inside the image |
| `oms3-report-service` | `.github/workflows/ci.yml` | `test` | pytest + Docker build |
| `oms4-notification-service` | `.github/workflows/ci.yml` | `test` | pytest + Docker build |
| `oms5-operations-service` | `.github/workflows/ci.yml` | `test` | pytest with PostgreSQL service + Docker build |
| `oms-platform` | `.github/workflows/api-contract.yml` | `unit` | registry validation + platform unit tests |
| `oms-platform` | `.github/workflows/api-bundles.yml` | `bundles` | cross-repo bundle generation and drift check |

`OMS2` runs tests in the built image because Django GIS requires GDAL. `OMS5` starts an ephemeral `postgres:16` service and runs PostgreSQL integration tests through `OMS5_TEST_DATABASE_URL`.

## Local reproduction

Run from the repository root.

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
python -m pip install pyyaml pytest
python -m pip install -r OMS3/requirements.txt
python platform/scripts/validate_api_registry.py
python -m pytest platform/tests/unit -q
```

## Manual runs

```powershell
gh workflow run ci.yml --repo xs1za/oms1-auth-service
gh workflow run ci.yml --repo xs1za/oms5-operations-service
gh workflow run api-contract.yml --repo xs1za/oms-platform
gh workflow run api-bundles.yml --repo xs1za/oms-platform
```

`api-bundles` accepts refs for every repository. Use it to check a coordinated change before merge:

```powershell
gh workflow run api-bundles.yml --repo xs1za/oms-platform `
  -f platform_ref=feature/api-domain-versioning-delivery `
  -f oms5_ref=feature/oms5-api-0001-back-0007
```

The workflow checks out platform into `platform/` and OMS1-OMS5 into sibling directories, then runs:

```powershell
python platform/scripts/validate_api_registry.py
python platform/scripts/generate_openapi_bundles.py
git -C platform diff --exit-code -- contracts
```

A failure means checked-in public/ops bundles or Postman collections differ from service specs.

## Required checks and branch protection

Apply branch protection only after the workflow file is present on `main`. Otherwise the required check never appears and every PR stays blocked.

Use a JSON body because `gh api` does not handle nested arrays reliably through `-f`:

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

Verify:

```powershell
gh pr checks 20 --repo xs1za/oms5-operations-service
gh pr checks 52 --repo xs1za/oms-platform
gh run list --workflow ci.yml --repo xs1za/oms5-operations-service --limit 5
```

## Kind E2E

Kind E2E remains manual. It needs a local Kind cluster, deployed OMS1-OMS5, Gateway, `api.oms.test`/`ops.oms.test` hosts, an OMS1 admin password and `OMS2_SERVICE_SECRET`.

```powershell
$env:OMS_API_E2E_KIND = "1"
$env:OMS_API_E2E_BASE_URL = "http://127.0.0.1"
$env:OMS_API_E2E_USERNAME = "admin"
$env:OMS_API_E2E_PASSWORD = "<dev-password>"
$env:OMS_API_E2E_SERVICE_TOKEN = "<OMS2 service token>"
$env:OMS_API_E2E_DISRUPTIVE = "1"
python -m pytest platform/tests/e2e/test_public_ops_api_kind.py -q
```

Do not add this suite to required PR checks until a self-hosted runner with a stable Kind cluster exists. It is slow and depends on cluster state.

## Notes

- `api-contract` checks out OMS3 because platform unit tests import `app.problem_events`.
- All repositories are public, so `api-bundles` can check them out with the default `GITHUB_TOKEN`.
- PR checks do not need repository secrets.
- `api-bundles` runs daily at 02:00 UTC and can be started manually with explicit refs.
- The existing `audit-pipeline.yml` workflow is path-filtered and remains independent.
