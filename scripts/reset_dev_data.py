"""Сброс dev-контура OMS в Kind: схемы OMS1/OMS2/OMS5, topic-и и consumer groups Kafka.

Скрипт работает только с dev-кластером Kind. Он не удаляет secrets, PVC,
deployments, services и Gateway API, не трогает базы OMS3 и OMS4 и не переносит
старые данные. Повторный запуск безопасен: пустая схема и отсутствующий topic
не считаются ошибкой.

Запуск (PowerShell или bash), из корня репозитория:

    $env:ALLOW_DEV_RESET="yes"
    python platform/scripts/reset_dev_data.py
    # подтверждение: ввести RESET

Другой namespace принимается только явным флагом:

    python platform/scripts/reset_dev_data.py --namespace oms-qa

Манифест Kafka применяется в namespace сброса: строки `namespace: oms` в
`platform/k8s/kafka-dev.yaml` заменяются на целевой namespace, bootstrap Kafka
строится как `kafka.<namespace>.svc.cluster.local:9092`.

Если шаг сброса завершается ошибкой или прерывается, сервисы, уже
остановленные скриптом, получают replicas, которые были до сброса.

Если том Kafka лежит на файловой системе без переименования открытых каталогов
(9p/virtiofs), брокер падает при удалении topic-а. Скрипт замечает это,
останавливает Kafka, удаляет каталоги topic-ов отдельным pod-ом и поднимает
брокер снова.

Переменные окружения:

    ALLOW_DEV_RESET   обязательное значение yes, иначе выход с кодом 2
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

PLATFORM_DIR = Path(__file__).resolve().parents[1]
KAFKA_MANIFEST = PLATFORM_DIR / "k8s" / "kafka-dev.yaml"

DEFAULT_NAMESPACE = "oms"
ALLOWED_CONTEXT_MARKERS = ("kind", "oms-cluster")

SERVICES = [
    "oms1",
    "oms2",
    "oms2-outbox-worker",
    "oms2-operations-consumer",
    "oms5",
]
REQUIRED_SERVICES = [name for name in SERVICES if name != "oms2-operations-consumer"]

DATABASES = [
    {
        "name": "OMS1",
        "deployment": "oms1-postgres",
        "user": "oms1",
        "database": "oms1",
        "cleanup": "DROP SCHEMA public CASCADE; CREATE SCHEMA public;",
    },
    {
        "name": "OMS2",
        "deployment": "oms2-postgres",
        "user": "oms2",
        "database": "oms2",
        # postgis пересоздаётся вместе со схемой: без него миграции не создадут
        # PointField в Address.location.
        "cleanup": (
            "DROP SCHEMA public CASCADE; CREATE SCHEMA public; "
            "CREATE EXTENSION IF NOT EXISTS postgis;"
        ),
    },
    {
        "name": "OMS5",
        "deployment": "oms5-postgres",
        "user": "oms5",
        "database": "oms5",
        "cleanup": "DROP SCHEMA public CASCADE; CREATE SCHEMA public;",
    },
]

TOPICS = ["people.access.v1", "people.performer.v1", "operations.performer.v1"]
CONSUMER_GROUPS = ["oms1.people.access", "oms5.people.performer", "oms2.operations.performer"]

# Kafka topics создаёт init-контейнер kafka-topics-init в pod audit-consumer.
# В тестовом namespace без audit-consumer сброс создаёт нужные topic-и напрямую.
KAFKA_STATEFULSET = "kafka"
KAFKA_SERVICE = "kafka"
KAFKA_PORT = 9092
KAFKA_BIN = "/opt/kafka/bin"
# На 9p/virtiofs брокер не может переименовать каталог партиции при удалении
# topic-а и завершается. Для этого случая каталоги удаляются отдельным pod-ом
# при остановленном брокере.
KAFKA_REPAIR_POD = "kafka-storage-repair"
KAFKA_TOPIC_DELETE_TIMEOUT = 90.0
KAFKA_UNHEALTHY_REPAIR_DELAY = 8.0
KAFKA_MAX_REPAIRS = 3

READY_PATHS = {
    "oms1": ["/health/ready/"],
    "oms2": ["/health/ready/"],
    "oms5": ["/health/ready/"],
}


class ResetError(RuntimeError):
    pass


def log(message: str) -> None:
    print(message, flush=True)


def kubectl_binary() -> str:
    binary = shutil.which("kubectl")
    if not binary:
        raise ResetError("kubectl не найден в PATH")
    return binary


def run_kubectl(
    args: list[str],
    *,
    check: bool = True,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess:
    command = [kubectl_binary(), *args]
    process = subprocess.run(
        command,
        input=stdin_text,
        text=True,
        capture_output=True,
    )
    if check and process.returncode != 0:
        detail = (process.stderr or process.stdout or "").strip()
        raise ResetError(f"kubectl {' '.join(args)} завершился с кодом {process.returncode}: {detail}")
    return process


def kubectl(namespace: str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return run_kubectl(["-n", namespace, *args], check=check)


def kafka_bootstrap(namespace: str) -> str:
    return f"{KAFKA_SERVICE}.{namespace}.svc.cluster.local:{KAFKA_PORT}"


def manifest_with_namespace(namespace: str) -> str:
    """Текст манифеста с namespace целевого кластера.

    В `kafka-dev.yaml` namespace зашит как `oms`, поэтому применение файла с
    `-n другой-namespace` завершается ошибкой несовпадения. Для целевого
    namespace манифест передаётся в kubectl через stdin с заменённым полем.
    """
    text = KAFKA_MANIFEST.read_text(encoding="utf-8")
    if namespace == DEFAULT_NAMESPACE:
        return text
    pattern = re.compile(r"^(\s*)namespace:\s*oms\s*$", re.MULTILINE)
    replaced, count = pattern.subn(lambda match: f"{match.group(1)}namespace: {namespace}", text)
    if count == 0:
        raise ResetError(
            f"в {KAFKA_MANIFEST} не найдено поле 'namespace: oms': "
            f"сброс в '{namespace}' без правки манифеста невозможен"
        )
    return replaced


def deployment_replicas(namespace: str, name: str) -> int | None:
    """Текущее число реплик deployment-а или None, если его нет."""
    result = kubectl(
        namespace,
        "get",
        "deployment",
        name,
        "-o",
        "jsonpath={.spec.replicas}",
        check=False,
    )
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    if not value:
        return 1
    try:
        return int(value)
    except ValueError:
        return 1


def restore_replicas(
    namespace: str,
    previous: dict[str, int],
    scaled_down: list[str],
) -> None:
    """Возвращает replicas сервисам, остановленным до сбоя сброса."""
    if not scaled_down:
        return
    log("Восстановление replicas после ошибки:")
    for name in scaled_down:
        target = previous.get(name, 1)
        try:
            kubectl(namespace, "scale", f"deployment/{name}", f"--replicas={target}")
        except ResetError as error:
            log(f"  {name}: не удалось вернуть replicas={target}: {error}")
            continue
        log(f"  {name}: replicas={target}")


def current_context() -> str:
    result = run_kubectl(["config", "current-context"])
    context = result.stdout.strip()
    if not context:
        raise ResetError("kubectl config current-context пуст: нет активного кластера")
    return context


def resolve_namespace(explicit: str | None) -> str:
    result = run_kubectl(
        ["config", "view", "--minify", "-o", "jsonpath={..namespace}"],
        check=False,
    )
    context_namespace = result.stdout.strip() or DEFAULT_NAMESPACE
    namespace = explicit or context_namespace
    if namespace != DEFAULT_NAMESPACE and explicit is None:
        raise ResetError(
            f"namespace из контекста '{namespace}' не разрешён без флага --namespace; "
            f"сброс рассчитан на '{DEFAULT_NAMESPACE}'"
        )
    return namespace


def deployment_exists(namespace: str, name: str) -> bool:
    result = kubectl(namespace, "get", "deployment", name, check=False)
    return result.returncode == 0


def kafka_exec(namespace: str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return kubectl(
        namespace,
        "exec",
        f"statefulset/{KAFKA_STATEFULSET}",
        "--",
        *args,
        check=check,
    )


def list_topics(namespace: str) -> set[str]:
    result = kafka_exec(
        namespace,
        f"{KAFKA_BIN}/kafka-topics.sh",
        "--bootstrap-server",
        kafka_bootstrap(namespace),
        "--list",
    )
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def list_consumer_groups(namespace: str) -> set[str]:
    result = kafka_exec(
        namespace,
        f"{KAFKA_BIN}/kafka-consumer-groups.sh",
        "--bootstrap-server",
        kafka_bootstrap(namespace),
        "--list",
    )
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def print_targets(namespace: str) -> None:
    log("Цели сброса:")
    log(f"  context: {current_context()}")
    log(f"  namespace: {namespace}")
    log("  deployments:")
    for name in SERVICES:
        if deployment_exists(namespace, name):
            log(f"    - {name}")
        else:
            log(f"    - {name} (отсутствует, будет пропущен)")
    log("  базы данных (схема public):")
    for database in DATABASES:
        log(f"    - {database['name']}: deploy/{database['deployment']}, db={database['database']}")
    log("  topic-и Kafka:")
    for topic in TOPICS:
        log(f"    - {topic}")
    log("  consumer groups:")
    for group in CONSUMER_GROUPS:
        log(f"    - {group}")
    log("  инициализация topic-ов:")
    log("    - initContainer kafka-topics-init в deployment audit-consumer")
    log("    - при отсутствии audit-consumer topic-и создаются напрямую")


def require_confirmation() -> None:
    answer = input("Введите RESET для продолжения: ").strip()
    if answer != "RESET":
        raise ResetError("подтверждение не получено, изменения не выполнялись")


def scale(namespace: str, name: str, replicas: int) -> None:
    if not deployment_exists(namespace, name):
        if name in REQUIRED_SERVICES:
            raise ResetError(f"deployment {name} не найден")
        log(f"  {name}: deployment отсутствует, шаг пропущен")
        return
    kubectl(namespace, "scale", f"deployment/{name}", f"--replicas={replicas}")
    log(f"  {name}: replicas={replicas}")


def wait_pods_gone(namespace: str, name: str, timeout: float = 180.0) -> None:
    if not deployment_exists(namespace, name):
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = kubectl(
            namespace,
            "get",
            "pods",
            "-l",
            f"app={name}",
            "--no-headers",
            check=False,
        )
        if result.returncode != 0:
            raise ResetError(f"не удалось получить поды {name}: {result.stderr.strip()}")
        if not result.stdout.strip():
            log(f"  {name}: подов нет")
            return
        time.sleep(2)
    raise ResetError(f"поды {name} не завершились за {int(timeout)} секунд")


def clean_schema(namespace: str, database: dict) -> None:
    deployment = database["deployment"]
    if not deployment_exists(namespace, deployment):
        raise ResetError(f"deployment {deployment} не найден")
    log(f"  {database['name']}: схема public пересоздаётся")
    kubectl(
        namespace,
        "exec",
        f"deploy/{deployment}",
        "--",
        "psql",
        "-U",
        database["user"],
        "-d",
        database["database"],
        "-v",
        "ON_ERROR_STOP=1",
        "-c",
        database["cleanup"],
        check=True,
    )


def request_topic_delete(namespace: str, topic: str) -> bool:
    result = kafka_exec(
        namespace,
        f"{KAFKA_BIN}/kafka-topics.sh",
        "--bootstrap-server",
        kafka_bootstrap(namespace),
        "--delete",
        "--if-exists",
        "--topic",
        topic,
        check=False,
    )
    return result.returncode == 0


def delete_topics(namespace: str) -> None:
    requested = {}
    for topic in TOPICS:
        log(f"  topic {topic}: удаляется")
        requested[topic] = request_topic_delete(namespace, topic)
    # Удаление topic-ов асинхронное: пока оно не завершилось, Kafka не даёт
    # удалить consumer group, у которой остались offset-ы по этим topic-ам.
    deadline = time.monotonic() + KAFKA_TOPIC_DELETE_TIMEOUT
    unhealthy_since: float | None = None
    repairs = 0
    while time.monotonic() < deadline:
        if kafka_pod_ready(namespace):
            unhealthy_since = None
            try:
                present = list_topics(namespace)
            except ResetError:
                present = None
            if present is not None:
                leftover = [topic for topic in TOPICS if topic in present]
                if not leftover:
                    log("  topic-и удалены")
                    return
        else:
            unhealthy_since = unhealthy_since or time.monotonic()
            if (
                repairs < KAFKA_MAX_REPAIRS
                and time.monotonic() - unhealthy_since >= KAFKA_UNHEALTHY_REPAIR_DELAY
            ):
                repairs += 1
                log(
                    "  Kafka перезапускается после удаления topic-ов: "
                    f"очистка каталогов ({repairs}/{KAFKA_MAX_REPAIRS})"
                )
                repair_kafka_storage(namespace)
                unhealthy_since = None
                deadline = max(deadline, time.monotonic() + 60)
                # Команда удаления могла не дойти до metadata, если брокер уже
                # падал. Повторяем её после очистки каталогов.
                for topic, ok in requested.items():
                    if not ok:
                        requested[topic] = request_topic_delete(namespace, topic)
        time.sleep(2)

    if not kafka_pod_ready(namespace):
        raise ResetError("Kafka не удалила topic-и и не поднялась после очистки каталогов")
    try:
        present = list_topics(namespace)
    except ResetError:
        raise ResetError(
            "Kafka не отвечает после очистки каталогов: topic-и не проверены"
        ) from None
    leftover = [topic for topic in TOPICS if topic in present]
    if leftover:
        raise ResetError("topic-и не удалены: " + ", ".join(leftover))
    log("  topic-и удалены")


def delete_consumer_groups(namespace: str) -> None:
    # После остановки consumer-ов Kafka держит участников группы до истечения
    # session.timeout.ms, поэтому удаление может временно отвечать "group is not
    # empty". Повторяем попытки, пока группа не исчезнет из списка.
    for group in CONSUMER_GROUPS:
        log(f"  consumer group {group}: удаляется")
        last_error = ""
        for _ in range(30):
            result = kafka_exec(
                namespace,
                f"{KAFKA_BIN}/kafka-consumer-groups.sh",
                "--bootstrap-server",
                kafka_bootstrap(namespace),
                "--delete",
                "--group",
                group,
                check=False,
            )
            last_error = (result.stderr or result.stdout or "").strip()
            if group not in list_consumer_groups(namespace):
                break
            time.sleep(3)
        else:
            log(f"  consumer group {group}: не удалена, последний ответ: {last_error}")


def verify_consumer_groups_absent(namespace: str) -> None:
    present = list_consumer_groups(namespace)
    leftover = sorted(group for group in CONSUMER_GROUPS if group in present)
    if leftover:
        raise ResetError(
            "consumer groups не удалены: " + ", ".join(leftover)
        )
    log("  consumer groups отсутствуют")


def kafka_pod_ready(namespace: str) -> bool:
    result = kubectl(
        namespace,
        "get",
        "pods",
        "-l",
        f"app={KAFKA_STATEFULSET}",
        "-o",
        "jsonpath={.items[*].status.conditions[?(@.type=='Ready')].status}",
        check=False,
    )
    if result.returncode != 0:
        return False
    statuses = result.stdout.split()
    return bool(statuses) and all(status == "True" for status in statuses)


def wait_kafka_ready(namespace: str, timeout: float = 180.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if kafka_pod_ready(namespace):
            return
        time.sleep(2)
    raise ResetError(f"Kafka не готова за {int(timeout)} секунд")


def statefulset_replicas(namespace: str, name: str = KAFKA_STATEFULSET) -> int:
    result = kubectl(
        namespace,
        "get",
        f"statefulset/{name}",
        "-o",
        "jsonpath={.spec.replicas}",
        check=False,
    )
    value = result.stdout.strip()
    if not value:
        return 1
    try:
        return int(value)
    except ValueError:
        return 1


def wait_kafka_pod_gone(namespace: str, timeout: float = 180.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = kubectl(
            namespace,
            "get",
            "pods",
            "-l",
            f"app={KAFKA_STATEFULSET}",
            "--no-headers",
            check=False,
        )
        if result.returncode == 0 and not result.stdout.strip():
            return
        time.sleep(2)
    raise ResetError(f"под Kafka не завершился за {int(timeout)} секунд")


def kafka_storage(namespace: str) -> tuple[str, str, int]:
    """PVC, образ брокера и fsGroup для pod-а очистки каталогов."""
    result = kubectl(
        namespace,
        "get",
        f"statefulset/{KAFKA_STATEFULSET}",
        "-o",
        "json",
    )
    spec = json.loads(result.stdout)["spec"]
    pod_spec = spec["template"]["spec"]
    image = pod_spec["containers"][0]["image"]
    templates = spec.get("volumeClaimTemplates") or []
    if templates:
        pvc = f"{templates[0]['metadata']['name']}-{KAFKA_STATEFULSET}-0"
    else:
        pvc = next(
            (
                volume["persistentVolumeClaim"]["claimName"]
                for volume in pod_spec.get("volumes", [])
                if "persistentVolumeClaim" in volume
            ),
            None,
        )
        if not pvc:
            raise ResetError("у Kafka не найден PVC: очистка каталогов topic-ов невозможна")
    fs_group = int((pod_spec.get("securityContext") or {}).get("fsGroup") or 1000)
    return pvc, image, fs_group


def wait_kafka_repair_pod(namespace: str, timeout: float = 180.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = kubectl(
            namespace,
            "get",
            "pod",
            KAFKA_REPAIR_POD,
            "-o",
            "jsonpath={.status.phase}",
            check=False,
        )
        phase = result.stdout.strip()
        if phase == "Succeeded":
            return
        if phase == "Failed":
            logs = kubectl(namespace, "logs", KAFKA_REPAIR_POD, check=False).stdout.strip()
            raise ResetError(
                f"очистка каталогов Kafka завершилась фазой {phase}: {logs}"
            )
        time.sleep(2)
    raise ResetError(f"очистка каталогов Kafka не завершилась за {int(timeout)} секунд")


def repair_kafka_storage(namespace: str) -> None:
    """Удаляет каталоги topic-ов при остановленном брокере.

    Нужен, когда файловая система тома не поддерживает переименование
    открытого каталога (9p/virtiofs): Kafka падает при удалении topic-а и
    не может убрать stray-каталоги при следующем старте.
    """
    pvc, image, fs_group = kafka_storage(namespace)
    replicas = statefulset_replicas(namespace)
    log(f"  Kafka: остановка брокера, очистка каталогов в {pvc}")
    try:
        kubectl(namespace, "scale", f"statefulset/{KAFKA_STATEFULSET}", "--replicas=0")
        wait_kafka_pod_gone(namespace)

        script = "\n".join(
            ["set -e", "cd /data"]
            + [f'rm -rf "/data/{topic}"-*' for topic in TOPICS]
            + ["echo каталоги topic-ов удалены"]
        )
        manifest = f"""apiVersion: v1
kind: Pod
metadata:
  name: {KAFKA_REPAIR_POD}
  namespace: {namespace}
spec:
  restartPolicy: Never
  securityContext:
    fsGroup: {fs_group}
  containers:
    - name: repair
      image: {image}
      command:
        - sh
        - -c
        - |
{textwrap.indent(script, ' ' * 10)}
      volumeMounts:
        - name: data
          mountPath: /data
  volumes:
    - name: data
      persistentVolumeClaim:
        claimName: {pvc}
"""
        try:
            run_kubectl(["apply", "-n", namespace, "-f", "-"], stdin_text=manifest)
            wait_kafka_repair_pod(namespace)
            output = kubectl(namespace, "logs", KAFKA_REPAIR_POD, check=False).stdout.strip()
            if output:
                log(f"  Kafka: {output}")
        finally:
            kubectl(namespace, "delete", "pod", KAFKA_REPAIR_POD, "--ignore-not-found", check=False)
    finally:
        kubectl(
            namespace,
            "scale",
            f"statefulset/{KAFKA_STATEFULSET}",
            f"--replicas={replicas}",
        )
    wait_kafka_ready(namespace)
    log("  Kafka: брокер запущен после очистки каталогов")


def recreate_topics(namespace: str) -> None:
    if not KAFKA_MANIFEST.exists():
        raise ResetError(f"манифест Kafka не найден: {KAFKA_MANIFEST}")
    log(f"  применяется {KAFKA_MANIFEST} (namespace {namespace})")
    run_kubectl(
        ["apply", "-n", namespace, "-f", "-"],
        stdin_text=manifest_with_namespace(namespace),
    )
    if deployment_exists(namespace, "audit-consumer"):
        log("  перезапуск audit-consumer для запуска init-контейнера topic-ов")
        kubectl(namespace, "rollout", "restart", "deployment/audit-consumer")
        kubectl(
            namespace,
            "rollout",
            "status",
            "deployment/audit-consumer",
            "--timeout=300s",
        )
        return

    log("  audit-consumer отсутствует: topic-и создаются напрямую")
    for topic in TOPICS:
        kafka_exec(
            namespace,
            f"{KAFKA_BIN}/kafka-topics.sh",
            "--bootstrap-server",
            kafka_bootstrap(namespace),
            "--create",
            "--if-not-exists",
            "--topic",
            topic,
            "--partitions",
            "3",
            "--replication-factor",
            "1",
        )


def verify_topics_present(namespace: str) -> None:
    present = list_topics(namespace)
    missing = [topic for topic in TOPICS if topic not in present]
    if missing:
        raise ResetError("topic-и не созданы: " + ", ".join(missing))
    log("  topic-и созданы: " + ", ".join(TOPICS))


def wait_rollout(namespace: str, name: str, timeout: float = 300.0) -> None:
    if not deployment_exists(namespace, name):
        log(f"  {name}: deployment отсутствует, шаг пропущен")
        return
    kubectl(
        namespace,
        "rollout",
        "status",
        f"deployment/{name}",
        f"--timeout={int(timeout)}s",
    )
    log(f"  {name}: rollout завершён")


def check_readiness(namespace: str, attempts: int = 30, delay: float = 2.0) -> None:
    for service, paths in READY_PATHS.items():
        if not deployment_exists(namespace, service):
            raise ResetError(f"deployment {service} не найден: проверка readiness невозможна")
        last_error = ""
        for _ in range(attempts):
            for path in paths:
                script = (
                    "import sys, urllib.request;"
                    f"r=urllib.request.urlopen('http://127.0.0.1:8000{path}', timeout=5);"
                    "sys.exit(0 if r.status == 200 else 1)"
                )
                result = kubectl(
                    namespace,
                    "exec",
                    f"deploy/{service}",
                    "--",
                    "python",
                    "-c",
                    script,
                    check=False,
                )
                if result.returncode == 0:
                    last_error = ""
                    break
                last_error = (result.stderr or "").strip()
            if not last_error:
                break
            time.sleep(delay)
        if last_error:
            raise ResetError(f"{service}: /health/ready/ не отвечает: {last_error}")
        log(f"  {service}: /health/ready/ 200")


def main() -> None:
    parser = argparse.ArgumentParser(description="Сброс dev-контура OMS в Kind")
    parser.add_argument("--namespace", default=None, help="namespace, отличный от oms (только явно)")
    args = parser.parse_args()

    # Исходные replicas и сервисы, уже остановленные сбросом. Нужны, чтобы
    # вернуть контур в рабочее состояние, если шаг сброса завершится ошибкой.
    previous_replicas: dict[str, int] = {}
    scaled_down: list[str] = []
    namespace: str | None = None

    try:
        context = current_context()
        if not any(marker in context for marker in ALLOWED_CONTEXT_MARKERS):
            raise ResetError(
                f"context '{context}' не похож на dev-кластер Kind: "
                f"ожидается подстрока {' или '.join(ALLOWED_CONTEXT_MARKERS)}"
            )
        namespace = resolve_namespace(args.namespace)

        if os.environ.get("ALLOW_DEV_RESET") != "yes":
            log("Сброс отменён: задайте ALLOW_DEV_RESET=yes")
            sys.exit(2)

        print_targets(namespace)
        require_confirmation()

        log("Масштабирование сервисов в 0:")
        for name in SERVICES:
            replicas = deployment_replicas(namespace, name)
            if replicas is None:
                scale(namespace, name, 0)
                continue
            previous_replicas[name] = replicas
            scale(namespace, name, 0)
            scaled_down.append(name)
        log("Ожидание завершения подов:")
        for name in SERVICES:
            wait_pods_gone(namespace, name)

        log("Очистка схем public:")
        for database in DATABASES:
            clean_schema(namespace, database)

        log("Удаление topic-ов Kafka:")
        delete_topics(namespace)
        log("Удаление consumer groups:")
        delete_consumer_groups(namespace)
        verify_consumer_groups_absent(namespace)

        log("Пересоздание topic-ов Kafka:")
        recreate_topics(namespace)
        verify_topics_present(namespace)

        log("Масштабирование сервисов в 1:")
        for name in SERVICES:
            scale(namespace, name, 1)
        log("Ожидание rollout:")
        for name in SERVICES:
            wait_rollout(namespace, name)

        log("Проверка readiness:")
        check_readiness(namespace)

        log("Сброс dev-контура завершён")
    except ResetError as error:
        if namespace is not None:
            restore_replicas(namespace, previous_replicas, scaled_down)
        log(f"Ошибка сброса: {error}")
        sys.exit(1)
    except BaseException:
        # Ctrl+C и прочие прерывания: контур не должен остаться в 0 реплик.
        if namespace is not None:
            restore_replicas(namespace, previous_replicas, scaled_down)
        raise


if __name__ == "__main__":
    main()
