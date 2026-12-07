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

Exchange-calendar comparison was run locally with `exchange_calendars 4.13.1`: XNAS sessions for AAPL/MSFT/NVDA/TSLA/TTWO and XSWX sessions for CSPX. It found no missing expected sessions in the five equity series or CSPX. The five crypto series have a continuous daily date sequence.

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

### Large daily price moves requiring a second-source check

A second offline scan calculated close-to-previous-close returns for the five US equity CSVs. The candles remain OHLC-coherent, but observations with an absolute daily close return above 15% were flagged for independent price-source reconciliation before any backtest:

| Asset | Date | Close-to-close return |
|---|---|---:|
| AAPL | 2025-04-09 | +15.33% |
| MSFT | 2026-07-30 | +15.51% |
| NVDA | 2023-05-25 | +24.37% |
| NVDA | 2024-02-22 | +16.40% |
| NVDA | 2025-01-27 | -16.97% |
| NVDA | 2025-04-09 | +18.72% |
| NVDA | 2026-11-23 | +31.48% |
| TSLA | 2025-03-10 | -15.43% |
| TSLA | 2024-04-29 | +15.31% |
| TSLA | 2024-10-24 | +21.92% |
| TSLA | 2025-04-09 | +22.69% |

These are **review flags, not automatic error findings**. Large moves can be genuine market events; OHLC coherence alone cannot authenticate them. In particular, NVDA's +31.48% observation on 2026-11-23 must be checked against an independent free source before it is used. No rows were changed or deleted. No further provider capture was initiated.

## Corporate-action and adjustment caveat

A subsequent source review added split-history evidence for the five US equities to the research configuration (TSLA, NVDA, AAPL, MSFT, TTWO). The original stock capture artifacts predate that configuration update; their immutable manifests therefore still report `REQUESTED_NOT_INDEPENDENTLY_VERIFIED`. Do not rewrite those historical manifests or treat them as if they were recaptured. The split-history review covers split adjustment only, not dividend adjustment.

CSPX is from the SIX USD listing of the same iShares share class as the configured LSE instrument. Its captured price series is a research proxy, not an LSE execution-price series. The nine zero-volume rows and all SIX volume remain unusable as LSE volume. Its adjustment status remains `PROVIDER_POLICY_ACCEPTED`, not independently verified.

Crypto OHLC prices were captured, but all crypto volume values are zero because the selected Twelve Data digital-currency endpoint does not provide trading volume. Crypto volume-based strategy tests are therefore not supported by these files. Crypto price-adjustment status remains unverified.

## Eligibility decision

**No asset is granted backtest eligibility by this capture or audit.** These checks establish file integrity and document provenance limitations; they do not establish strategy validity, executable prices, full round-trip fees/spreads, or net profitability. Do not relax any validation gates based on this report.
