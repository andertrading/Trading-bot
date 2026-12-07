# Five-year daily history — offline quality audit

Audit date: 2026-12-07  
Scope: research-only; 11 retained assets. CNDX is excluded from this study.

## Source artifacts

- US equities: GitHub Actions run `47912308814` (artifact `daily-history-5y-47912308814`).
- Crypto: runs `47910417630` and `47912824441` (four assets plus ETH).
- CSPX: GitHub Actions run `47919169172` (CSPX-only Yahoo capture).
- No new Twelve Data request was made for this audit. The CSPX-only workflow has no Twelve Data API-key environment variable.

## CSV integrity checks

All 11 CSV files were independently inspected from the immutable workflow artifacts. Every file passed:
- unique timestamps (no duplicate dates);
- finite, positive OHLC values;
- coherent OHLC candles (High >= Open/Close/Low and Low <= Open/Close);
- no missing OHLC values.

| Asset | Rows | First date | Last date | Positive volume | Zero volume | Volume usable for configured listing |
|---|---:|---|---|---:|---:|---|
| AAPL | 1,252 | 2021-12-09 | 2026-12-04 | 1,252 | 0 | Yes, subject to provider provenance |
| MSFT | 1,252 | 2021-12-09 | 2026-12-04 | 1,252 | 0 | Yes, subject to provider provenance |
| NVDA | 1,252 | 2021-12-09 | 2026-12-04 | 1,252 | 0 | Yes, subject to provider provenance |
| TSLA | 1,252 | 2021-12-09 | 2026-12-04 | 1,252 | 0 | Yes, subject to provider provenance |
| TTWO | 1,253 | 2021-12-09 | 2026-12-04 | 1,253 | 0 | Yes, subject to provider provenance |
| BTC | 1,824 | 2021-12-09 | 2026-12-06 | 0 | 1,824 | No — provider does not supply crypto volume |
| ETH | 1,824 | 2021-12-09 | 2026-12-06 | 0 | 1,824 | No — provider does not supply crypto volume |
| SOL | 1,824 | 2021-12-09 | 2026-12-06 | 0 | 1,824 | No — provider does not supply crypto volume |
| XLM | 1,824 | 2021-12-09 | 2026-12-06 | 0 | 1,824 | No — provider does not supply crypto volume |
| XRP | 1,824 | 2021-12-09 | 2026-12-06 | 0 | 1,824 | No — provider does not supply crypto volume |
| CSPX | 1,255 | 2021-12-09 | 2026-12-07 | 1,246 | 9 | No — SIX listing volume is not interchangeable with configured LSE listing volume |

## Corporate-action and adjustment caveat

A subsequent source review added split-history evidence for the five US equities to the research configuration (TSLA, NVDA, AAPL, MSFT, TTWO). The original stock capture artifacts predate that configuration update; their immutable manifests therefore still report `REQUESTED_NOT_INDEPENDENTLY_VERIFIED`. Do not rewrite those historical manifests or treat them as if they were recaptured. The split-history review covers split adjustment only, not dividend adjustment.

CSPX is from the SIX USD listing of the same iShares share class as the configured LSE instrument. Its captured price series is a research proxy, not an LSE execution-price series. The nine zero-volume rows and all SIX volume remain unusable as LSE volume. Its adjustment status remains `PROVIDER_POLICY_ACCEPTED`, not independently verified.

Crypto OHLC prices were captured, but all crypto volume values are zero because the selected Twelve Data digital-currency endpoint does not provide trading volume. Crypto volume-based strategy tests are therefore not supported by these files. Crypto price-adjustment status remains unverified.

## Eligibility decision

**No asset is granted backtest eligibility by this capture or audit.** These checks establish file integrity and document provenance limitations; they do not establish strategy validity, executable prices, full round-trip fees/spreads, or net profitability. Do not relax any validation gates based on this report.
