# Problem event JSON import and PVC removal

This runbook covers the one-time import of the legacy JSON problem event store
into PostgreSQL and the removal of the `oms3-problem-events-pvc` and
`oms4-problem-events-pvc` claims.

The import is additive and idempotent. It does not create manual action rows and
does not delete the JSON file.

## Before import

- `OMS-ADMIN-0001` is deployed and the PostgreSQL tables exist.
- The API and worker no longer read the JSON file.
- A copy of the file is stored outside the cluster and kept for at least 30 days.
- The import Job mounts the existing PVC and runs the same image as the service.

Copy the file out of the cluster first. On Windows, `kubectl cp` can misparse
drive letters, so use `kubectl exec` with base64:

```powershell
$pod = kubectl -n oms get pod -l app=oms3-problem-event-worker -o jsonpath='{.items[0].metadata.name}'
$data = kubectl -n oms exec $pod -- base64 /data/problem-events/oms3-problem-events.json
[IO.File]::WriteAllBytes('C:\backup\oms3-problem-events.json', [Convert]::FromBase64String(($data -join '')))
```

Repeat for OMS4.

## Dry run

```text
python -m app.problem_event_import --service OMS3 --path /data/problem-events/oms3-problem-events.json --dry-run
python -m app.problem_event_import --service OMS4 --path /data/problem-events/oms4-problem-events.json --dry-run
```

The report contains:

- total records in the file;
- valid, imported, would-import, duplicate and invalid counts;
- status counts before and after the run;
- SHA-256 over the newline-joined sorted list of valid `event_id` values;
- validation errors with record numbers.

`--dry-run` performs no writes. Duplicate detection is read-only.

## Import

```text
python -m app.problem_event_import --service OMS3 --path /data/problem-events/oms3-problem-events.json
python -m app.problem_event_import --service OMS4 --path /data/problem-events/oms4-problem-events.json
```

If a record is invalid, the command fails before writing anything. Use
`--allow-invalid` only to import valid records while the invalid records stay in
the file for separate analysis.

Transformation rules:

- `retry_scheduled` and `retrying` become `manual_review`, with no retry time;
- `payload`, source metadata, error fields and the last manual action are kept;
- `version=1`, `processing_generation=0`, processing and lease fields are null;
- `manual_action_status` and `manual_action_result` are null;
- `created_at` defaults to `first_failed_at`;
- `updated_at` is the latest of `last_failed_at`, `last_manual_action_at` and
  `first_failed_at`;
- `consumer_service` must match `--service`;
- duplicates are skipped with `ON CONFLICT (event_id) DO NOTHING`.

## Verification

```sql
SELECT status, count(*) FROM problem_events GROUP BY status ORDER BY status;
SELECT count(*), min(first_failed_at), max(first_failed_at) FROM problem_events;
```

Compare the counts and the SHA-256 from the report. A second import must report
the same checksum and zero new rows.

## Removing the PVC

PVC removal is irreversible. Do not start this step without a written approval
from the stand owner and the data owner.

1. Confirm the file copy exists outside the cluster.
2. Confirm the report is reviewed and the checksum matches.
3. Apply manifests without the problem event volume, volumeMount and
   `PROBLEM_EVENTS_STORE_PATH`. The current manifests already have no such
   entries.
4. Roll out API, worker, problem relay, audit relay and retention.
5. Delete the claims only after the rollout is healthy:

   ```powershell
   kubectl -n oms delete pvc oms3-problem-events-pvc oms4-problem-events-pvc
   ```

6. Restart the API and worker once more and confirm that they start without a
   reference to the file.

The report volume `oms3-reports-data` and all other volumes are out of scope and
must not be deleted.

## Rollback

The import does not modify the JSON file. If a problem is found, stop the
relays, keep the PVC, and re-run the import after the source records are fixed.
Deleting imported rows requires a separate manual decision because actions are
not recreated from the JSON store.
