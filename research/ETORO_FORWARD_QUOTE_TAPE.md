# eToro forward quote tape

## Purpose

This is a read-only evidence collector for the active Trading Bot 3.0 universe.
It records timestamped eToro bid/ask observations separately from the historical
OHLC backtest and the virtual PAPER ledgers.

It does not:
- read account balances, holdings, positions, orders, or personal portfolio data;
- create, amend, or close orders;
- alter the $1,000 virtual reference capital or any risk limits;
- infer historical quotes from current prices or from Yahoo/Twelve Data candles;
- treat a quote as a guaranteed broker fill.

## Capture

Workflow: \`.github/workflows/etoro_quote_tape.yml\`

- Scheduled every 15 minutes (GitHub may delay scheduled jobs).
- One bulk \`GET /api/v1/market-data/instruments/rates\` request for the enabled
  assets with a confirmed eToro instrument ID in \`asset_economic_registry.json\`.
- Disabled assets, including CSPX and CNDX, are not sampled.
- Only a quote no more than 30 seconds old is marked \`FRESH_REALTIME\`.
- A last-session quote is recorded as \`LAST_SESSION_NOT_EXECUTABLE\`, without
  bid/ask values. Missing, stale, malformed, delayed, crossed, duplicate, or
  unexpected quotes are rejected or marked missing.
- Each snapshot records its actual UTC capture time and each accepted quote's
  own timestamp. The cron timestamp is not treated as the capture time.

The API's public market-data documentation describes current bid/ask rates and
historical OHLC/candles as separate data products. The tape therefore captures
forward observations; it cannot backfill past bid/ask history.

## Stored schema and retention

Snapshots are stored in the dedicated Upstash sorted-set key
\`tradingbot:etoro-quote-tape:v1\`. The PAPER signal-state key and its ledgers
are not read or modified. Each snapshot is inserted idempotently by its full
canonical payload and timestamp. The sorted set retains at most 10,000 snapshots
(about 104 days at the nominal 15-minute cadence); oldest records are trimmed.

\`UpstashEtoroQuoteTapeStore.read_window()\` retrieves snapshots by capture-time
window for later signal/quote alignment. Returned records are schema- and
safety-checked before use.

## Execution-price interpretation

For a hypothetical long trade:
- entry reference: contemporaneous ASK;
- exit reference: contemporaneous BID.

The spread is recorded as the full \`(ask - bid) / midpoint * 10,000\` basis-point
value. These references are not guaranteed fills and do not by themselves
account for commissions, slippage, market impact, or ticket-specific terms.

A later research step must align a signal's creation/decision time with quotes
captured after that decision and before the entry window expires. A stop/target
outcome can only use observations captured after the hypothetical entry. Never
join a quote to a signal using a timestamp from before the decision, and never
substitute a last-session or stale quote.

## Activation and validation

The workflow exists on the PR branch. GitHub scheduled workflows only run from
the repository's default branch, so it will not collect data until the change
is integrated into \`main\`. A manual dispatch has a required boolean confirmation
that defaults to false.

A successful collector run proves only that a quote snapshot was captured and
stored. It does not validate any strategy, authorize position sizing, enable
Telegram alerts, or establish net profitability.


## Signal-to-quote alignment

\`etoro_quote_tape_signal_alignment.py\` is a read-only analysis utility. It loads
the stored signal records and quote snapshots, then:
- ignores quotes timestamped before signal creation;
- only considers an entry ASK at/below the long entry reference and reuses the
  signal's existing remaining-risk / minimum-RR entry gate;
- monitors subsequent BID observations for stop or target level touches;
- respects the signal's persistent \`entry_window_closed_at\` timestamp, so a
  later monitoring event cannot reopen an invalidated/expired entry window;
- distinguishes no observed entry touch, no quote coverage, invalidation before
  the next quote, and missing post-entry quote coverage.

The output labels touches as observations, not broker fills. A 15-minute sample
can miss a price touch between captures. If an exit level is observed, the
ASK-to-BID price change is shown before commission and without any claim of
realized P&L. This report must never be treated as a backtest or profitability
validation.


## Manual report workflow

\`.github/workflows/etoro_quote_tape_report.yml\` can generate both reports from
stored data. It requires a boolean confirmation (default false), reads only the
dedicated quote tape and signal-state key, and uploads JSON artifacts. It does
not call eToro, send Telegram messages, or write to Upstash. The workflow is
available only after it is present on the default branch.
