import hashlib
import importlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import pandas as pd


census_module = importlib.import_module("research.equity_signal_census")


class EquitySignalCensusTests(unittest.TestCase):
    def _build_artifact(self, path):
        assets = ("AAPL", "MSFT", "NVDA", "TSLA")
        snapshots = []
        csv_files = {}
        dates = pd.date_range("2024-01-01", periods=281, freq="B", tz="UTC")

        for asset in assets:
            frame = pd.DataFrame(
                {
                    "datetime": dates,
                    "Open": [100.0 + index / 10 for index in range(len(dates))],
                    "High": [101.0 + index / 10 for index in range(len(dates))],
                    "Low": [99.0 + index / 10 for index in range(len(dates))],
                    "Close": [100.0 + index / 10 for index in range(len(dates))],
                    "Volume": [1000 for _ in range(len(dates))],
                }
            )
            csv_bytes = frame.to_csv(index=False).encode("utf-8")
            csv_name = f"{asset}__1d.csv"
            csv_files[csv_name] = csv_bytes
            snapshots.append(
                {
                    "asset": asset,
                    "configured_symbol": asset,
                    "currency": "USD",
                    "provider": "twelvedata",
                    "timeframe": "1d",
                    "approved_for_backtest": False,
                    "price_adjustment_verified": False,
                    "price_adjustment_verification_status": (
                        "REQUESTED_NOT_INDEPENDENTLY_VERIFIED"
                    ),
                    "csv_file": csv_name,
                    "sha256": hashlib.sha256(csv_bytes).hexdigest(),
                    "row_count": len(frame),
                    "volume_positive_count": len(frame),
                    "volume_zero_count": 0,
                    "volume_values_finite": True,
                }
            )

        manifest = {
            "capture_type": "research_only_daily_history",
            "capture_status": "COMPLETE",
            "backtest_eligibility": "NOT_GRANTED_BY_CAPTURE",
            "no_orders_or_trading": True,
            "no_personal_broker_data": True,
            "snapshots": snapshots,
        }
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                "manifest.json",
                json.dumps(manifest).encode("utf-8"),
            )
            for name, value in csv_files.items():
                archive.writestr(name, value)

    def test_census_accepts_extracted_artifact_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            artifact = Path(directory) / "fixture.zip"
            extracted = Path(directory) / "extracted"
            extracted.mkdir()
            self._build_artifact(artifact)
            with zipfile.ZipFile(artifact) as archive:
                archive.extractall(extracted)

            def fake_signal(data, asset, timeframe, index=-1):
                if index == 219:
                    return {
                        "action": "BUY CANDIDATE",
                        "score": 70,
                        "reasons": ["fixture"],
                    }
                return {"action": "NO TRADE", "reason": "RR fixture rejection"}

            with (
                patch.object(census_module, "add_indicators", side_effect=lambda frame: frame.copy()),
                patch.object(census_module, "evaluate_signal_at", side_effect=fake_signal),
            ):
                summary, candidates = census_module.census(extracted)

            self.assertEqual(summary["total_candidates_with_volume_bonus"], 4)
            self.assertEqual(summary["total_candidates_with_rr_float_tolerance"], 4)
            self.assertEqual(len(candidates), 4)
            self.assertEqual(
                [item["minimum_gap_completed_daily_bars"] for item in summary["alert_cooldown_scenarios"]],
                [1, 2, 3, 5],
            )

    def test_rr_tolerance_is_scoped_to_diagnostic_evaluation(self):
        original = census_module.strategy_module.MIN_RISK_REWARD
        observed = []

        def fake_signal(data, asset, timeframe, index=-1):
            observed.append(census_module.strategy_module.MIN_RISK_REWARD)
            return {"action": "NO TRADE", "reason": "fixture"}

        with patch.object(census_module, "evaluate_signal_at", side_effect=fake_signal):
            census_module.evaluate_with_rr_tolerance(pd.DataFrame(), "AAPL", 10)

        self.assertEqual(observed, [original - census_module.RR_FLOAT_TOLERANCE])
        self.assertEqual(census_module.strategy_module.MIN_RISK_REWARD, original)

    def test_cooldown_simulation_limits_repeated_candidate_alerts(self):
        rows = [
            {"asset": "AAPL", "bar_index": index}
            for index in (10, 11, 12, 13, 16, 17)
        ] + [
            {"asset": "MSFT", "bar_index": index}
            for index in (20, 22, 23)
        ]
        result = census_module.cooldown_census(rows, minimum_gap_bars=3)
        self.assertEqual(result["candidate_bars"], 9)
        self.assertEqual(result["hypothetical_alerts"], 5)
        self.assertEqual(result["suppressed_candidates"], 4)
        self.assertEqual(result["assets"]["AAPL"]["hypothetical_alerts"], 2)
        self.assertEqual(result["assets"]["MSFT"]["hypothetical_alerts"], 2)
        self.assertEqual(
            result["status"],
            "DESCRIPTIVE_POLICY_SIMULATION_NOT_ALERT_AUTHORIZATION",
        )

    def test_census_is_read_only_and_counts_only_candidate_labels(self):
        with tempfile.TemporaryDirectory() as directory:
            artifact = Path(directory) / "fixture.zip"
            self._build_artifact(artifact)
            before = hashlib.sha256(artifact.read_bytes()).hexdigest()

            def fake_signal(data, asset, timeframe, index=-1):
                if index == 219:
                    return {
                        "action": "BUY CANDIDATE",
                        "score": 70,
                        "reasons": ["fixture"],
                    }
                return {"action": "NO TRADE", "reason": "RR fixture rejection"}

            with (
                patch.object(census_module, "add_indicators", side_effect=lambda frame: frame.copy()),
                patch.object(census_module, "evaluate_signal_at", side_effect=fake_signal),
            ):
                summary, candidates = census_module.census(artifact)

            after = hashlib.sha256(artifact.read_bytes()).hexdigest()
            self.assertEqual(before, after)
            self.assertEqual(summary["status"], "DIAGNOSTIC_ONLY_NOT_BACKTEST")
            self.assertEqual(summary["total_candidates_with_volume_bonus"], 4)
            self.assertEqual(summary["total_candidates_without_volume_bonus"], 4)
            self.assertEqual(summary["total_candidates_with_rr_float_tolerance"], 4)
            self.assertEqual(summary["total_candidates_without_volume_with_rr_float_tolerance"], 4)
            self.assertEqual(len(candidates), 4)
            self.assertTrue(
                all(
                    item["rejection_reason_counts"] == {"RR fixture rejection": 1}
                    for item in summary["asset_summaries"]
                )
            )
            self.assertEqual(
                {item["asset"] for item in candidates},
                {"AAPL", "MSFT", "NVDA", "TSLA"},
            )
            self.assertTrue(
                all(item["status"] == "DIAGNOSTIC_ONLY_NOT_BACKTEST" for item in candidates)
            )
            self.assertTrue(
                all("pnl" not in item and "return" not in item for item in candidates)
            )


if __name__ == "__main__":
    unittest.main()
