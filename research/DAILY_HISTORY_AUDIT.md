# Five-year daily history — offline quality audit

Audit date: 2026-12-07  
Scope: research-only; 11 retained assets. CNDX is excluded from this study.

## Source artifacts

- US equities: GitHub Actions run `47912308814` (artifact `daily-history-5y-47912308814`).
- Crypto: runs `47910417630` and `47912824441` (four assets plus ETH).
- CSPX: GitHub Actions run `47919169172` (CSPX-only Yahoo capture).
- No new Twelve Data request was made for this audit. The CSPX-only workflow has no Twelve Data API-key environment variable.

- Operational note: a later push to this research branch automatically matched the workflow's existing `data_engine.py` path filter and ran CSPX-only workflow run `47934252151`. It used Yahoo, captured 1,255 rows, and explicitly reported `adjustment_verified=false`. The workflow had no Twelve Data API-key environment variable, so this did not consume Twelve Data credits. This incidental artifact is excluded from the retained 11-asset study and is not approved for backtesting. No workflow was manually dispatched.

## CSV integrity checks

All 11 CSV files were independently inspected from the immutable workflow artifacts. The SHA-256 digest of every CSV matches the digest recorded in its original artifact manifest. Every file passed:
- unique timestamps (no duplicate dates);
- finite, positive OHLC values;
- coherent OHLC candles (High >= Open/Close/Low and Low <= Open/Close);
- no missing OHLC values.

Exchange-calendar comparison was run locally with `exchange_calendars 4.13.1`: XNAS sessions for AAPL/MSFT/NVDA/TSLA/TTWO and XSWX sessions for CSPX. It found no missing expected sessions in the five equity series or CSPX. The five crypto series have a continuous daily date sequence. The bot's US-equity configuration uses XNYS; for this entire 2021-12-09 to 2026-12-04 window, XNYS and XNAS have exactly the same 1,252 sessions and identical session open/close times, including early closes.

| Asset | Rows | First date | Last date | Positive volume | Zero volume | Volume usable for configured listing |
|---|---:|---|---|---:|---:|---|
| AAPL | 1,252 | 2021-12-09 | 2026-12-04 | 1,252 | 0 | Yes, subject to provider provenance |
| MSFT | 1,252 | 2021-12-09 | 2026-12-04 | 1,252 | 0 | Yes, subject to provider provenance |
| NVDA | 1,252 | 2021-12-09 | 2026-12-04 | 1,252 | 0 | Yes, subject to provider provenance |
| TSLA | 1,252 | 2021-12-09 | 2026-12-04 | 1,252 | 0 | Yes, subject to provider provenance |
| TTWO | 1,253 raw; 1,252 exchange sessions | 2021-12-09 | 2026-12-04 | 1,253 | 0 | Yes, subject to provider provenance; one non-session row must be excluded |
| BTC | 1,824 | 2021-12-09 | 2026-12-06 | 0 | 1,824 | No — provider does not supply crypto volume |
| ETH | 1,824 | 2021-12-09 | 2026-12-06 | 0 | 1,824 | No — provider does not supply crypto volume |
| SOL | 1,824 | 2021-12-09 | 2026-12-06 | 0 | 1,824 | No — provider does not supply crypto volume |
| XLM | 1,824 | 2021-12-09 | 2026-12-06 | 0 | 1,824 | No — provider does not supply crypto volume |
| XRP | 1,824 | 2021-12-09 | 2026-12-06 | 0 | 1,824 | No — provider does not supply crypto volume |
| CSPX | 1,255 | 2021-12-09 | 2026-12-07 | 1,246 | 9 | No — SIX listing volume is not interchangeable with configured LSE listing volume |

### TTWO non-session anomaly

The TTWO CSV contains a bar dated **2025-12-25**, when the Nasdaq calendar was closed. It has been flagged as a non-session observation and must be excluded from any downstream analysis. The immutable source CSV is not modified; this report records the issue rather than silently deleting or rewriting source data.

### Large daily price moves — independent reconciliation

A second offline scan calculated close-to-previous-close returns for the five US equity CSVs and flagged observations above 15% absolute return. The following flagged observations were subsequently cross-checked against independent, freely accessible historical price sources. The OHLC values and/or reported return agree with the captured series:

| Asset | Date | Close-to-close return | Independent cross-check |
|---|---|---:|---|
| AAPL | 2025-04-09 | +15.33% | Quantellect daily history; OHLC and volume match |
| MSFT | 2026-07-30 | +15.51% | Yahoo Finance daily history; OHLC and volume match |
| NVDA | 2023-05-25 | +24.37% | Yahoo Finance daily history; OHLC and volume match |
| NVDA | 2024-02-22 | +16.40% | Yahoo Finance daily history; OHLC and volume match |
| NVDA | 2025-01-27 | -16.97% | Quantellect daily history; OHLC and volume match |
| NVDA | 2025-04-09 | +18.72% | Independent historical dataset; OHLC and volume match |
| NVDA | 2026-11-23 | +31.48% | Yahoo Finance and StockAnalysis; OHLC and volume match |
| TSLA | 2025-03-10 | -15.43% | StatMuse daily history; OHLC and volume match |
| TSLA | 2024-04-29 | +15.31% | StatMuse daily history; OHLC and volume match |
| TSLA | 2024-10-24 | +21.92% | StatMuse daily history; OHLC and volume match |
| TSLA | 2025-04-09 | +22.69% | StatMuse daily history; close-to-close return matches |

Sources: [AAPL Quantellect](https://quantellect.ai/us/stocks/nasdaq/aapl/price-history/2025-04), [MSFT Yahoo Finance](https://finance.yahoo.com/quote/MSFT/history/), [NVDA Yahoo Finance](https://finance.yahoo.com/quote/NVDA/history/), [NVDA Quantellect](https://quantellect.ai/us/stocks/nasdaq/nvda/price-history/2025-01), [NVDA StockAnalysis](https://stockanalysis.com/stocks/nvda/history/), [TSLA April 2024 StatMuse](https://www.statmuse.com/money/ask/tesla-stock-price-in-apr-2024), [TSLA October 2024 StatMuse](https://www.statmuse.com/money/ask/tesla-chart-october-2024), [TSLA March 2025 StatMuse](https://www.statmuse.com/money/ask/tesla-chart-march-2025), [TSLA April 2025 StatMuse](https://www.statmuse.com/money/ask/tesla-closing-price-on-april-9-2025).

These extreme observations are **not considered data errors based on the cross-checks above**. No rows were changed or deleted. This reconciliation does not establish complete provider parity for every bar in the five-year series, and it does not grant backtest eligibility. No additional paid-provider capture was initiated.

### Offline strategy signal census — descriptive only

Using the four immutable stock CSVs, the current repository indicators and `strategies.evaluate_signal_at` logic were applied bar by bar. The census uses the current backtest evaluation boundaries (`MIN_BARS=220`; 60 forward bars excluded at the end), so each asset has 973 evaluable daily bars. It counts historical `BUY CANDIDATE` labels only; it does **not** simulate entry, stop, target, exits, trade overlap, returns, P&L, win rate, drawdown, or profitability.

| Asset | Evaluable bars | Candidate labels with valid volume bonus | Without volume bonus | Volume-only additions | Candidate rate |
|---|---:|---:|---:|---:|---:|
| AAPL | 973 | 190 | 175 | 15 | 19.5% |
| MSFT | 973 | 138 | 121 | 17 | 14.2% |
| NVDA | 973 | 225 | 202 | 23 | 23.1% |
| TSLA | 973 | 119 | 112 | 7 | 12.2% |
| **Total** | **3,892** | **672** | **610** | **62** | **17.3%** |

First/last candidate dates in the evaluable window: AAPL 2023-03-24 to 2026-09-10; MSFT 2023-03-29 to 2026-08-17; NVDA 2023-02-10 to 2026-09-08; TSLA 2023-06-21 to 2026-07-06. These are counts of signal labels, not independent trades; repeated signals can cluster and overlap.

Reproducible offline runner: `research/equity_signal_census.py`. Example: `python research/equity_signal_census.py daily-history-5y-47912308814.zip --output-dir research_output` or pass the extracted artifact directory. It verifies each CSV SHA-256 against the immutable artifact manifest, accepts only AAPL/MSFT/NVDA/TSLA, checks USD identity, OHLCV integrity and volume provenance, reads the current backtest horizon constants without importing provider/data-engine modules, calls the repository's existing indicator and signal functions, and writes a JSON summary plus candidate CSV. It does not call `download_history`, `download_data`, or any provider API. CI verifies the runner's syntax, imports, and CLI help; synthetic-fixture tests verify manifest/hash handling, candidate-label and rejection-reason output, ZIP immutability, and extracted-directory support. The research-branch CI also downloads the already-captured GitHub Actions artifact (no new provider request) and executes the full census against it, asserting 672 current candidate labels, 610 without the volume bonus, and 215 strict RR rejections. The table above is therefore reproduced by the committed runner against the immutable source artifact. Latest verification on PR #278 head `45338d4d72a68310ff88824e2d614b23c620ee7a`: Actions run `47932321870` completed successfully; 16 root tests and 959 tests under `tests/` passed, the offline runner checks passed, the immutable artifact replay reproduced 672 baseline candidate labels and 887 labels under the proposed `1e-6` RR tolerance (803 without volume bonus; 215 baseline strict-RR rejections), and `Bot.py` startup plus `/` and `/health` route checks passed. This run downloaded the existing artifact only; it made no market-data-provider requests.

Interpretation: NVDA generates the most candidate labels and TSLA the fewest under the current rule. The initial exploratory tally omitted the evaluator's final minimum-risk/reward gate; the table above is corrected to include that gate and matches the actual signal evaluator.

### Numerical risk/reward tolerance discrepancy

The configured stop/target multipliers (1.5 ATR / 3.0 ATR) imply an exact mathematical RR of 2.0. In this sample, 215 bars passed the preceding filters and score but were rejected by `strategies.evaluate_signal_at` because floating-point arithmetic produced values a few ULP below 2.0 (range of calculated ratios: 1.9999999999999925 to 2.000000000000009). Counts rejected at this strict comparison: AAPL 58, MSFT 47, NVDA 75, TSLA 35. The signal evaluator compares `risk_reward < 2.0` without tolerance, while `backtest_v3._prepare_candidate` and `signal_lifecycle._entry_zone_is_valid` already use a `1e-6` tolerance. This is a genuine consistency defect worth fixing separately; it is not a market-data problem. The census intentionally reports the current evaluator's actual behavior and does not silently compensate for this defect. No strategy code has been changed in this history-research PR.
Applying the proposed `1e-6` tolerance to those same 215 rows would produce a counterfactual 887 candidate labels (AAPL 248, MSFT 185, NVDA 300, TSLA 154; 803 without volume bonus). This is the expected frequency effect of the isolated fix, not yet a full artifact replay using the patched strategy branch. PR #279 remains draft and unmerged.


Candidate labels by calendar year (the 2023 start is after the 220-bar warm-up; 2026 is partial because the final 60 bars are withheld for the configured forward horizon):

| Asset | 2023 | 2024 | 2025 | 2026 partial |
|---|---:|---:|---:|---:|
| AAPL | 53 | 69 | 25 | 43 (through 2026-09-10) |
| MSFT | 50 | 47 | 39 | 2 (through 2026-08-17) |
| NVDA | 71 | 65 | 40 | 49 (through 2026-09-08) |
| TSLA | 29 | 34 | 49 | 7 (through 2026-07-06) |

These year counts are not annualized performance measures and should not be compared as returns. This is not evidence that NVDA is more profitable or TSLA less profitable. The 62 additional labels attributable to the volume bonus show that the volume condition changes candidate frequency; they say nothing about subsequent price performance. Original price-adjustment status remains unverified, so these results do not authorize a trade backtest or asset approval.

## Corporate-action and adjustment caveat

A subsequent source review added split-history evidence for the five US equities to the research configuration (TSLA, NVDA, AAPL, MSFT, TTWO). These records are now explicitly classified as `CORPORATE_ACTION_SPOT_CHECK_ONLY`, not full-series verification. The research-branch loader has been hardened to grant `INDEPENDENTLY_VERIFIED` only when a future audit supplies a full-series OHLC reconciliation, independent comparison source, exact row count, timestamp, and a SHA-256 digest that matches the exact dataframe being evaluated. A split-event press release or a few boundary closes cannot unlock a five-year series. The original stock capture artifacts predate that configuration update; their immutable manifests therefore still report `REQUESTED_NOT_INDEPENDENTLY_VERIFIED`. Do not rewrite those historical manifests or treat them as if they were recaptured. The split-history review covers split adjustment only, not dividend adjustment.

\n### Split-boundary continuity spot checks\n\nUsing the immutable stock CSVs, the price series are continuous across the known in-window splits:\n\n| Asset | Official split event | Captured close immediately before / at first adjusted session | Observation |\n|---|---|---:|---|\n| TSLA | 3:1; split-adjusted trading began 2022-08-25 | 2022-08-24: $297.09668; 2022-08-25: $296.07001 | No 3x discontinuity at the boundary |\n| NVDA | 10:1; split-adjusted trading began 2024-06-10 | 2024-06-07: $120.888; 2024-06-10: $121.79; 2024-06-11: $120.91 | No 10x discontinuity at the boundary |\n\nAAPL's last split (2020-08-28), MSFT's last split (2003-02-18), and TTWO's last split (2005-04-12) predate this capture window. These are boundary spot checks, not a full row-by-row independent adjustment audit. The original manifests remain unchanged and continue to say `REQUESTED_NOT_INDEPENDENTLY_VERIFIED`; dividend adjustments are not present or verified.\n\nCSPX is from the SIX USD listing of the same iShares share class as the configured LSE instrument. Its captured price series is a research proxy, not an LSE execution-price series. The nine zero-volume rows and all SIX volume remain unusable as LSE volume. Its adjustment status remains `PROVIDER_POLICY_ACCEPTED`, not independently verified.

Crypto OHLC prices were captured, but all crypto volume values are zero because the selected Twelve Data digital-currency endpoint does not provide trading volume. Crypto volume-based strategy tests are therefore not supported by these files. Crypto price-adjustment status remains unverified.

## Backtest execution safety and eligibility

The current .github/workflows/backtest_v3.yml is a manual workflow that sets BACKTEST_DATA_MODE=download and injects the Twelve Data and EODHD API secrets. **Do not use that workflow for this research sample**: it would request fresh provider data rather than replay the immutable five-year artifacts. The backtest runner's default daily lookback is 730 days, so a future five-year replay would also need an explicit 1,825-day setting.

The captured five-year CSVs have not yet been converted into the runner's historicos_backtest_v3 replay snapshot format, and no strategy backtest has been run against these artifacts. Any future run must be isolated, use only the immutable captured artifacts, BACKTEST_DATA_MODE=replay, no provider API keys, a 1,825-day lookback, and the four clean US equities only; TTWO's non-session row must not enter the sample. Results would remain preliminary research and gross/known-fee diagnostics, not evidence of executable net profitability.


### Alert-frequency implication (no alert behavior changed)

Under the proposed RR tolerance, the 887 historical candidate labels fall on 559 distinct trading dates: 294 dates have one asset candidate, 209 have two, 49 have three, and 7 have all four. Consecutive candidate runs reach 14 sessions for AAPL, 13 for MSFT, 19 for NVDA, and 20 for TSLA (median run length: 2 sessions for each asset).

The existing scheduler deduplicates scans of the same asset/timeframe/candle via a stable signal ID, but it can create a new signal on each subsequent daily candle; the entry window expires after two future sessions. Sustained candidate runs can therefore produce repeated daily alerts.

The offline census now simulates a minimum gap between alerts for the same asset (using completed daily bars, not calendar days). On the 887 tolerance-adjusted candidates:
- 1-bar gap: 887 hypothetical alerts; 0 suppressed.
- 2-bar gap: 524 alerts; 363 suppressed (AAPL 145, MSFT 112, NVDA 177, TSLA 90).
- 3-bar gap: 384 alerts; 503 suppressed (AAPL 104, MSFT 86, NVDA 129, TSLA 65).
- 5-bar gap: 267 alerts; 620 suppressed (AAPL 74, MSFT 59, NVDA 90, TSLA 44).

A 3-bar minimum gap is a reasonable *research candidate* because the existing entry window lasts two future daily bars; it would prevent another alert until that window has had time to expire. However, the current lifecycle keeps daily signals under price-level monitoring for up to 90 days after entry expiry. A 3-bar alert cooldown would therefore not prevent overlapping monitoring records, and it may suppress a new candidate even if an earlier signal has already resolved. The simulation does not model those outcomes: it does not prove that an earlier signal was filled, resolved, profitable, or economically valid. A better event-driven policy than a fixed cooldown is **one pending entry window per asset/timeframe**: suppress a new initial alert only while an existing signal for that asset/timeframe remains `PENDING`; allow a new candidate after the prior entry window expires or its stop/target/technical invalidation resolves the entry opportunity, even if the old record continues its monitoring lifecycle. The scheduler advances stored signal lifecycles before creating new candidates, so entry status can be separated from monitoring status. This policy is implemented as an isolated, unmerged draft in [PR #280](https://github.com/andertrading/Trading-bot/pull/280), with regression tests for pending suppression, expiry release, entry-zone invalidation release, same-candle deduplication, and isolation across assets/timeframes. PR #280's latest CI run `47933349761` passed (16 root tests and 959 tests under `tests/`, plus Bot startup/route checks). The implementation is not in `main`, has not been deployed, and does not enable alerts. No fixed cooldown is added. Operational alerts remain disabled by default and `STRATEGY_VALIDATED=False`.

### Telegram delivery semantics — at-least-once, not exactly-once

The scheduler persists failed initial/lifecycle notifications for retry. However, the current send-then-persist sequence has an unavoidable ambiguity: Telegram may accept a message and the subsequent Upstash state write may fail. On the next run, the still-pending event can be sent again. The same window exists for an initial candidate alert if Telegram accepts it but persisting `alert_sent=true` fails. The current client does not use a provider-supported idempotency key, so delivery is best-effort at-least-once and **duplicate Telegram messages remain possible after a persistence/network failure**; exactly-once delivery is not guaranteed. This is distinct from duplicate signal creation, which stable signal IDs and the pending-entry rule address.

The full text report is sent before the optional chart. A chart generation or photo-send failure does not invalidate the text alert, but the current path logs the chart failure rather than storing a separate durable photo retry. Therefore the text report is the primary notification; chart delivery is best-effort and may be absent. These are implementation limitations, not reasons to activate alerts before the strategy and economic gates pass.



### Dividend cash-flow evidence (free official sources; ledger not yet approved)

- **AAPL:** Apple Investor Relations publishes a dividend-history table with declaration, record and payable dates and explicitly states that displayed dividend amounts are not split-adjusted. The displayed table does not provide ex-dividend dates, so it is not yet a complete backtest cash-flow ledger: https://investor.apple.com/dividend-history/
- **MSFT:** Microsoft Investor Relations provides a quarterly dividend-history Power BI view and a downloadable dividend-history file. Its FY2026 annual report independently confirms the FY2025–FY2026 declared amounts, record dates and payable dates, but does not provide the ex-dates or a complete machine-readable 2021–2026 event series. The issuer page's rendered annual table also does not expose the full quarterly ledger: https://www.microsoft.com/en-us/investor/dividends-and-stock-history ; https://www.microsoft.com/investor/reports/ar26/
- **NVDA:** NVIDIA's official 2024 split FAQ documents the 10:1 split and split-adjusted trading start. Official FY2027 Q2 reporting confirms the May 18, 2026 increase in the quarterly cash dividend from $0.01 to $0.25 per share; official earnings releases provide selected record/payment dates. These issuer sources still do not supply a complete five-year ex-date/amount ledger, which must be reconciled to the split-adjusted price basis: https://investor.nvidia.com/files/doc_downloads/2024/06/nvidia-2024-stock-split_faq_investors.pdf ; https://investor.nvidia.com/files/doc_financials/2027/NVDA-2027-Q2-10Q-Final-including-exhibits.pdf
- **TSLA:** Tesla Investor Relations states it has never declared cash dividends on common stock: https://ir.tesla.com/node/16
- **TTWO:** Take-Two's 2026 Form 10-K, published through its Investor Relations site, states that it has never declared or paid cash dividends and does not expect to do so in the foreseeable future: https://ir.take2games.com/static-files/0e421504-d6e4-4302-a23d-ccb08e77dbf6
- **CSPX:** BlackRock identifies the configured iShares Core S&P 500 UCITS ETF share class (ISIN IE00B5BMR087) as accumulating: https://www.blackrock.com/es/particulares/productos/253743/
- **CNDX:** iShares identifies the Nasdaq-100 UCITS ETF share class (ISIN IE00B53SZB19) as USD accumulating: https://www.ishares.com/uk/individual/en/products/253741/CNDX
  These accumulating ETF share classes do not distribute cash dividends to the share-class holder; underlying income is retained/reinvested within the fund. This removes a separate cash-dividend payment ledger for the ETF share itself, but does not independently verify the captured provider OHLC adjustment policy, NAV treatment, or executable LSE prices. CNDX remains excluded from this five-year study for the separate missing-session/data-quality reason recorded above.

Free secondary dividend tables from StockAnalysis (data source identified there as S&P Global Market Intelligence) expose ex-date, amount, record date and payment date for the 2022–2026 events visible for AAPL, MSFT and NVDA: https://stockanalysis.com/stocks/aapl/dividend/ ; https://stockanalysis.com/stocks/msft/dividend/ ; https://stockanalysis.com/stocks/nvda/dividend/ . These are secondary-source extracts, not issuer-primary ledgers. The visible AAPL and NVDA histories include the events in the captured price window from 2021-12-09 onward. The visible MSFT table is limited to 20 recent events and starts at May 2022, omitting the in-window 2022-02-16 ex-date; Microsoft's own March 2022 release confirms that omitted $0.62 event (record date 2022-02-17, payment 2022-03-10): https://news.microsoft.com/source/2022/03/14/microsoft-announces-quarterly-dividend-17/ . AAPL amounts align with the issuer's displayed quarterly history; NVDA's split-adjusted amount changes align with its official split FAQ and 2026 dividend increase; Microsoft's full issuer quarterly series has not yet been reconciled row by row. The current `backtest_v3.py` P&L path computes gross P&L as `(exit_price - entry) * quantity` before subtracting costs; it has no dividend cash-flow term. Thus a long trade held through an ex-dividend date currently receives no dividend credit in the historical result. A future total-return replay must add verified dividend cashflows to gross P&L for eligible holding periods before cost deductions, while keeping tax/withholding treatment explicitly separate and unverified unless sourced. For a long trade on daily bars, the event eligibility rule should be based on timestamps: credit the dividend only when the position was already open before the ex-date session opened and remained open through that open (entry at the ex-date open itself does not qualify); cashflow is the split-basis-adjusted per-share amount multiplied by quantity. Exit at the ex-date open still qualifies if the position was held before that open. This rule needs boundary tests for entry/exit on the ex-date and adjacent sessions.

No machine-readable, independently reconciled 2021–2026 dividend ledger has been accepted for the cash-dividend payers AAPL, MSFT and NVDA. TSLA and TTWO have issuer statements of no cash dividends in the period, and CSPX/CNDX are accumulating share classes; those facts remove a cash distribution stream to model for those securities, but do not validate their price-adjustment policies or execution-price basis. Do not infer ex-dividend dates from record dates, carry current dividend amounts backwards, or treat a secondary dividend-history page as a verified ledger. Any future total-return replay for AAPL, MSFT and NVDA must use exact ex-dates, per-share amounts, currency, split basis, source URL and retrieval timestamp, with row-by-row issuer-source reconciliation before backtest eligibility.

### Explicit blockers before any five-year trade backtest

| Gate | Current evidence | What remains required |
|---|---|---|
| Price adjustment | All four original stock manifests still say `REQUESTED_NOT_INDEPENDENTLY_VERIFIED`; TSLA/NVDA split-boundary spot checks are supportive but not a full-series audit | Independent adjustment evidence that satisfies the existing loader contract; do not rewrite the immutable capture manifests |
| Dividends | Daily source policy is split-adjusted OHLC with no dividend adjustment | A documented dividend cash-flow/adjustment treatment so P&L is not distorted by ex-dividend dates |
| Execution costs | Existing eToro evidence is open-side hypothetical pricing; complete exit-side fees, bid/ask spread, FX and any applicable financing are not verified | Full round-trip costs for the exact instrument and execution type, without querying personal account data |
| Replay reproducibility | Original artifact CSVs are not yet in `historicos_backtest_v3` snapshot format; the normal workflow downloads fresh provider data | Isolated replay-only snapshot conversion with original SHA-256 provenance, no API keys, and 1,825-day lookback |
| Strategy gate | RR precision inconsistency is tracked separately in draft PR #279 | Review and approve the isolated numerical fix before interpreting revised candidate frequency |

Until these blockers are cleared, the four equities are suitable only for descriptive signal-frequency research. No net profitability claim or live alert authorization follows from the census.
The current economic registry also contains one-time bid/ask snapshots from 2026-11-23 (AAPL 5.74 bps, MSFT 5.74 bps, NVDA 4.30 bps, TSLA 7.14 bps). Every one is tagged `CURRENT_SNAPSHOT_ONLY`, with no validated historical spread treatment. The registry's entry/exit fee fields and historical-to-eToro execution-price mapping are unconfirmed; the $100 what-if records are explicitly `HYPOTHETICAL_OPEN_ONLY` and do not confirm round-trip costs. These snapshot values must not be extrapolated across five years.
The current registry's fail-closed classifier therefore leaves AAPL, MSFT, NVDA and TSLA at `COSTS_UNVERIFIED`, with the same four blockers for each: `round_trip_fee_evidence_missing`, `spread_treatment_unverified`, `historical_spread_model_not_validated`, and `execution_price_basis_evidence_missing`. Instrument identity, REAL execution type, minimum order rules, and USD/no-FX requirement are recorded; they do not clear the four cost blockers.

A fresh read-only inspection of `asset_economic_registry.json` on 2026-12-07 confirms the same fail-closed result across the **entire configured universe: 0/12 eligible**. For all 12 assets (AAPL, BTC, CNDX, CSPX, ETH, MSFT, NVDA, SOL, TSLA, TTWO, XLM and XRP), REAL unleveraged LONG execution is recorded, but entry and exit fee models remain absent/unconfirmed; spread observations are tagged `CURRENT_SNAPSHOT_ONLY` with no treatment mapping; and historical-OHLC-to-eToro execution-price mapping remains unconfirmed. This registry inspection reads only the repository evidence file; it does not query eToro, any personal account data, or market-data providers.



**No asset is granted backtest eligibility by this capture or audit.** These checks establish file integrity and document provenance limitations; they do not establish strategy validity, executable prices, full round-trip fees/spreads, or net profitability. Do not relax any validation gates based on this report.
