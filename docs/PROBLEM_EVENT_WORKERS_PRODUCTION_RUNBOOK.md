# Problem event workers, relays and retention runbook

This runbook covers the OMS3 and OMS4 processes introduced by `OMS-ADMIN-0002`:
the RabbitMQ outbox relay, the problem event worker with lease and reaper, the
audit outbox relay and the retention job.

## Processes

| Process | Command | Replicas | Metrics port |
| --- | --- | --- | --- |
| Worker | `python -m app.problem_event_worker` | 1 | 9101 |
| Problem relay | `python -m app.problem_event_relay` | 1 | 9101 |
| Audit relay | `python -m app.audit_relay` | 1 | 9101 |
| Retention | `python -m app.problem_event_retention` | CronJob, 03:00 UTC | 9101 |

The worker starts the reaper as a background thread. The reaper runs only in the
process that holds the PostgreSQL advisory lock `problem-event-reaper`, so
additional worker replicas stay idle for reaper work.

When OMS3 and OMS4 share one RabbitMQ virtual host, each service must use its own
queue and exchange names. Otherwise a message for an OMS4 problem event can be
consumed by an OMS3 worker and acknowledged as missing. The chart defaults in
code are the OMS3 names; the OMS4 configmap adds the `.oms4` suffix. Production
may instead give each service a separate vhost, but queue names must never be
shared between services.

The API never publishes to RabbitMQ or Kafka. It only writes to PostgreSQL.

## Rollout

1. Confirm that `OMS-ADMIN-0001` tables and the audit schema are deployed.
2. Confirm that RabbitMQ topology from `INFRA-OPS-0001` exists and that Kafka
   topic `oms.audit.v1` exists. The audit relay is enabled only after the topic
   exists.
3. Build and load the OMS3 and OMS4 images.
4. Apply configmaps and workloads:

   ```powershell
   kubectl apply -f OMS3\k8s\configmap.yaml -f OMS3\k8s\deployment.yaml
   kubectl apply -f OMS4\k8s\configmap.yaml -f OMS4\k8s\deployment.yaml
   kubectl -n oms rollout status deployment/oms3-problem-event-worker
   kubectl -n oms rollout status deployment/oms3-problem-event-relay
   kubectl -n oms rollout status deployment/oms3-audit-relay
   kubectl -n oms rollout status deployment/oms4-problem-event-worker
   kubectl -n oms rollout status deployment/oms4-problem-event-relay
   kubectl -n oms rollout status deployment/oms4-audit-relay
   ```

5. Check metrics on port 9101 of each pod.

## Lease and fencing

`PROBLEM_EVENTS_LEASE_SECONDS` (default 300) defines how long a worker owns an
event. The worker renews the lease every
`PROBLEM_EVENTS_LEASE_HEARTBEAT_SECONDS` (default 60). Finalization is accepted
only when all of these match the database row:

- `processing_generation` from the RabbitMQ message;
- `processing_worker_id` of the current worker;
- `status = 'retrying'`;
- `processing_lease_until > now()`.

A failed finalization is logged as `lease_lost` and counted by
`problem_event_worker_lease_lost_total`. The event is recovered by the reaper.

Temporary QA values are 30 seconds lease, 5 seconds heartbeat and 5 seconds
reaper interval. Do not use them in production.

## Reaper

The reaper processes up to 100 events per run with `status='retrying'` and an
expired or missing lease. For each event it increments `attempt_count`, creates
a retry outbox row while attempts remain, otherwise moves the event to
`manual_review`, fails the matching action with `worker_lost` and writes the
audit event.

Recovery is visible in `problem_event_reaper_recovered_total{result}` and
`problem_event_worker_lost_total`.

## Outbox replay

The problem relay publishes with publisher confirms. A row is marked published
only after RabbitMQ confirms it. Failed rows keep `published_at = null`, receive
`attempts + 1`, `last_error` and an `available_at` delay calculated as
`min(5 * 2^attempts, PROBLEM_EVENTS_OUTBOX_BACKOFF_MAX_SECONDS)` plus up to 20%
jitter.

A failed batch is also treated as a signal that the AMQP channel or connection
may be unusable. The relay logs
`Problem event outbox batch failed; reconnecting to RabbitMQ`, leaves the
connection block, opens a new connection, recreates the channel and topology,
and resumes from the outbox. This covers heartbeat timeouts, closed channels and
broker restarts without a manual pod restart. Rows that were already published
before the failure remain subject to the normal at-least-once delivery and
consumer deduplication.

After `PROBLEM_EVENTS_OUTBOX_MAX_ATTEMPTS` the row becomes `dead = true`. The
event moves to `manual_review`, the action becomes `failed` with
`queue_unavailable`, and an audit event is written. There is no automatic
replay for problem outbox rows: after fixing RabbitMQ, the operator repeats the
manual action. Old dead rows are removed by retention after 90 days.

To inspect pending and dead rows:

```sql
SELECT routing_key, attempts, available_at, last_error
FROM problem_event_outbox
WHERE published_at IS NULL AND dead = false
ORDER BY available_at;

SELECT id, problem_event_id, attempts, last_error, created_at
FROM problem_event_outbox
WHERE dead = true
ORDER BY created_at DESC;
```

## Audit replay

The audit relay publishes `audit_outbox` to Kafka with `acks=all`, idempotent
producer, zstd compression and `message_key = problem_event_id`. Rows become
`dead` after `AUDIT_OUTBOX_MAX_ATTEMPTS`. Replay one row with:

```text
python -m app.audit_relay --replay --audit-id <audit_id>
```

Replay resets `dead`, `attempts`, `published_at` and `available_at`. The
OpenSearch consumer uses `audit_id` as the document `_id`, so replay does not
create a duplicate document.

## Retention

The CronJob runs daily at 03:00 UTC. Manual run:

```text
python -m app.problem_event_retention --batch-size 1000
```

Deletion rules:

- finished and failed actions older than `PROBLEM_EVENT_ACTIONS_RETENTION_DAYS`;
- `resolved` and `ignored` events older than `PROBLEM_EVENTS_RETENTION_DAYS`;
- published problem and audit outbox rows older than their retention settings;
- dead problem and audit outbox rows older than 90 days by default.

`dlq`, `pending`, `manual_review`, `retry_scheduled` and `retrying` are never
deleted. `VACUUM FULL` is not used.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Action stays `queued` | `problem_event_outbox.published_at`, problem relay logs, RabbitMQ connection |
| Event stays `retrying` | worker logs, `processing_lease_until`, reaper metrics |
| Action stays `processing` | heartbeat logs, worker pod restarts |
| Audit rows accumulate | Kafka topic exists, audit relay logs, `audit_outbox.last_error` |
| Outbox rows become dead | RabbitMQ connectivity, `last_error`, event status `manual_review` |
| Relay logs `outbox batch failed; reconnecting to RabbitMQ` | Expected recovery path: the relay reconnects on its own; check that the next log line is `Problem event relay connected to RabbitMQ` and pending rows are published |
| Retention deletes nothing | advisory lock, retention settings, `updated_at` of terminal events |

## Dashboards and alerts

Scrape port 9101 on worker, problem relay, audit relay and retention pods. Alert
on:

- `problem_event_outbox_dead_total` increase;
- `audit_outbox_dead_total` increase;
- `problem_event_worker_lease_lost_total` increase;
- `problem_event_cleanup_failed_total` increase;
- `problem_event_outbox_pending` growth for more than 10 minutes.
