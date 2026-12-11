# [OMS5-INT-0003] QA: Сброс dev-контура и импорт операторов, исполнителей и смен

## 1. Проверяемое требование

Инструкция покрывает приёмочную проверку QA-контура после перехода на новую модель:

- сброс схем OMS1, OMS2 и OMS5 и пересоздание topic-ов Kafka;
- 5 операторов в OMS1 с периодами найма, назначениями на `operator_software` и ролями; `person_id` у операторов пустой;
- 20 исполнителей в OMS2 с контактами, паспортами, ИНН, СНИЛС, адресами, периодами работы и стадиями воронки;
- 70 клиентов и смены за период импорта (780 для ноября 2026) в OMS5;
- 20 строк `performers` в OMS5, собранных consumer-ом `people.performer.v1` из событий OMS2;
- повторный импорт не создаёт дубликатов.

## 2. Состав поставки

| Артефакт             | Путь                                           | Назначение                                                                                                                                         |
| -------------------- | ---------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| Сброс dev-контура    | `platform/scripts/reset_dev_data.py`           | Пересоздаёт схемы OMS1, OMS2, OMS5 и topic-и Kafka                                                                                                 |
| Генератор и импортёр | `platform/scripts/generate_and_import.py`      | Генерирует отчёт и пишет данные в OMS1, OMS2, OMS5                                                                                                 |
| Копия импортёра      | `/tmp/generate_and_import.py` в `oms1`, `oms2` | Запускается файлом, чтобы stdin оставался для ввода `IMPORT`; доставляется шагом 2                                                                 |
| Mock-отчёт           | `/tmp/report_shifts.csv` в поде `oms2`         | Входной файл импорта, создаётся шагом 2: 26 смен на день периода, 780 строк для ноября 2026. Копия на хост забирается только для отчёта            |
| Пример состояния     | `platform/docs/qa/import_state.example.json`   | Структура state-файла без персональных данных                                                                                                      |
| Манифест Kafka       | `platform/k8s/kafka-dev.yaml`                  | PVC Kafka и ConfigMap `kafka-topics-init` с inventory из 25 topic-ов, включая `people.access.v1`, `people.performer.v1`, `operations.performer.v1` |

## 3. Предусловия

Кластер Kind `oms-cluster`, namespace `oms`. Развёрнуты `oms1`, `oms2`, `oms2-outbox-worker`, `oms5`, их базы, Kafka (StatefulSet) и init-контейнер `kafka-topics-init` в pod audit-consumer.

```powershell
kubectl -n oms get pods | Select-String "oms1|oms2|oms5|kafka"
```

Версии образов должны соответствовать связанным задачам:

- OMS1 содержит миграции `OMS1-BACK-0003` (периоды найма, назначения, роли) и `0004_bigint_person_ids`;
- OMS2 содержит `OMS2-BACK-0002`: таблицы `PerformerProfile`, `PerformerWorkPeriod`, `PersonDocument`, `PersonIdentifier`, `PersonAddress`, модули `apps/employees/funnel.py` и `apps/employees/operations_consumer.py`. Без этого модуля импорт завершается `ModuleNotFoundError: No module named 'apps.employees.funnel'`, а миграция `0004_performer_domain` не применяется;
- OMS5 содержит миграцию `002_performer_funnel_and_outbox`;
- deployment `oms2-operations-consumer` создаётся задачей `OMS2-BACK-0002`. Пока его нет, сквозной сценарий стадий `PERFORMER_FIRST_SHIFT_COMPLETED` выполняется командой `manage.py consume_operations_performer`, см. раздел 13.

Проверить, что миграция OMS2 применена:

```powershell
kubectl -n oms exec deploy/oms2 -- python manage.py showmigrations employees
```

Ожидается, что `0004_performer_domain` отмечен `[X]`. Отсутствие старых таблиц `employees_employmentepisode`, `employees_positionassignment` и `employees_externalmembership` проверяется SQL в разделе 11.2.

## 4. Порядок запуска

```text
1. Сброс dev-контура                      — шаг 1, может быть пропущен
2. Генерация отчёта и предпросмотр        — шаг 2, в БД не пишет
3. Импорт операторов OMS1                 — шаг 3, под oms1
4. Импорт исполнителей OMS2, клиентов
   и смен OMS5                            — шаг 4, под oms2, подтверждение IMPORT
5. Ожидание проекции 20 performers        — раздел 10
6. Проверки                               — раздел 11
7. Повторный импорт                       — шаг 5
8. Сквозной сценарий стадий               — шаг 6
```

Дополнительный сценарий для накопленных периодов без сброса описан в разделе 14.

Импорт выполняется в подах, сброс — с хоста. Почему это так и какие инструменты нужны на хосте, см. раздел 7.

Генерация отчёта и импорт — разные вызовы одного скрипта `generate_and_import.py`:

| Режим             | Что делает                                                                                                         | Нужны DSN |
| ----------------- | ------------------------------------------------------------------------------------------------------------------ | --------- |
| `--generate-only` | пишет `report_shifts.csv` и state-файл, в БД не обращается                                                         | нет       |
| `--preview-only`  | печатает период по файлу, первые и последние 3 строки, число строк и SHA256; в БД не пишет; `--from/--to` не нужны | нет       |
| `--import-only`   | пишет только в те сервисы, для которых задан DSN                                                                   | да        |
| `--skip-checks`   | импорт и ожидание проекции, без сравнения точных счётчиков; код 4, если проекция готова                            | да        |
| без флагов        | перегенерирует отчёт в целевом окружении и импортирует                                                             | да        |

Коды возврата скрипта:

| Код | Когда                                                                                             |
| --- | ------------------------------------------------------------------------------------------------- |
| 0   | импорт выполнен, проверки прошли                                                                  |
| 1   | ошибка импорта, проекция не готова или проверки не прошли                                         |
| 3   | импорт смен не подтверждён вводом `IMPORT` (другой ответ или нет терминала)                       |
| 4   | импорт выполнен, ожидание проекции пройдено, но точные счётчики не сравнивались (`--skip-checks`) |

`--from/--to` обязательны для генерации отчёта и импорта смен OMS5; для импорта только OMS1 или только OMS2 они не нужны.

`--extra-performers N` добавляет N исполнителей в OMS2 (0..79, по умолчанию 0) и меняет ожидаемые счётчики проверок, см. раздел 9.3.

Перед записью смен скрипт печатает предпросмотр файла и требует ввести `IMPORT` в терминале — так же, как сброс требует `RESET`. Без подтверждения импорт завершается кодом 3 до первого изменения в базах; подробности в разделе 6.2.

Приёмочный набор в документе описан для периода `2026-11-01..2026-11-30`. Генератор детерминированно создаёт 26 смен в день (10 городов РФ по 2 магазина и 6 городов РБ), поэтому для другого периода число смен равно `26 × число дней`. Счётчики в ожидаемых выводах и SQL-проверках ниже рассчитаны на ноябрь 2026: при другом периоде они отличаются, а проверка `shifts` ожидает `26 × дней периода`.

## 5. Шаг 1. Сброс dev-контура

Сброс dev-контура после создания нового кластера не требуется.

Скрипт требует Python 3.11 и `kubectl`. Внешние пакеты не нужны.

```powershell
cd D:\ProjectsDocker\extrawork
$env:ALLOW_DEV_RESET="yes"
python platform\scripts\reset_dev_data.py
```

Скрипт выводит цели сброса и ждёт подтверждение:

```text
Введите RESET для продолжения:
```

Что делает сброс:

1. Проверяет `kubectl config current-context`: контекст должен содержать `kind` или `oms-cluster`.
2. Берёт namespace из контекста (`oms` по умолчанию). Другой namespace принимается только с флагом `--namespace`.
3. Масштабирует в 0 `oms1`, `oms2`, `oms2-outbox-worker`, `oms5` и, если он создан, `oms2-operations-consumer`; ждёт завершения подов.
4. Пересоздаёт схему `public` в базах OMS1, OMS2 и OMS5 запросом `DROP SCHEMA public CASCADE; CREATE SCHEMA public;`. Для OMS2 дополнительно выполняется `CREATE EXTENSION IF NOT EXISTS postgis`: без него миграции не создадут `PointField` в `Address.location`. Скрипт удаляет объекты схемы, но не создаёт таблицы: их создают миграции при старте подов — init-контейнер `migrate-and-seed` у OMS1, init-контейнер `migrate` у OMS2, миграции при старте OMS5.
5. Удаляет topic-и `people.access.v1`, `people.performer.v1`, `operations.performer.v1` и ждёт завершения удаления. Если том Kafka не поддерживает переименование открытых каталогов (9p/virtiofs), брокер падает при удалении topic-а: скрипт останавливает его, удаляет каталоги topic-ов отдельным pod-ом и поднимает брокер снова.
6. Удаляет consumer groups `oms1.people.access`, `oms5.people.performer`, `oms2.operations.performer` и проверяет, что их нет.
7. Применяет `platform/k8s/kafka-dev.yaml` в namespace сброса. Если `deployment/audit-consumer` существует, перезапускает его и ждёт rollout, чтобы init-контейнер создал topic-и. В namespace без audit-consumer создаёт три topic-а напрямую через `kafka-topics.sh` и проверяет их наличие. Манифест содержит `namespace: oms`, поэтому при `--namespace` он передаётся в `kubectl apply` через stdin с заменённым значением namespace.
8. Масштабирует сервисы в 1, ждёт `kubectl rollout status` и проверяет `/health/ready/` у OMS1, OMS2 и OMS5.

Скрипт не удаляет secrets, PVC, deployments, services и Gateway API, не трогает базы OMS3 и OMS4 и не переносит старые данные. Повторный запуск безопасен: пустая схема и отсутствующий topic не считаются ошибкой.

Код возврата:

| Ситуация                                                                      | Код |
| ----------------------------------------------------------------------------- | --- |
| Успешный сброс                                                                | 0   |
| Нет `ALLOW_DEV_RESET=yes`                                                     | 2   |
| Чужой context, чужой namespace без флага, отказ от подтверждения, ошибка шага | 1   |

Сброс без переменной `ALLOW_DEV_RESET` не выполняет ни одного изменения:

```powershell
Remove-Item Env:\ALLOW_DEV_RESET
python platform\scripts\reset_dev_data.py
"exit=$LASTEXITCODE"
```

Ожидается `exit=2`.

## 6. Шаг 2. Генерация отчёта и предпросмотр

### 6.1. Доставка скрипта в поды

Импорт смен подтверждается вводом `IMPORT`, поэтому stdin терминала должен быть свободен для ответа. Скрипт запускается файлом: он копируется в `/tmp` обоих подов один раз после сброса или рестарта пода, дальше все шаги используют эту копию.

```powershell
cd D:\ProjectsDocker\extrawork\platform\scripts
$oms1Pod = kubectl -n oms get pod -l app=oms1 -o jsonpath='{.items[0].metadata.name}'
$oms2Pod = kubectl -n oms get pod -l app=oms2 -o jsonpath='{.items[0].metadata.name}'
$scriptPath = (Resolve-Path .\generate_and_import.py).Path
$hostHash = (Get-FileHash $scriptPath -Algorithm SHA256).Hash.ToLower()
$targets = @(
  [pscustomobject]@{ Pod = $oms1Pod; Container = "oms1" },
  [pscustomobject]@{ Pod = $oms2Pod; Container = "oms2" }
)
$lines = @(
  "Доставка $(Split-Path $scriptPath -Leaf)",
  "  хост: $hostHash"
)

foreach ($target in $targets) {
  $leaf = Split-Path $scriptPath -Leaf
  $destination = "$($target.Pod):/tmp/generate_and_import.py"
  Push-Location (Split-Path $scriptPath)
  try {
    kubectl -n oms cp -c $target.Container $leaf $destination
    if ($LASTEXITCODE -ne 0) {
      throw "Не удалось скопировать скрипт в под $($target.Pod)"
    }
  } finally {
    Pop-Location
  }
  $podHash = "$(kubectl -n oms exec -c $target.Container $target.Pod -- sha256sum /tmp/generate_and_import.py)".Split()[0]
  if ($podHash -ne $hostHash) {
    throw "Хеши не совпадают для пода $($target.Pod): в поде $podHash, на хосте $hostHash"
  }
  $lines += "  под $($target.Pod): $podHash"
}

$lines += "  итог: хеши совпадают"
$lines -join "`n"
```

Ожидаемый вывод:

```text
Доставка generate_and_import.py
  хост: <sha256>
  под <oms1-pod>: <sha256>
  под <oms2-pod>: <sha256>
  итог: хеши совпадают
```

Все три значения должны совпадать. Флаг `-c` у `kubectl cp` и `kubectl exec` убирает служебные строки `Defaulted container ...`, поэтому блок не перемешивается с выводом kubectl. `Push-Location` нужен потому, что `kubectl cp` не принимает абсолютный Windows-путь с двоеточием после буквы диска. `kubectl cp` передаёт файл побайтно и не зависит от кодировки консоли; для него в контейнере нужен `tar`, он есть в обоих образах. После правки скрипта или перезапуска пода обновите `$oms1Pod`/`$oms2Pod`, повторите доставку и проверьте файлы через `Get-PodFileList` — см. [раздел 7](#7-где-выполняется-импорт). `/tmp` не переживает рестарт. Доставка нужна и тогда, когда генерация пропускается из-за уже готового отчёта: без `/tmp/generate_and_import.py` импорт не запустится.

Генерация не требует БД и не пишет данные в сервисы. `--from` и `--to` в формате `YYYY-MM-DD` задают период; скрипт выполняется в поде `oms2`, отчёт и state пишутся в `/tmp` пода.

```powershell
kubectl -n oms exec $oms2Pod -- python /tmp/generate_and_import.py --generate-only --from 2026-11-01 --to 2026-11-30 --report /tmp/report_shifts.csv --state /tmp/import_state.json
```

Ожидаемый вывод:

```text
[1/6] Отчёт сгенерирован: /tmp/report_shifts.csv (строк: 780, период 2026-11-01..2026-11-30)
[2/6] Отчёт проверен: 780 смен (2026-11-01..2026-11-30), дублей нет
```

Число строк зависит от периода: 26 смен в день, то есть `26 × число дней`.

Шаг пишет два файла:

| Файл                     | Содержимое                                                                                            |
| ------------------------ | ----------------------------------------------------------------------------------------------------- |
| `/tmp/report_shifts.csv` | 26 смен в день в статусе `A00_DRAFT`, только идентификаторы и реквизиты смен                          |
| `/tmp/import_state.json` | версия 3, обновлённый `generated_at`; секции `operators` и `performers` сливаются с предыдущим файлом |

Генератор детерминирован: повторный запуск за тот же период даёт тот же SHA256.

### 6.2. Предпросмотр перед импортом

Перед записью смен скрипт печатает первые и последние 3 строки файла, период, число строк, число уникальных ключей и SHA256. Оператор проверяет эти данные и только потом разрешает импорт.

Период предпросмотр определяет по `starts_at_utc` самого файла, поэтому оператору не нужно помнить даты генерации. Если указать `--from` и `--to`, они работают как дополнительная сверка: файл другого периода будет отклонён.

Отдельный прогон только с предпросмотром, без записи в базы и без дат в параметрах:

```powershell
kubectl -n oms exec $oms2Pod -- python /tmp/generate_and_import.py --preview-only --report /tmp/report_shifts.csv
```

В поде `--report` можно не указывать: скрипт лежит в `/tmp`, поэтому по умолчанию читает `/tmp/report_shifts.csv`. Тогда команда сокращается до `python /tmp/generate_and_import.py --preview-only`.

Ожидаемый вывод:

```text
Проверка файла импорта:
  файл: /tmp/report_shifts.csv
  период: 2026-11-01..2026-11-30, строк: 780, уникальных ключей: 780
  SHA256: <sha256 файла>
  первые 3 строки:
    shift_key | store_external_id | city | country_code | starts_at_utc | ends_at_utc
    shift.v1|QA-STORE-RF-01-01|2026-11-01T06:00:00Z | QA-STORE-RF-01-01 | Калининград | RU | 2026-11-01T06:00:00Z | 2026-11-01T15:00:00Z
    ...
  последние 3 строки:
    shift_key | store_external_id | city | country_code | starts_at_utc | ends_at_utc
    ...
    shift.v1|QA-STORE-BY-01-06|2026-11-30T05:00:00Z | QA-STORE-BY-01-06 | Могилёв | BY | 2026-11-30T05:00:00Z | 2026-11-30T14:00:00Z
```

Предпросмотр без дат проверяет целостность файла: число строк совпадает с `26 × число дней` фактического периода, дублей нет, каждая смена длится 9 часов. Если даты указаны и период файла с ними не совпадает, команда завершается ошибкой ещё до вывода строк. Если строки верны, импорт запускается интерактивно (шаг 4) и просит ввести `IMPORT`. Без подтверждения импорт завершается кодом 3 и не меняет ни одну базу.

## 7. Где выполняется импорт

Импорт пишет напрямую в PostgreSQL по DSN. Gateway публикует только HTTP, TCP-маршрута на 5432 нет, поэтому все шаги импорта выполняются в подах: генерация и импорт OMS2/OMS5 — в поде `oms2`, импорт операторов — в поде `oms1`.

| Сервис      | Где запускать | Почему                                                     |
| ----------- | ------------- | ---------------------------------------------------------- |
| OMS1        | под `oms1`    | нужен `bcrypt`                                             |
| OMS2 и OMS5 | под `oms2`    | Django ORM требует GDAL/GEOS, `psycopg` для OMS5 тоже есть |

Отдельного образа с импортёром для OMS5 нет: OMS5 импортируется тем же запуском, что и исполнители (шаг 4), в поде `oms2`. Достаточно задать `OMS5_DATABASE_URL` вместе с `OMS2_DATABASE_URL`. Отдельный импорт только OMS5 смысла не имеет: проверки ждут 20 исполнителей, которых создаёт проекция из OMS2.

`OMS2_DATABASE_URL` вручную не задаётся: в поде `oms2` он передаётся из переменной `DATABASE_URL`, ключи `PERSON_DATA_ENCRYPTION_KEY` и `PERSON_IDENTIFIER_HMAC_KEY` — из `oms2-secret`, они уже в окружении пода.

Для импорта Python и зависимости проекта на хосте не нужны: из локальных инструментов только `kubectl` и PowerShell. Хостовый Python нужен лишь для сброса (шаг 1). Файлы забираются на хост после прогона и только для отчётности.

State-файлы в подах разные: `oms2` пишет исполнителей, `oms1` — операторов. Отчёт лежит в поде `oms2`.

<u>Сначала проверьте, какие файлы уже есть.</u> `нет` значит, что шаг ещё не выполнялся или под перезапускался после шага: `/tmp` не переживает рестарт пода.

```powershell
$oms1Pod = kubectl -n oms get pod -l app=oms1 -o jsonpath='{.items[0].metadata.name}'
$oms2Pod = kubectl -n oms get pod -l app=oms2 -o jsonpath='{.items[0].metadata.name}'
function Get-PodFileList($oms1Pod, $oms2Pod) {
  @(
    [pscustomobject]@{ Pod = "oms2"; PodName = $oms2Pod; File = "/tmp/generate_and_import.py"; Created = "шаг 2, доставка" },
    [pscustomobject]@{ Pod = "oms2"; PodName = $oms2Pod; File = "/tmp/report_shifts.csv"; Created = "шаг 2" },
    [pscustomobject]@{ Pod = "oms2"; PodName = $oms2Pod; File = "/tmp/import_state.json"; Created = "шаг 2, заполняется на шаге 4" },
    [pscustomobject]@{ Pod = "oms1"; PodName = $oms1Pod; File = "/tmp/generate_and_import.py"; Created = "шаг 2, доставка" },
    [pscustomobject]@{ Pod = "oms1"; PodName = $oms1Pod; File = "/tmp/import_state.json"; Created = "шаг 3" }
  ) | ForEach-Object {
    kubectl -n oms exec $_.PodName -- test -f $_.File 2>$null
    [pscustomobject]@{
      Под = $_.Pod
      Файл = $_.File
      Состояние = if ($LASTEXITCODE -eq 0) { "есть" } else { "нет" }
      Создаётся = $_.Created
    }
  } | Format-Table -AutoSize
}
Get-PodFileList $oms1Pod $oms2Pod
```

Ожидаемый вид после всех шагов:

```text
Под  Файл                          Состояние Создаётся
---  ----                          --------- ---------
oms2 /tmp/generate_and_import.py    есть      шаг 2, доставка
oms2 /tmp/report_shifts.csv        есть      шаг 2
oms2 /tmp/import_state.json        есть      шаг 2, заполняется на шаге 4
oms1 /tmp/generate_and_import.py    есть      шаг 2, доставка
oms1 /tmp/import_state.json        есть      шаг 3
```

Забрать файлы на в корень диска D:\ хоста без изменения байтов. Блок рассчитан на состояние после шагов 3-4. Если шаг 3 не выполнен, вызов для пода `oms1` завершится ошибкой `В поде ... нет файла /tmp/import_state.json`: файл создаёт шаг 3, и это ожидаемое поведение проверки, а не сбой доставки.

```powershell
function Get-PodFile($pod, $path, $target) {
  kubectl -n oms exec $pod -- test -f $path 2>$null
  if ($LASTEXITCODE -ne 0) {
    throw "В поде $pod нет файла $path. Сначала выполните шаг, который его создаёт."
  }
  $base64 = kubectl -n oms exec $pod -- base64 -w0 $path 2>$null
  if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($base64)) {
    throw "Не удалось прочитать $path из пода $pod"
  }
  [IO.File]::WriteAllBytes($target, [Convert]::FromBase64String($base64))
}
Get-PodFile $oms2Pod "/tmp/import_state.json" "D:\import_state_oms2.json"
Get-PodFile $oms1Pod "/tmp/import_state.json" "D:\import_state_oms1.json"
Get-PodFile $oms2Pod "/tmp/report_shifts.csv" "D:\report_shifts.csv"
Get-FileHash D:\report_shifts.csv -Algorithm SHA256
```

`Get-FileHash` должен совпасть с SHA256, который скрипт печатал в предпросмотре.

## 8. Шаг 3. Импорт операторов OMS1

Создаются пять учётных записей:

| Username        | Display name                | Роль            | Период       | Должность           |
| --------------- | --------------------------- | --------------- | ------------ | ------------------- |
| `qa.operator.1` | Иванов Пётр Сергеевич       | `administrator` | `QA-OPS-001` | `operator_software` |
| `qa.operator.2` | Смирнова Ольга Андреевна    | `manager`       | `QA-OPS-002` | `operator_software` |
| `qa.operator.3` | Кузнецов Дмитрий Викторович | `supervisor`    | `QA-OPS-003` | `operator_software` |
| `qa.operator.4` | Попова Елена Игоревна       | `manager`       | `QA-OPS-004` | `operator_software` |
| `qa.operator.5` | Соколов Артём Павлович      | `supervisor`    | `QA-OPS-005` | `operator_software` |

Правила:

- `users.person_id=null`, `users.scopes=["operations"]`, `users.is_active=true`;
- пароль из `QA_OPERATOR_PASSWORD`, по умолчанию `QaOperator!2026`; пароль записывается только при создании пользователя и не печатается;
- период и назначение начинаются `2026-10-01T00:00:00Z`, статус `active`;
- роль ссылается на `operator_employment_period_id` и `operator_position_assignment_id` OMS1, `valid_from=2026-10-01T00:00:00Z`;
- `admin` создаёт seed OMS1: период `ADMIN-001` и назначение на `operator_software`.

### 8.1. Команда импорта в OMS1

Шаг 3 выполняется отдельным запуском и требует только `OMS1_DATABASE_URL`. Отчёт ему не нужен: без DSN OMS2 и OMS5 скрипт печатает `[2/6] Отчёт не требуется: импорт не пишет смены` и пропускает шаг 4.

В поде `oms1`:

```powershell
cd D:\ProjectsDocker\extrawork\platform\scripts
$oms1Pass = kubectl -n oms get secret oms1-secret -o jsonpath='{.data.POSTGRES_PASSWORD}' | % { [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($_)) }
$oms1Dsn  = "postgresql://oms1:$oms1Pass@oms1-postgres:5432/oms1"
$oms1Pod  = kubectl -n oms get pod -l app=oms1 -o jsonpath='{.items[0].metadata.name}'
kubectl -n oms exec $oms1Pod -- env "OMS1_DATABASE_URL=$oms1Dsn" python /tmp/generate_and_import.py --import-only --state /tmp/import_state.json
```

Даты `--from/--to` для OMS1 не нужны: набор операторов фиксирован, а дата приёма на работу `2026-10-01` задана в скрипте константой `EMPLOYMENT_START` и не зависит от периода смен. Период влияет только на отчёт и смены OMS5.

Отчёт этому шагу не нужен, поэтому предпросмотр и ввод `IMPORT` не запрашиваются: импортируются фиксированные пять операторов из таблицы выше. Скрипт в под `oms1` доставляется по разделу 6.1; если шаг 2 пропущен, выполните доставку перед этим запуском. После сброса или рестарта пода доставку нужно повторить.

Повторный прогон ищет пользователя по `username`, период по `personnel_number`, назначение по `employment_period_id` и активному статусу, роль по `user_id`, `role_code` и `operator_employment_period_id`.

Ожидаемый первый прогон:

```text
[2/6] Отчёт не требуется: импорт не пишет смены
[3/6] OMS1: операторы импортированы
[4/6] OMS2 пропущен: не задан OMS2_DATABASE_URL
[5/6] OMS5 пропущен: не задан OMS5_DATABASE_URL
Проверки OMS1:
  [ok] QA-операторы: 5
  [ok] периоды QA-OPS: 5
  [ok] периоды всего: 6
  [ok] назначения на должность: 6
  [ok] роли операторов: 6
  [ok] QA-операторы без person_id: 0
[6/6] Импорт завершён
  oms1: users_created=5, periods_created=5, assignments_created=5, roles_created=5
```

Строка `oms1:` печатается последней. Проверки выполняются в том же запуске и ожидают bootstrap-данные OMS1 (`seed`): пользователя `admin`, период `ADMIN-001`, назначение на `operator_software` и роль `administrator`. Их создаёт init-контейнер `migrate-and-seed` (`python -m app.seed`) при старте пода. Если под OMS1 уже работает, но этих записей нет (seed не создал их или данные удалили), проверки `периоды всего`, `назначения на должность` и `роли операторов` печатают `[fail]` — 5 вместо 6 — и скрипт завершается с кодом 1, хотя пять QA-операторов уже записаны. Если падает сам init-контейнер, под OMS1 не запускается, и до импорта дело не доходит: смотрите его логи.

## 9. Шаг 4. Импорт исполнителей OMS2, клиентов и смен OMS5

Шаг 4 выполняется одним запуском в поде `oms2`: скрипт пишет OMS2, затем OMS5. Отдельной команды для OMS5 нет. Если задан только `OMS2_DATABASE_URL`, OMS5 пропускается; если только `OMS5_DATABASE_URL`, импортируются клиенты и смены без исполнителей.

### 9.1. Что создаётся

В OMS2 создаются 20 персон `QA-EMP-006` … `QA-EMP-025` и профили `QA-PERF-001` … `QA-PERF-020` (по умолчанию, без `--extra-performers`).

Распределение по стадиям:

| Индексы | Стадия                        | Тип оформления             | Подтверждение                           | Медкнижка  | Документы                                                     |
| ------- | ----------------------------- | -------------------------- | --------------------------------------- | ---------- | ------------------------------------------------------------- |
| 1-4     | `PERFORMER_PROFILE`           | 2 `gph`, 2 `self_employed` | 2 `verified`, 1 `pending`, 1 `rejected` | `none`     | нет                                                           |
| 5-8     | `PERFORMER_DOCS_PENDING`      | 2 `gph`, 2 `self_employed` | `verified`                              | `none`     | паспорт `pending`; у 5-6 ИНН `pending`, у 7-8 СНИЛС `pending` |
| 9-12    | `PERFORMER_READY_NON_MEDICAL` | 2 `gph`, 2 `self_employed` | `verified`                              | `none`     | паспорт, ИНН, СНИЛС `verified`                                |
| 13-16   | `PERFORMER_READY_NON_FOOD`    | 2 `gph`, 2 `self_employed` | `verified`                              | `non_food` | паспорт, ИНН, СНИЛС `verified`                                |
| 17-20   | `PERFORMER_READY_FOOD`        | 2 `gph`, 2 `self_employed` | `verified`                              | `food`     | паспорт, ИНН, СНИЛС `verified`                                |

Каждая персона импортируется в отдельной транзакции. Контакты, паспорт, ИНН, СНИЛС и адреса создаются с проверкой существующих записей по естественным ключам, поэтому повторный прогон не добавляет дочерние строки. Событие `people.performer_profile.changed` ставится в `IntegrationOutbox` внутри транзакции персоны и только при создании профиля.

В OMS5 создаются 70 клиентов (11 головных, 33 дивизиона, 26 магазинов) и смены в статусе `A00_DRAFT`, по 26 в день за указанный период. Для `2026-11-01..2026-11-30` это 780 смен. Исполнители напрямую в OMS5 не пишутся: их создаёт проекция из OMS2.

### 9.2. Команда импорта

OMS2 и OMS5 импортируются одним запуском в поде `oms2`. Отчёт уже создан на шаге 2, поэтому импорт запускается с `--import-only`. Ключ `-it` обязателен: `-i` оставляет поток ввода, `-t` выделяет TTY, и скрипт может прочитать подтверждение. Скрипт запускается файлом `/tmp/generate_and_import.py`, доставленным на шаге 2.

Период `--from/--to` должен совпадать с периодом отчёта. Для приёмочного набора это `2026-11-01..2026-11-30`:

```powershell
cd D:\ProjectsDocker\extrawork\platform\scripts
$oms5Pass = kubectl -n oms get secret oms5-secret -o jsonpath='{.data.POSTGRES_PASSWORD}' | % { [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($_)) }
$oms5Dsn  = "postgresql://oms5:$oms5Pass@oms5-postgres:5432/oms5"
$oms2Pod  = kubectl -n oms get pod -l app=oms2 -o jsonpath='{.items[0].metadata.name}'
kubectl -n oms exec -it $oms2Pod -- env "OMS5_DATABASE_URL=$oms5Dsn" "OMS2_PROJECT_DIR=/app" sh -c 'OMS2_DATABASE_URL="$DATABASE_URL" python /tmp/generate_and_import.py --import-only --from 2026-11-01 --to 2026-11-30 --report /tmp/report_shifts.csv --state /tmp/import_state.json'
```

Предпросмотр, приглашение `Введите IMPORT для продолжения:` и поведение при отказе описаны в разделе 6.2. Ответ `IMPORT` (ровно заглавными буквами) продолжает импорт; любой другой ответ, пустая строка или запуск без интерактивного терминала (нет `-t`, CI, перенаправленный stdin) завершают работу кодом 3 до первого изменения в базах.

Подтверждение не читается из переменной окружения: оно должно быть введено на экране. Если `kubectl exec -it` не может выделить TTY (например, запуск из CI), импорт смен выполнить нельзя; для проверки файла используйте `--preview-only`.

Если период в `--from/--to` не совпадает с файлом, импорт останавливается на проверке отчёта, ещё до предпросмотра и записи.

Повторный прогон без сброса не создаёт дубликатов; ожидаемые счётчики — в разделе 12.

Ожидаемый первый прогон:

```text
[2/6] Отчёт проверен: 780 смен (2026-11-01..2026-11-30), дублей нет
Проверка файла импорта:
  файл: /tmp/report_shifts.csv
  период: 2026-11-01..2026-11-30, строк: 780, уникальных ключей: 780
  SHA256: <sha256 файла>
  первые 3 строки:
    shift_key | store_external_id | city | country_code | starts_at_utc | ends_at_utc
    ...
  последние 3 строки:
    shift_key | store_external_id | city | country_code | starts_at_utc | ends_at_utc
    ...
Введите IMPORT для продолжения: IMPORT
Импорт подтверждён вводом IMPORT
[3/6] OMS1 пропущен: не задан OMS1_DATABASE_URL
OMS2: персона QA-EMP-006 обработана, стадия PERFORMER_PROFILE
...
OMS2: персона QA-EMP-025 обработана, стадия PERFORMER_READY_FOOD
[4/6] OMS2: исполнители импортированы
[5/6] OMS5: клиенты и смены импортированы
[6/6] Проекция performers: готова
Проверки OMS2:
  [ok] персоны: 20
  ...
Проверки OMS5:
  [ok] клиенты: 70
  [ok] смены: 780
  ...
[6/6] Импорт завершён
  oms2: persons_created=20, profiles_created=20, work_periods_created=20, addresses_created=50, contacts_created=40, documents_created=16, identifiers_created=28
  oms5: clients_created=70, shifts_created=780, shifts_skipped=0
```

Проверки OMS1 в этом запуске не выполняются: `OMS1_DATABASE_URL` не задан, шаг 3 пропускается. Счётчики OMS1 печатает только запуск шага 3. При `--extra-performers 0` каждая из 20 персон печатает отдельную строку, вывод OMS2 содержит 20 строк `OMS2: персона ... обработана`.

Персональные данные в логи не попадают: выводятся только `personnel_number` и стадия.

### 9.3. Дополнительные исполнители

Флаг `--extra-performers N` добавляет N исполнителей после индекса 20. По умолчанию 0, допустимо 0..79: при большем значении паспорт перестаёт быть 10-значным.

```powershell
kubectl -n oms exec $oms2Pod -- env "OMS2_PROJECT_DIR=/app" sh -c 'OMS2_DATABASE_URL="$DATABASE_URL" python /tmp/generate_and_import.py --import-only --extra-performers 10'
```

Для добавления только исполнителей OMS5 не нужен: команда пишет только OMS2. Поэтому `--from/--to`, `--report` и `OMS5_DATABASE_URL` не требуются, а `--state` можно не указывать — по умолчанию используется `/tmp/import_state.json`. Подтверждение `IMPORT` не запрашивается: смены не импортируются.

Проекция OMS5 появится автоматически: `oms2-outbox-worker` опубликует события, consumer OMS5 их обработает. В этом режиме скрипт проекцию не ждёт и проверки OMS5 не выполняет; для точной сверки используйте SQL из раздела 11.3 после публикации событий. Если нужно дождаться проекции в том же запуске, добавьте `OMS5_DATABASE_URL`, `--from/--to` и `--report` — тогда скрипт также проверит смены и запросит `IMPORT`.

Что создаётся:

- номера продолжаются: `QA-EMP-026` … `QA-EMP-035`, профили `QA-PERF-021` … `QA-PERF-030`;
- ФИО генерируются детерминированно и не повторяются в диапазоне 21..99; имя не является ключом, ключ — `personnel_number`;
- стадии продолжают цикл групп по 4: 21-24 `PERFORMER_PROFILE`, 25-28 `PERFORMER_DOCS_PENDING`, 29-32 `PERFORMER_READY_NON_MEDICAL`, 33-36 `PERFORMER_READY_NON_FOOD`, 37-40 `PERFORMER_READY_FOOD`, 41-44 снова `PERFORMER_PROFILE`;
- документы, ИНН и СНИЛС определяются группой стадии, как в таблице выше;
- адресов у каждого нового исполнителя 3 (регистрация и два адреса поиска работы), контактов 2;
- событие `people.performer_profile.changed` ставится в outbox так же, как для первых 20, проекция OMS5 появляется автоматически. Точная сверка в разделе 10 берёт все `QA-EMP-%` из OMS2, отдельная настройка не нужна.

Ожидаемые счётчики при чистой базе:

| N   | Персоны | Адреса | Контакты | Паспорта | Идентификаторы | `performers` OMS5 |
| --- | ------- | ------ | -------- | -------- | -------------- | ----------------- |
| 0   | 20      | 50     | 40       | 16       | 28             | 20                |
| 10  | 30      | 80     | 60       | 22       | 36             | 30                |
| 20  | 40      | 110    | 80       | 32       | 56             | 40                |

Формулы: персоны, профили, аудит, периоды работы и `performers` — `20+N`; контакты `40+2N`; адреса `50+3N`. Паспорта и идентификаторы зависят от распределения стадий, поэтому считаются по планам: `expected_performer_counts` в скрипте и проверки `run_checks` используют одно и то же значение.

Если 20 исполнителей уже импортированы, а вы добавляете 10, создаются только новые: `persons_created=10`, `addresses_created=30`, `contacts_created=20`, `documents_created=6`, `identifiers_created=8`. Повторный запуск с тем же N даёт `created=0`.

Приёмочный прогон выполняется без флага. С `N>0` точные проверки ожидают увеличенные значения, поэтому на стенде с посторонними данными используйте `--skip-checks`.

## 10. Проекция исполнителей

Импорт OMS2 ставит в `employees_integrationoutbox` 20 событий `people.performer_profile.changed`. `oms2-outbox-worker` публикует их в `people.performer.v1`, consumer OMS5 создаёт 20 строк `performers`. Проверка outbox до публикации — раздел 11.2.

Скрипт ждёт не более 120 секунд (`--wait-seconds`) и проверяет проекцию не по общему счётчику, а по конкретным персонам прогона:

1. В OMS2 берутся `person_id` всех периодов работы с `personnel_number LIKE 'QA-EMP-%'`.
2. В OMS2 не должно остаться неопубликованных строк в `employees_integrationoutbox`.
3. Для каждого ожидаемого `person_id` в OMS5 проверяется:
   - есть хотя бы одно событие в `person_event_inbox`;
   - `person_consumer_state.last_version` совпадает с максимальной `aggregate_version` из inbox;
   - есть строка в `performers` без `merged_into_performer_id`;
   - `performers.source_version` совпадает с той же версией.

Условие выполнено только когда совпали все персоны. Лишние строки в `performers` от других прогонов проверку не обманывают: сверяется набор `person_id` из OMS2, а не `count(*)`.

Флаг `--skip-wait` пропускает ожидание и проверки: он нужен, чтобы посмотреть промежуточное состояние, например 20 неопубликованных событий при остановленном outbox worker.

Ожидаемый вывод:

```text
[6/6] Проекция performers: готова
```

Если проекция не готова, скрипт печатает конкретные расхождения:

```text
Проекция не готова:
  - неопубликованных событий OMS2: 3
  - нет событий в person_event_inbox: QA-EMP-018, QA-EMP-019
  - версии проекции не совпадают: QA-EMP-007 (inbox=2, state=2, performer=1)
```

Диагностика:

1. Проверить `employees_integrationoutbox` в OMS2: `published_at` заполнен.
2. Проверить `person_event_inbox` и `person_consumer_state` в OMS5 по конкретному `person_id`.
3. Проверить логи `oms2-outbox-worker` и `oms5`.
4. Проверить, что topic `people.performer.v1` создан.
5. Убедиться, что consumer group `oms5.people.performer` не осталась с offset-ами от удалённого topic-а: сброс удаляет её вместе с topic-ом.

SQL для ручной сверки по одному исполнителю:

```sql
-- OMS2: person_id по кадровому номеру
SELECT person_id FROM employees_performerworkperiod WHERE personnel_number = 'QA-EMP-007';

-- OMS5: события, состояние consumer-а и проекция
SELECT event_id, event_type, aggregate_version, processed_at
FROM person_event_inbox WHERE aggregate_id = <person_id> ORDER BY aggregate_version;
SELECT * FROM person_consumer_state WHERE aggregate_id = <person_id>;
SELECT id, person_id, source_version, funnel_stage FROM performers WHERE person_id = <person_id>;
```

Если `OMS2_DATABASE_URL` не задан, точная сверка невозможна: скрипт откатывается на проверку `count(*) >= 20` и пишет об этом в сообщении. В документированном запуске DSN OMS2 всегда есть в окружении пода.

## 11. Проверки

Скрипт выполняет проверки автоматически и завершает работу с кодом 1 при расхождении. SQL ниже нужен для ручной приёмки: его удобно выполнять в DBeaver через port-forward (раздел 23 «Подключение DBeaver») или в поде через `psql`.

### 11.1. OMS1

```sql
SELECT count(*) FROM users WHERE username LIKE 'qa.operator.%'; -- 5
SELECT count(*) FROM operator_employment_periods WHERE personnel_number LIKE 'QA-OPS-%'; -- 5
SELECT count(*) FROM operator_employment_periods; -- 6 с ADMIN-001
SELECT count(*) FROM operator_position_assignments; -- 6
SELECT count(*) FROM access_role_assignments WHERE role_code IN ('manager', 'supervisor', 'administrator'); -- 6
SELECT count(*) FROM users WHERE username LIKE 'qa.operator.%' AND person_id IS NOT NULL; -- 0
```

Связь ролей с OMS1:

```sql
SELECT u.username, p.personnel_number, a.position_code, r.role_code,
       (r.operator_employment_period_id = p.id) AS period_link,
       (r.operator_position_assignment_id = a.id) AS position_link
FROM users u
JOIN operator_employment_periods p ON p.user_id = u.id
JOIN operator_position_assignments a ON a.employment_period_id = p.id
JOIN access_role_assignments r ON r.user_id = u.id AND r.operator_employment_period_id = p.id
ORDER BY u.username;
```

У всех шести строк `period_link` и `position_link` равны `t`.

Вход оператора и `/auth/verify`:

```powershell
kubectl -n oms exec deploy/oms1 -- python -c "import json, urllib.request; req=urllib.request.Request('http://127.0.0.1:8000/auth/token', data=json.dumps({'username':'qa.operator.1','password':'QaOperator!2026'}).encode(), headers={'Content-Type':'application/json'}); t=json.load(urllib.request.urlopen(req)); req=urllib.request.Request('http://127.0.0.1:8000/auth/verify', headers={'Authorization':'Bearer '+t['access_token']}); print(json.load(urllib.request.urlopen(req)))"
```

Ожидается `person_id: None` и роль `administrator`.

### 11.2. OMS2

```sql
SELECT count(*) FROM employees_employeepersinfo; -- 20
SELECT count(*) FROM employees_performerprofile; -- 20
SELECT count(*) FROM employees_performerengagementtypechange; -- 20
SELECT count(*) FROM employees_performerworkperiod; -- 20
SELECT count(*) FROM employees_personaddress; -- 50
SELECT count(*) FROM employees_personcontact; -- 40
SELECT count(*) FROM employees_persondocument WHERE document_type = 'passport'; -- 16
SELECT count(*) FROM employees_personidentifier; -- 28
SELECT to_regclass('employees_employmentepisode'); -- NULL
SELECT to_regclass('employees_positionassignment'); -- NULL
SELECT to_regclass('employees_externalmembership'); -- NULL
SELECT count(*) FROM employees_integrationoutbox WHERE published_at IS NULL; -- 0 после публикации
```

Распределение стадий:

```sql
SELECT funnel_stage, count(*) FROM employees_performerprofile GROUP BY funnel_stage ORDER BY funnel_stage;
```

Документы и идентификаторы по статусам

```sql
SELECT verification_status, count(*) FROM employees_persondocument GROUP BY 1;
-- pending 4, verified 12
SELECT verification_status, count(*) FROM employees_personidentifier GROUP BY 1;
-- pending 4, verified 24
```

Проверка outbox нужна на первом прогоне после сброса, когда требуется убедиться, что события профилей ещё не опубликованы. Worker останавливается, а шаг 4 запускается с `--skip-wait` вместо обычного запуска: флаг пропускает ожидание проекции и проверки, поэтому события остаются в `employees_integrationoutbox` неопубликованными. На повторном импорте новых событий нет, поэтому проверка теряет смысл.

```powershell
$oms5Pass = kubectl -n oms get secret oms5-secret -o jsonpath='{.data.POSTGRES_PASSWORD}' | % { [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($_)) }
$oms5Dsn  = "postgresql://oms5:$oms5Pass@oms5-postgres:5432/oms5"
$oms2Pod  = kubectl -n oms get pod -l app=oms2 -o jsonpath='{.items[0].metadata.name}'
kubectl -n oms scale deployment/oms2-outbox-worker --replicas=0
kubectl -n oms rollout status deployment/oms2-outbox-worker --timeout=120s
kubectl -n oms exec -it $oms2Pod -- env "OMS5_DATABASE_URL=$oms5Dsn" "OMS2_PROJECT_DIR=/app" sh -c 'OMS2_DATABASE_URL="$DATABASE_URL" python /tmp/generate_and_import.py --import-only --from 2026-11-01 --to 2026-11-30 --report /tmp/report_shifts.csv --state /tmp/import_state.json --skip-wait'
```

Импорт попросит `Введите IMPORT для продолжения:`; ответьте `IMPORT`.

Ожидаемый конец вывода:

```text
[6/6] Ожидание проекции и проверки пропущены (--skip-wait)
[6/6] Импорт завершён
  oms2: persons_created=20, profiles_created=20, work_periods_created=20, addresses_created=50, contacts_created=40, documents_created=16, identifiers_created=28
  oms5: clients_created=70, shifts_created=780, shifts_skipped=0
```

Проверка событий:

```sql
SELECT event_type, count(*) FROM employees_integrationoutbox
WHERE published_at IS NULL GROUP BY 1;
-- people.performer_profile.changed | 20
```

После проверки вернуть worker и повторить импорт без `--skip-wait` (как шаг 5), чтобы дождаться проекции и выполнить проверки. Повтор даёт `created=0` и `shifts_skipped=780`, но публикует накопленные события; ожидаемые счётчики — в разделе 12.

```powershell
kubectl -n oms scale deployment/oms2-outbox-worker --replicas=1
kubectl -n oms rollout status deployment/oms2-outbox-worker --timeout=120s
kubectl -n oms exec -it $oms2Pod -- env "OMS5_DATABASE_URL=$oms5Dsn" "OMS2_PROJECT_DIR=/app" sh -c 'OMS2_DATABASE_URL="$DATABASE_URL" python /tmp/generate_and_import.py --import-only --from 2026-11-01 --to 2026-11-30 --report /tmp/report_shifts.csv --state /tmp/import_state.json'
```

### 11.3. OMS5

```sql
SELECT count(*) FROM clients; -- 70
SELECT count(*) FROM shifts; -- 780 для 2026-11-01..2026-11-30 (26 × число дней периода)
SELECT count(*) FROM performers; -- 20
SELECT count(*) FROM performers WHERE engagement_type IS NULL; -- 0
SELECT count(*) FROM performers WHERE funnel_stage IS NULL; -- 0
SELECT count(*) FROM operations_outbox WHERE published_at IS NULL; -- 0
SELECT funnel_stage, count(*) FROM performers GROUP BY 1 ORDER BY 1;
```

Распределение стадий в проекции совпадает с OMS2: по 4 на каждую из пяти стадий.

### 11.4. Сверка идентификаторов по естественным ключам

Проверки строятся по естественным ключам, а не по `person_id` из `import_state.json`: state — результат прогона, а не вход для проверок, и в сохранённой копии `person_id` может указывать на другую персону (раздел 15).

OMS1, оператор по username:

```sql
SELECT id, username FROM users WHERE username = 'qa.operator.1';
```

OMS2, `person_id` по кадровому номеру:

```sql
SELECT w.person_id, p.surname
FROM employees_performerworkperiod w
JOIN employees_employeepersinfo p ON p.id = w.person_id
WHERE w.personnel_number = 'QA-EMP-006';
```

OMS5, проекция по `person_id` из OMS2:

```sql
SELECT id, funnel_stage FROM performers WHERE person_id = <person_id из запроса OMS2>;
```

`performers.id` — uuid проекции, `performers.person_id` — ключ персоны OMS2. Значение из state для этого запроса не использовать.

## 12. Шаг 5. Повторный импорт

Повторить шаги 3 и 4 без сброса теми же командами: шаг 3 запускается в поде `oms1`, шаг 4 — в поде `oms2`. Для импорта смен OMS5 период должен совпадать с первым прогоном, иначе смены другого периода добавятся как новые; импорту только OMS1 или только OMS2 период не нужен. Импорт смен снова требует ввода `IMPORT` после предпросмотра; предпросмотр и подтверждение — раздел 6.2.

Ожидается:

```text
oms1: users_created=0, periods_created=0, assignments_created=0, roles_created=0
oms2: persons_created=0, profiles_created=0, work_periods_created=0, addresses_created=0, contacts_created=0, documents_created=0, identifiers_created=0
oms5: clients_created=0, shifts_created=0, shifts_skipped=780
```

`shifts_skipped` равен числу строк отчёта: для приёмочного периода `2026-11-01..2026-11-30` ожидается 780.

Дополнительно:

- число строк в `employees_personcontact`, `employees_persondocument`, `employees_personidentifier`, `employees_personaddress` не меняется;
- новых строк в `employees_integrationoutbox` нет;
- `performers` в OMS5 остаётся 20;
- state-файл обновляет `generated_at`, наборы `operators` и `performers` не меняются.

Чтобы добавить к стенду новый период смен без сброса, используйте сценарий из раздела 14.

## 13. Шаг 6. Сквозной сценарий стадий завершения

Стадии `PERFORMER_BOOKED_SHIFT`, `PERFORMER_FIRST_SHIFT_COMPLETED` и `PERFORMER_FIFTH_SHIFT_COMPLETED` импорт не создаёт: их формирует поток фактов `operations.performer.v1`.

Сценарий для одного исполнителя:

1. Создать смену в OMS5, перевести её в `A10_CONFIRM`, затем в `A20_SOURCING`.
2. Создать offer campaign на исполнителя со стадией `PERFORMER_READY_*` и принять оффер.
3. После принятия оффера смена находится в `A30_CHOICE`. Перевести её в `A40_EXECUTION`, `A50_VERIFY`, `A60_SETTLE`. Переход в `A60_SETTLE` создаёт один факт завершения.
4. Обработать событие consumer-ом в поде `oms2` (`deployment/oms2-operations-consumer` или `python manage.py consume_operations_performer --once`).
5. Событие назначения переводит исполнителя в `PERFORMER_BOOKED_SHIFT`. После первой завершённой смены стадия — `PERFORMER_FIRST_SHIFT_COMPLETED`, после пятой — `PERFORMER_FIFTH_SHIFT_COMPLETED`.

Проверка фактов:

```sql
SELECT fact_type, count(*) FROM employees_performershiftfact GROUP BY 1; -- assigned/completed
SELECT assignment_id, fact_type, count(*) FROM employees_performershiftfact
GROUP BY assignment_id, fact_type HAVING count(*) > 1; -- 0 строк
```

## 14. Добавление смен в накопленный стенд

Сценарий дополнительный: в основной порядок он не входит и выполняется, когда к уже импортированному периоду нужно добавить новый без сброса.

Импорт смен аддитивный: `shift_key` детерминирован (магазин и время начала), `shift_id` — `uuid5` от ключа, вставка идёт с `on conflict do nothing`. Поэтому ноябрь и декабрь могут лежать в одной базе, сброс для этого не нужен.

Порядок:

1. Сгенерировать накопительный отчёт от первого дня уже импортированного периода до нового последнего дня, например `2026-11-01..2026-12-31`. Для 61 дня это 1586 строк.
2. Проверить файл через `--preview-only`.
3. Импортировать с `--import-only` и подтверждением `IMPORT`.

Генерация и предпросмотр выполняются командами из раздела 6 с этими датами; ниже — только команда импорта.

Ожидаемые счётчики при уже загруженном ноябре: `shifts_created=806` (31 день декабря × 26), `shifts_skipped=780` (ноябрьские строки уже есть). Клиенты OMS5 и исполнители не дублируются: `clients_created=0`, `persons_created=0`.

Ограничение автоматических проверок: `run_checks` сравнивает общее число строк `shifts` с `26 × число дней` из `--from/--to`. Если импортировать только декабрьский файл в базу с ноябрём, проверка увидит 1586 при ожидаемых 806 и завершится кодом 1. Варианты:

- импортировать накопительный отчёт за весь период — проверка сходится, если в базах лежат только данные этих импортов;
- запустить импорт с `--skip-checks`: проекция ожидается, точные счётчики не сравниваются, успешный прогон возвращает код 4;
- запустить с `--skip-wait` и проверить SQL вручную: без ожидания проекции и без проверок, код 0.

Смены, добавленные в OMS5 между импортами вручную или через API, не блокируют импорт: `on conflict do nothing` пропускает только строки, конфликтующие по `id` или по уникальному индексу `uq_shifts_client_start` (`client_id`, `starts_at`). Если ручная смена совпала с импортируемой по магазину и времени начала, импортируемая строка попадёт в `shifts_skipped`. Такие строки также попадут в `count(*)`, и проверки на точное равенство (`shifts`, `clients`, `performers`, `employees_*`, `operations_outbox`) завершатся кодом 1. Импорт при этом новые декабрьские смены добавит.

Проекция не зависит от лишних исполнителей: скрипт сверяет набор `QA-EMP-%` из OMS2, а не общий `count(*)` — см. раздел 10.

Пример команды для накопленного стенда:

```powershell
kubectl -n oms exec -it $oms2Pod -- env "OMS5_DATABASE_URL=$oms5Dsn" "OMS2_PROJECT_DIR=/app" sh -c 'OMS2_DATABASE_URL="$DATABASE_URL" python /tmp/generate_and_import.py --import-only --from 2026-11-01 --to 2026-12-31 --report /tmp/report_shifts.csv --state /tmp/import_state.json --skip-checks'
```

Ожидаемый конец вывода:

```text
[6/6] Проекция performers: готова
[6/6] Проверки пропущены (--skip-checks): сверьте данные SQL по естественным ключам
[6/6] Импорт завершён
  ...
[6/6] Код возврата 4: импорт выполнен, точные проверки пропущены
```

Код 4 не означает ошибку: импорт и проекция в порядке, но приёмка по точным счётчикам не выполнялась.

Повторный импорт OMS1 и OMS2 для нового периода не нужен (раздел 12): наборы операторов и исполнителей не зависят от дат смен — 5 операторов (шестой период `ADMIN-001`), 20 исполнителей. Запускать их повторно безопасно (`created=0`), но новых событий профилей не появится, потому что профили уже существуют.

Счётчики приёмки рассчитаны на чистый прогон ноября; при накопленных периодах для приёмки нужен сброс (раздел 17).

## 15. State-файл

Файл состояния версии 3 содержит только идентификаторы:

```json
{
  "version": 3,
  "generated_at": "2026-11-01T09:00:00Z",
  "operators": {
    "QA-OPS-001": {
      "user_id": "d4e5f607-1a2b-4c3d-8e9f-0a1b2c3d4e66",
      "username": "qa.operator.1"
    }
  },
  "performers": {
    "QA-PERF-001": {
      "person_id": 6,
      "personnel_number": "QA-EMP-006"
    }
  }
}
```

Правила:

- запись атомарная: временный файл рядом, затем `os.replace`;
- состояние сливается с предыдущим, а не перезаписывается; `--generate-only` тоже сохраняет прежние секции и только обновляет `generated_at`;
- импорт не читает идентификаторы из state, поэтому устаревшие записи не ломают повторный прогон — они только вводят в заблуждение в отчёте;
- `user_id` детерминирован (`uuid5` от username), поэтому после сброса остаётся верным; `person_id` — серийный ключ, поэтому в старой копии state он может указывать на другую персону;
- пароли, телефоны, email и номера документов в файл не попадают;
- state-файл конкретного прогона не включайте в коммит; в репозитории как образец лежит `import_state.example.json`.

Чтобы state описывал только текущий прогон, сброс обязателен: поды пересоздаются, и `/tmp/import_state.json` начинается с нуля. Копия на хосте — только приложение к отчёту; импортировать из неё нельзя.

Если прогон выполнялся без сброса, `/tmp/import_state.json` дополняется: старые записи сохраняются, а `generated_at` обновляется. Тогда сверяйте данные по естественным ключам (см. раздел 11.4), а не по id из файла.

## 16. Тест-кейсы

| ID    | Сценарий                                          | Ожидание                                                                                  |
| ----- | ------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| TC-01 | Сброс без `ALLOW_DEV_RESET`                       | код 2, базы не меняются                                                                   |
| TC-02 | Сброс с namespace из контекста, отличным от `oms` | отказ, код 1                                                                              |
| TC-03 | Подтверждение, отличное от `RESET`                | код 1, изменений нет                                                                      |
| TC-04 | Успешный сброс                                    | схемы пусты, topics созданы, readiness 200                                                |
| TC-05 | OMS2 после сброса                                 | расширение `postgis`, колонка `employees_address.location`                                |
| TC-06 | Первый импорт                                     | счётчики шагов 3 и 4                                                                      |
| TC-07 | Вход `qa.operator.1`                              | 200, `/auth/verify` возвращает `person_id=null`                                           |
| TC-08 | Роли операторов                                   | ссылаются на OMS1 period и assignment                                                     |
| TC-09 | OMS2                                              | 20 персон, нет периодов работы `QA-OPS-%`, стадии по 4                                    |
| TC-10 | OMS5                                              | 70 клиентов, 780 смен (для ноября 2026), 20 исполнителей                                  |
| TC-11 | Outbox до публикации                              | 20 неопубликованных `people.performer_profile.changed`                                    |
| TC-12 | Повторный импорт                                  | все `created=0`, `shifts_skipped` равен числу строк отчёта                                |
| TC-13 | State-файл и логи                                 | нет паролей, телефонов, email и номеров документов                                        |
| TC-14 | Первая завершённая смена                          | `PERFORMER_FIRST_SHIFT_COMPLETED`                                                         |
| TC-15 | Пятая завершённая смена                           | `PERFORMER_FIFTH_SHIFT_COMPLETED`                                                         |
| TC-16 | Ошибка сброса после масштабирования в 0           | replicas возвращены к исходным, код 1                                                     |
| TC-17 | `--namespace` с манифестом Kafka                  | Job и topic-и созданы в целевом namespace                                                 |
| TC-18 | Импорт смен без подтверждения `IMPORT`            | код 3, предпросмотр напечатан, данных нет; также для неверного ответа и запуска без TTY   |
| TC-19 | `--preview-only` без `--from/--to`                | период определён по файлу, 3 первых и 3 последних строки, SHA256, код 0, базы не меняются |
| TC-20 | Импорт файла другого периода                      | отказ на проверке отчёта до записи; предпросмотр без дат показывает фактический период    |
| TC-21 | `--skip-checks` на накопленных данных             | проекция дождалась, проверки не сравнивались, код 4                                       |
| TC-22 | Пропущено событие профиля                         | проекция не готова, в выводе `нет событий в person_event_inbox: ...`, код 1               |
| TC-23 | Версии consumer state и performers расходятся     | в выводе `версии проекции не совпадают`, код 1                                            |
| TC-24 | `--extra-performers 10`                           | 30 персон и профилей, 80 адресов, 60 контактов, 30 `performers`, повтор даёт `created=0`  |

## 17. Когда нужен сброс

- перед приёмочным прогоном, где ожидаются точные счётчики (5 операторов, 20 исполнителей, 70 клиентов, 780 смен): данные прошлых прогонов меняют результат;
- после неудачного импорта или миграции, когда в схеме остались частичные данные;
- когда Kafka в неконсистентном состоянии: offset-ы consumer group ссылаются на удалённые topic-и или в topic-ах лежат старые события;
- после переключения на образ с несовместимыми миграциями, если данные стенда не нужны;
- когда QA-база замусорена ручными экспериментами и нужен воспроизводимый набор.

Для обычных изменений кода сброс не нужен: импорт идемпотентен, повторный прогон даёт `created=0`.

## 18. Что сброс затрагивает сверх перечисленного

| Побочный эффект                         | Что происходит                                                                                                                                                                                                                                                                                                                                                  | Что учесть                                                                                          |
| --------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| Данные OMS1, OMS2, OMS5                 | Все строки схемы `public` удаляются, включая данные других QA-сценариев: problem events, retry/DLQ, офферы, заявки                                                                                                                                                                                                                                              | Восстановления нет; запускать только когда данные стенда не нужны                                   |
| Три topic-а Kafka                       | События `people.access.v1`, `people.performer.v1`, `operations.performer.v1` удаляются вместе с offset-ами групп `oms1.people.access`, `oms5.people.performer`, `oms2.operations.performer`. Остальные topic-ы не очищаются                                                                                                                                     | Старые события не попадут в новый набор, но история этих topic-ов теряется                          |
| Манифест `kafka-dev.yaml`               | ConfigMap обновляет inventory всех 25 topic-ов, включая три удалённых. При запущенном audit-consumer перезапуск его pod создаёт отсутствующие topic-и. У существующих topic-ов конфиги возвращаются к inventory (`retention`, `cleanup.policy`, `compression.type`, `min.insync.replicas`), число партиций может вырасти, уменьшение даёт только предупреждение | Ручные правки конфигов topic-ов теряются; удалённый вручную topic появится снова                    |
| Deployment и Service `kafka`            | Описаны в том же манифесте, поэтому `apply` возвращает их к манифесту. При расхождении образа или env брокер перезапускается                                                                                                                                                                                                                                    | Сброс затрагивает и сам брокер, а не только topic-и                                                 |
| Ремонт каталогов Kafka                  | Если удаление topic-а роняет брокера (том на 9p/virtiofs), скрипт масштабирует `statefulset/kafka` в 0, удаляет каталоги topic-ов отдельным pod-ом и поднимает брокер. Повторяется не более трёх раз                                                                                                                                                             | Брокер кратковременно недоступен; каталоги остальных topic-ов не затрагиваются                        |
| Простой сервисов                        | Все пять deployment из списка (четыре, если `oms2-operations-consumer` ещё не создан) последовательно останавливаются, после сброса поднимаются в 1 реплику и проходят rollout. Readiness проверяется только у OMS1, OMS2, OMS5                                                                                                                                 | Consumer-ы и worker поднимаются без проверки готовности и первые секунды догоняют Kafka             |
| Replicas после успешного прогона        | У всех существующих сервисов становится `replicas=1`, включая `oms2-operations-consumer`, даже если до сброса он был выключен намеренно                                                                                                                                                                                                                         | Специально выключенный сервис после сброса нужно выключить снова                                    |
| Сбой или `Ctrl+C` после масштабирования | Скрипт возвращает replicas, которые были до сброса. `ResetError` даёт код 1, `Ctrl+C` пробрасывает прерывание. Rollout после восстановления не проверяется                                                                                                                                                                                                      | Контур остаётся поднятым, но уже удалённые данные не возвращаются: базы могут быть очищены частично |
| Расширения БД                           | Для OMS2 пересоздаётся только `postgis`; любое другое расширение в схеме `public` исчезнет                                                                                                                                                                                                                                                                      | Новое расширение нужно добавить в `cleanup` для нужной БД                                           |
| Владельцы и гранты                      | После `DROP SCHEMA public` схема принадлежит пользователю, от которого выполняется `psql`; гранты и default privileges не восстанавливаются                                                                                                                                                                                                                     | Приложение должно подключаться тем же пользователем БД, что и скрипт                                |
| OMS3, OMS4, OpenSearch, RabbitMQ        | Не сбрасываются: записи и audit-документы остаются со ссылками на удалённые сущности OMS1, OMS2, OMS5                                                                                                                                                                                                                                                           | Отчёты и аудит по старым данным не сходятся с новым набором                                         |
| Копии файлов на хосте                   | Забираются после прогона только для отчётности; импорт читает файлы в поде. При повторной генерации без сброса state в поде сливается с прежним                                                                                                                                                                                                                 | Не подавать копии с хоста на вход импорту; сверять по `personnel_number` и `username` (раздел 15)   |
| Объекты вне `public`                    | Не удаляются: если данные или служебные таблицы окажутся в другой схеме, сброс станет неполным                                                                                                                                                                                                                                                                  | Проверять, что все таблицы сервиса остаются в `public`                                              |

## 19. Когда обновлять скрипт

- изменился состав сервисов или баз: `SERVICES`, `DATABASES`, имена deployment-ов и БД;
- появился новый topic или consumer group: `TOPICS` и `CONSUMER_GROUPS` должны совпадать с `platform/k8s/kafka-dev.yaml` и именами групп в коде, иначе после сброса останутся старые offset-ы и события;
- изменились пути и адреса: манифест Kafka (`KAFKA_MANIFEST`), StatefulSet Kafka (`KAFKA_STATEFULSET`), bootstrap, каталог бинарей Kafka, health-эндпоинты (`READY_PATHS`), порт 8000;
- миграции перестали выполняться при старте пода: сейчас схема восстанавливается init-контейнером `migrate-and-seed` у OMS1, init-контейнером `migrate` у OMS2 и миграциями при старте OMS5;
- схеме нужны расширения кроме `postgis`: строка `cleanup` для OMS2 пересоздаёт только его;
- данные переехали из схемы `public` в другую;
- изменилась модель ролей БД и появился отдельный пользователь приложения;
- таймауты не покрывают железо: 180 с на остановку подов, 300 с на rollout и init-контейнер, 60 с на удаление topic-ов, 60 с на readiness;
- изменился формат поля namespace в `kafka-dev.yaml`: скрипт заменяет строки `namespace: oms` на целевой namespace и падает, если таких строк нет;
- нужно сбрасывать OMS3, OMS4, OpenSearch или RabbitMQ.

## 20. Ограничения

- Скрипты предназначены только для dev-контура: сброс без возможности восстановления удаляет три topic-а и их события Kafka (раздел 18).
- OMS3 и OMS4 не сбрасываются: их данные остаются со ссылками на удалённые сущности (раздел 18).
- Импорт не удаляет данные: чтобы пересоздать период смен, нужен сброс (раздел 17).
- Приёмочные счётчики рассчитаны на период `2026-11-01..2026-11-30`. Для другого периода число смен равно `26 × число дней`, остальные ожидания не меняются (раздел 4).
- Пароль операторов общий, задаётся `QA_OPERATOR_PASSWORD`; для общих стендов нужно отдельное значение.

## 21. Критерии приёмки

- сброс без `ALLOW_DEV_RESET` завершается с кодом 2 и не меняет базы;
- после сброса схемы OMS1, OMS2 и OMS5 пусты, deployments запущены, readiness 200;
- topic-и `people.access.v1`, `people.performer.v1` и `operations.performer.v1` существуют;
- consumer groups `oms1.people.access`, `oms5.people.performer` и `oms2.operations.performer` удалены до запуска consumer-ов;
- импорт смен без подтверждения `IMPORT` (другой ответ или запуск без TTY) завершается кодом 3 и не пишет данные;
- перед импортом напечатаны первые и последние 3 строки файла, период, число строк и SHA256;
- в OMS1 5 QA-операторов и `admin`: 6 периодов, 6 назначений, 6 ролей; у QA-операторов `person_id=null`;
- в OMS2 20 персон, 20 профилей, 20 записей аудита, 20 периодов работы, 50 адресов, 40 контактов, 16 паспортов и 28 идентификаторов; периодов работы с номерами `QA-OPS-%` нет. Приёмочный прогон выполняется без `--extra-performers`, то есть эти значения для `N=0`;
- стадии воронки распределены по 4 на каждую из пяти стадий;
- в OMS5 70 клиентов и смены за период импорта (780 для ноября 2026); после проекции 20 исполнителей с заполненными `engagement_type` и `funnel_stage`;
- проекция сверена по `person_id` набора `QA-EMP-%` из OMS2: события есть в `person_event_inbox`, версии `person_consumer_state.last_version` и `performers.source_version` совпадают;
- в `employees_integrationoutbox` 20 неопубликованных событий профиля до публикации и 0 после;
- в `operations_outbox` нет неопубликованных строк;
- повторный импорт даёт `created=0` по всем счётчикам и не меняет дочерние таблицы OMS2;
- state-файл и логи не содержат паролей, телефонов, email и номеров документов.

## 22. Подключение DBeaver

DBeaver подключается к базам через `kubectl port-forward`: Gateway публикует только HTTP, TCP-маршрута на 5432 нет. Импорт при этом выполняется в подах (раздел 7), DBeaver нужен только для просмотра и ручных SQL-проверок.

Три туннеля, каждый в своём окне PowerShell:

```powershell
kubectl -n oms port-forward deploy/oms1-postgres 5431:5432
```

```
kubectl -n oms port-forward deploy/oms2-postgres 5432:5432
```

```
kubectl -n oms port-forward deploy/oms5-postgres 5435:5432
```

Пароли берутся из секретов:

```powershell
function Get-PgPassword($secret) {
  kubectl -n oms get secret $secret -o jsonpath='{.data.POSTGRES_PASSWORD}' | % { [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($_)) }
}

Get-PgPassword oms1-secret
Get-PgPassword oms2-secret
Get-PgPassword oms5-secret
```

Параметры соединений в DBeaver:

| База | Host        | Port   | Database | User   | Secret        |
| ---- | ----------- | ------ | -------- | ------ | ------------- |
| OMS1 | `127.0.0.1` | `5431` | `oms1`   | `oms1` | `oms1-secret` |
| OMS2 | `127.0.0.1` | `5432` | `oms2`   | `oms2` | `oms2-secret` |
| OMS5 | `127.0.0.1` | `5435` | `oms5`   | `oms5` | `oms5-secret` |

- Драйвер — PostgreSQL. SSL для dev-контура не нужен.
- OMS2 использует PostGIS: колонка `employees_address.location` открывается во вкладке Spatial. Для проверок достаточно просмотра.
- В настройках соединения включите Read-only: запись идёт из подов, случайный `UPDATE` из DBeaver сломает приёмочные счётчики.
- `port-forward` привязан к поду. После rollout, сброса или падения пода туннель рвётся, и DBeaver теряет соединение — перезапустите команду и нажмите Reconnect.
- Если локальный порт занят, проверьте владельца и выберите свободный. Порт может держать не только `kubectl`: на Windows с Docker Desktop или WSL там бывает `wslrelay`, `com.docker.backend` или `svchost` (`winnat`).

```powershell
Get-NetTCPConnection -LocalPort 5435 -State Listen -ErrorAction SilentlyContinue |
  ForEach-Object {
    $process = Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue
    [pscustomobject]@{
      Address = $_.LocalAddress
      Port = $_.LocalPort
      PID = $_.OwningProcess
      Process = $process.ProcessName
    }
  } | Format-Table -AutoSize
```

Ожидаемый вывод первой команды:

```text
Address   Port PID   Process
-------   ---- ---   -------
127.0.0.1 5435 52608 kubectl
::1       5435 52608 kubectl
```

PID один на оба адреса. Пустая таблица означает, что порт свободен: туннель не поднят. Подставьте PID во вторую команду вместо `52608`, чтобы увидеть, какой это туннель:

```powershell
Get-CimInstance Win32_Process -Filter "ProcessId = 52608" |
  Select-Object ProcessId, Name, CommandLine | Format-List
```

Ожидаемый вывод:

```text
ProcessId   : 52608
Name        : kubectl.exe
CommandLine : "...\kubectl.exe" -n oms port-forward deploy/oms5-postgres 5435:5432
```

Если PID другой, замените `52608` на значение из колонки `PID`. Угловые скобки не пишите: `<PID>` — не синтаксис WQL, фильтр `ProcessId = <PID>` даёт `Invalid query`.

Тот же результат без ручной подстановки:

```powershell
$listener = Get-NetTCPConnection -LocalPort 5435 -State Listen -ErrorAction SilentlyContinue |
  Select-Object -First 1
if ($listener) {
  Get-CimInstance Win32_Process -Filter "ProcessId = $($listener.OwningProcess)" |
    Select-Object ProcessId, Name, CommandLine | Format-List
} else {
  "Порт 5435 свободен: туннель не поднят"
}
```

Не используйте переменную `$pid`: в PowerShell это автоматическая read-only переменная. Без `-ErrorAction SilentlyContinue` и проверки `if` пустой результат первой команды превращается в `ProcessId = ` и ошибку `Invalid query`.

`kubectl`, установленный через Chocolatey, запускает два процесса: обёртку из `chocolatey\bin` и настоящий бинарник. Порт слушает второй, поэтому завершать нужно тот PID, который указан в `OwningProcess`.

- Если туннели уже подняты на других локальных портах, используйте их: важно только соответствие «локальный порт → база». Параметры подключения в DBeaver меняются вместе с портом.
- Пароли не сохраняйте в репозитории и не вставляйте в тикеты: они читаются из секретов кластера.
