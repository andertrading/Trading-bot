# PAPER_ONLY archive and compaction protocol

## Status

The draft implementation now includes deterministic archive bundles, immutable Upstash
staging with read-back verification, append-only manifest segments, atomic finalization,
and read-only archive-chain auditing.

These methods are **not wired into** `Bot.py` or `scheduled_scan.py`; normal scanner
execution does not invoke archive staging or compaction. No production archive staging,
archive audit, or ledger compaction has been performed as part of this draft work.

### Operational access boundaries

- `estimate_bundle` is local and performs no network request.
- `measure_state_write_budget` performs a live read-only GET of the configured signal
  state key (normally `tradingbot:signals:v1`). Do not invoke it without explicit
  authorization to read that operational key.
- `read_source_state_raw` reads the configured source-state key from Upstash. It is
  also a live operational-state read and requires explicit authorization.
- `stage_bundle` writes immutable archive records and a manifest to Upstash. It is
  default-deny and requires `allow_archive_writes=True` for explicit archive-write authorization.
- `finalize_bundle` stages and verifies the archive, then atomically advances the
  archive head and replaces the source state with its compacted PAPER_ONLY projection.
  It is a production-state mutation and must never be invoked without explicit,
  specific authorization for that compaction.
- `verify_committed_archive_chain` and `verify_paper_state_archive` perform live
  read-only archive/source consistency checks; they require authorization for those
  reads.

A successful isolated connectivity probe authorizes only its temporary diagnostic key
lifecycle. It does not authorize any of the operations above.

## Invariants

1. Only a ledger whose execution mode is exactly `PAPER_ONLY` is eligible.
2. The authoritative paper engine must reconcile the full closed-trade ledger before
   any archive bundle is built.
3. A compacted trade must retain the fill, risk, PnL, cost, timestamp and timeframe
   fields needed by `paper_summary`, `paper_portfolio_snapshot` and
   `_validate_realized_ledger`.
4. The full original trade record remains in an immutable archive record. Its stable
   archive ID and checksum are retained in the compact summary.
5. The compacted projection must produce exactly the same paper summary and portfolio
   snapshot as the full source state.
6. No source-state compaction is allowed until every record and its manifest have been
   durably written and read back successfully.
7. No archive records or manifests are automatically deleted.

## Key layout

Use separate immutable keys instead of one ever-growing JSON value:

- `tradingbot:paper-archive:v1:<ledger>:record:<archive_id>`
- `tradingbot:paper-archive:v1:<ledger>:manifest:<manifest_id>`
- `tradingbot:paper-archive:v1:<ledger>:head`
- `tradingbot:paper-archive:v1:<ledger>:commit:<manifest_id>`

The supported ledger names are `paper_forward_1d`, `paper_forward_1d_verified`,
`paper_forward_15m` and `paper_forward_15m_verified`. The previous shared keys
`paper_forward` and `paper_forward_verified` are legacy-only and must not be
reused by scheduled scans. Record IDs are deterministic from ledger + signal ID.
Manifest segments are immutable and form a chain: each segment contains its parent
manifest ID and only the records introduced by that segment. This avoids rewriting
an ever-growing full-history manifest.

## Write and finalize sequence

1. Read the source state and retain its exact raw-value digest.
2. Reconcile the full ledger and construct the next bounded archive segment.
3. For each record, use an atomic create-if-absent operation. If the key already
   exists, accept it only when its exact stored value matches the expected record;
   a different value under the same ID is a hard integrity error.
4. Write the immutable manifest segment using the same idempotent rule.
5. Read every record and the manifest back. Recompute the canonical checksums and
   verify exact membership, ledger identity, parent manifest and record count.
6. Build the compacted source state in memory. Verify that all accounting totals,
   `paper_summary` output and `paper_portfolio_snapshot` are unchanged.
7. Finalize with one Redis-side atomic script. It must:
   - compare the source-state digest with the digest from step 1;
   - compare the current archive head with the expected parent manifest;
   - verify the manifest key and every referenced record key are present and match
     their expected content digests;
   - write the new archive head, a commit marker and the compacted source state in
     the same atomic operation.
8. Read back the commit marker and source state. Only then report the batch committed.

## Crash and concurrency recovery

- **Crash before finalization:** immutable records or a manifest may be staged, but
  the source ledger remains untouched. Retry the same batch; identical records are
  accepted idempotently.
- **Crash after finalization but before the HTTP response:** inspect the commit marker
  and source state's archive manifest reference. If both identify the same batch,
  treat it as committed; do not apply the compaction twice.
- **Source-state digest conflict:** another writer changed the state. Do not finalize
  the stale bundle. Reload, reconcile and build a new segment.
- **Archive-head conflict:** another archive segment was committed first. Reload the
  head and rebuild against that parent.
- **Missing or mismatched record/manifest:** fail closed and keep the original
  operational trade rows.
- **Repeated CAS conflicts:** stop and let the next scheduled run retry. Never fall
  back to unconditional SET.

## Batches and storage limits

Archive records are written individually; do not send the entire history in one REST
request. Manifest segments and finalization requests must be bounded by encoded byte
size, not just record count. Leave substantial headroom below Upstash's documented
10 MB maximum request size for Free and Pay-as-you-go databases.

**Byte-bounded planning:** `build_reconciled_archive_bundle` still produces the complete
deterministic set of newly closed trades. `UpstashPaperArchiveStore.plan_next_archive_segment`
now selects the largest deterministic prefix whose individual immutable stage requests
and exact atomic finalization request both fit the configured 8,000,000-byte application
limit. It uses the same finalization-request builder as `finalize_bundle`, and performs
no network I/O. If even one record cannot fit, it fails closed before any write.

Verified compaction now accepts only a non-empty prefix of the remaining sorted records.
The next segment must extend the committed parent manifest and preserve all PAPER
accounting projections. A caller must commit one planned segment, reload the exact
source state, and call the planner again against that new snapshot. Never reuse a
stale source snapshot across multiple segment commits.

The planner is a library capability only; it is not wired into `Bot.py` or
`scheduled_scan.py`. No production archive staging, live state reads, or ledger
compaction have been performed. The current Free plan documentation lists 250 MB of data, 500K commands per month,
a 10 MB maximum request size and a 100 MB maximum record size. These limits must be
rechecked before any future activation and must never trigger an automatic plan upgrade.
A single finalized segment uses approximately `2 × record_count + 6` Redis commands
for record writes/read-backs, manifest write/read-back, atomic finalization and
post-commit read-backs; the caller's source snapshot read adds one more. Do not call
`stage_bundle` separately before `finalize_bundle`, because finalization stages and
verifies the bundle itself.

Upstash documents eviction as disabled by default; when enabled, it may evict even
non-TTL keys after exhausting TTL keys. Auto Upgrade is a separate setting that can
automatically move a database to a higher plan when limits are reached. Before any
archive operation, manually verify in the Upstash Console that **eviction is disabled
and Auto Upgrade is disabled** for the exact database. Do not infer either setting
from the isolated connectivity probe.

The published Free plan currently lists 250 MB of data, 500K commands per month and
10 GB monthly bandwidth; the documented maximum request size is 10 MB and maximum
record size is 100 MB. The application uses an 8,000,000-byte request guard to leave
headroom below the published request ceiling. Recheck the live plan and limits before
any future activation. If storage headroom, command/bandwidth budget, eviction
configuration or plan-upgrade settings cannot be established, do not stage or compact.
Orphaned staged records may consume space; garbage collection is a separate future
operation and must prove that a record is not referenced by any committed manifest
before deleting it.

## Atomicity implementation

Upstash REST supports Redis `EVAL` scripts. A script runs atomically and can perform
read/compare/write logic in one operation. The existing CAS implementation uses a
single-key script for normal state updates. Archive finalization will require a
multi-key script covering the source state, archive head, manifest, commit marker
and all record keys. Keep the script deterministic, bounded and free of external
calls.

## Explicit non-goals

- No live eToro account, balance, positions, orders or history.
- No live trading or order execution.
- No Telegram or market-data activation.
- No market-data provider calls or paid credits.
- No Render deployment or production Upstash writes.
- No deletion of archived history or automatic storage-plan changes.

## Official references

- [Upstash EVAL](https://upstash.com/docs/redis/commands/scripting/eval)
- [Upstash REST API and atomic transactions](https://upstash.com/docs/redis/features/restapi)
- [Upstash maximum request size](https://upstash.com/docs/redis/troubleshooting/max_request_size_exceeded)
- [Upstash Redis pricing and capacity](https://upstash.com/pricing/redis)
- [Upstash eviction behavior](https://upstash.com/docs/redis/features/eviction)
- [Upstash Auto Upgrade behavior](https://upstash.com/docs/redis/features/auto-upgrade)
