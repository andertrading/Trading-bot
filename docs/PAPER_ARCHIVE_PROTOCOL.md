# PAPER_ONLY archive and compaction protocol

## Status

This document specifies the next persistence phase. The current implementation only
builds and verifies archive bundles and creates a compacted state in memory. It does
**not** write archive records, update Upstash pointers, or compact production state.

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

The ledger names are restricted to `paper_forward` and
`paper_forward_verified`. Record IDs are deterministic from ledger + signal ID.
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
10 MB maximum request size for Free and Pay-as-you-go databases. The current Free plan documentation lists 250 MB of data, 500K commands per month,
a 10 MB maximum request size and a 100 MB maximum record size. These limits must be
rechecked before implementation and must never trigger an automatic plan upgrade.
A single finalized segment uses approximately `2 × record_count + 6` Redis commands
for record writes/read-backs, manifest write/read-back, atomic finalization and
post-commit read-backs; the caller's source snapshot read adds one more. Do not call
`stage_bundle` separately before `finalize_bundle`, because finalization stages and
verifies the bundle itself.

Upstash documents eviction as disabled by default; when enabled, it may evict even
non-TTL keys after exhausting TTL keys. Before any production archive is enabled,
verify that eviction remains disabled for the archive database. If storage headroom
or durability cannot be established, do not compact. Orphaned staged records may consume space; garbage collection is a separate
future operation and must prove that a record is not referenced by any committed
manifest before deleting it.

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
