# eToro historical OHLC vs Yahoo reconciliation — 2026-12-09

## Evidence scope

This note records a single read-only capture from GitHub Actions run [48400079809](https://github.com/andertrading/Trading-bot/actions/runs/48400079809), captured at `2026-12-09T20:39:17Z` (eToro historical candles) and `2026-12-09T20:39:29Z` (Yahoo comparison).

Artifacts:
- `etoro-historical-market-candles` (artifact ID `16333184115`)
- `etoro-yahoo-price-comparison` (artifact ID `16331958459`)

The workflow was read-only. The report states `account_data_accessed=false` and `order_actions_performed=false`.

This is a one-capture provider comparison, not a validation of eToro executable prices, fills, spreads, commissions, or strategy profitability.

## Historical candle coverage

The eToro candle collector resolved all 12 configured instruments and returned no request errors. It requested up to 1,000 daily candles per asset.

| Asset | Returned bars | Conflicting duplicate dates | Missing expected sessions | Strict history usable | Research history usable |
|---|---:|---:|---:|---|---|
| CSPX | 524 | 0 | 10 | Yes | Yes |
| CNDX | 1,000 | 0 | 26 | Yes | Yes |
| TSLA | 1,000 | 0 | 28 | Yes | Yes |
| NVDA | 1,000 | 0 | 28 | Yes | Yes |
| AAPL | 1,000 | 0 | 28 | Yes | Yes |
| MSFT | 1,000 | 0 | 28 | Yes | Yes |
| TTWO | 1,000 | 0 | 28 | Yes | Yes |
| BTC | 996 | 2 | 2 | No | Yes, with ambiguous dates excluded |
| ETH | 996 | 2 | 2 | No | Yes, with ambiguous dates excluded |
| SOL | 994 | 3 | 3 | No | Yes, with ambiguous dates excluded |
| XLM | 996 | 2 | 2 | No | Yes, with ambiguous dates excluded |
| XRP | 996 | 2 | 2 | No | Yes, with ambiguous dates excluded |

Important limits:
- 12/12 assets have missing expected sessions; 0/12 qualify as uninterrupted continuous history under the collector's strict calendar test.
- The five crypto series contain conflicting duplicate dates around daylight-saving transitions. The report's research-only policy excludes those ambiguous dates; it does not choose one duplicate as authoritative.
- Historical candle volume is absent/null.
- Bid/ask history is unavailable.
- Historical execution-price basis is unconfirmed.
- Price adjustment status is `UNSPECIFIED`; the artifact does not prove split/dividend adjustment.

The collector summary reports `PARTIAL`, 7 assets with strict sufficient history, 12 with research-usable history under the documented exclusions, and 0 with continuous history.

## Same-date close comparison with Yahoo

The reconciliation artifact reports `COMPARISON_ONLY_NOT_VALIDATION` for all 12 assets. The table below summarizes absolute close-price differences on same-date overlapping bars. Values are percentages; they describe this one captured sample only.

| Asset | Overlap bars | Median absolute close difference | P95 absolute close difference | Maximum absolute close difference |
|---|---:|---:|---:|---:|
| CSPX | 520 | 0.131% | 0.265% | 0.615% |
| CNDX | 990 | 0.160% | 0.329% | 1.064% |
| TSLA | 994 | 0.159% | 0.386% | 4.116% |
| NVDA | 994 | 0.164% | 0.454% | 4.170% |
| AAPL | 994 | 0.150% | 0.316% | 4.604% |
| MSFT | 994 | 0.152% | 0.320% | 7.196% |
| TTWO | 994 | 0.164% | 0.748% | 7.405% |
| BTC | 995 | 0.620% | 2.022% | 5.747% |
| ETH | 995 | 0.704% | 2.657% | 6.245% |
| SOL | 993 | 0.753% | 2.854% | 11.412% |
| XLM | 995 | 0.863% | 3.023% | 9.638% |
| XRP | 995 | 0.715% | 2.581% | 11.100% |

Same-date alignment was materially better than either a one-day backward or forward Yahoo date offset in the comparison's date-shift sensitivity diagnostic. That supports the date-join convention used for this comparison; it does not establish that the two providers share the same daily candle close time or executable-price definition.

The comparison also found isolated OHLC outliers much larger than the close-price medians. Examples include:
- CSPX 2025-02-03: Yahoo low `231.00` versus eToro low `626.95`; this single field drives a very large range discrepancy and should be treated as a provider/data anomaly until independently explained.
- XLM 2025-10-10: Yahoo low `0.198019` versus eToro low `0.33461`.
- XRP 2025-10-10: Yahoo low `1.528451` versus eToro low `2.4109`.

These outliers show why a median-close comparison alone cannot validate stops, targets, intraday range, or gap-risk simulation.

## Decision and next gates

1. Do not mark `execution_price_basis_confirmed` or `price_adjustment_verified` from this report.
2. Keep the existing daily stock split-adjustment gate closed until the separate five-stock Twelve Data split audit passes.
3. Keep the quote tape collecting contemporaneous eToro bid/ask observations. Forward quotes cannot reconstruct historical bid/ask.
4. Any future historical price-basis validation must define candle close time, adjustment policy, corporate actions, and the long-side executable convention (ASK entry / BID exit), and must investigate OHLC outliers rather than silently filtering them.
5. Do not use this one-capture comparison to approve a strategy or claim net profitability.

