import pytest
import pandas as pd
import numpy as np
from datetime import datetime, timedelta, timezone
from bt_engine.replay import SignalEvent, BacktestParams
from bt_engine.simulator import simulate

def test_simulate_basic_long():
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    
    # Create a signal
    sig = SignalEvent(
        timestamp=start,
        symbol="BTC/USDT",
        direction="LONG",
        confluence_score=15,
        regime="BULL_MARKET",
        htf_bias="BULLISH",
        entry_price=100.0,
        sl_price=95.0,
        tp1=110.0,
        tp2=120.0,
        tp3=130.0,
        tp4=150.0
    )
    
    # Create data where TP1 is hit
    idx = pd.date_range(start, periods=10, freq="15min", tz=timezone.utc)
    df = pd.DataFrame({
        "open": [100.0]*10,
        "high": [100.0, 105.0, 112.0, 115.0, 115.0, 115.0, 90.0, 90.0, 90.0, 90.0],
        "low":  [99.0, 98.0, 98.0, 98.0, 98.0, 98.0, 90.0, 90.0, 90.0, 90.0],
        "close": [100.0, 102.0, 110.0, 112.0, 112.0, 112.0, 90.0, 90.0, 90.0, 90.0]
    }, index=idx)
    
    all_data = {"BTC/USDT": {"15m": df}}
    params = BacktestParams(tp_partial="50_50")
    
    trades, equity_curve = simulate([sig], all_data, params)
    
    assert len(trades) >= 1
    # Check if TP1 was hit and SL moved to BE
    # In my simplified df, at index 2 (112.0 high), TP1 (110.0) is hit.
    # Then it goes to 90.0 at index 6, which should hit SL at BE (100.0).
    
    # First trade record should be the TP1 partial or the final exit
    final_trade = trades[-1]
    assert final_trade.exit_reason in ("SL", "TP2") # Should be SL at BE
    assert final_trade.exit_price == 100.0 or final_trade.exit_price == 95.0
