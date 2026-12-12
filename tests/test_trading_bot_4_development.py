from unittest.mock import patch

import pandas as pd

from trading_bot_4.development import trades_in_window


def test_replay_waits_for_new_cross_and_records_a_stop_gap():
    index = pd.date_range("2022-01-03", periods=4, tz="UTC")
    history = pd.DataFrame({
        "Open": [100.0, 85.0, 100.0, 101.0],
        "Low": [95.0, 80.0, 95.0, 96.0],
        "Close": [101.0, 90.0, 101.0, 102.0],
    }, index=index)
    signal = pd.DataFrame({"enter": [True], "leave": [False], "stop": [90.0]}, index=index[:1])

    with patch("trading_bot_4.development.signals", return_value=signal):
        trades = trades_in_window("BTC", history, index[0], index[-1] + pd.Timedelta(days=1))

    assert len(trades) == 1
    trade = trades[0]
    assert trade["exit_reason"] == "STOP_GAP"
    assert trade["exit_time"] == index[1]
    assert trade["result_R"] < -1
